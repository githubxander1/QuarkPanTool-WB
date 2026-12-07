"""夸克网盘本地网页管理工具（零第三方依赖）。

启动:  python quark_web.py
访问:  http://127.0.0.1:8790/
端口 8790 避开投资门户 8778 / Joplin 41300。
"""
import os
import sys
import json
import time
import urllib.parse
import urllib.request
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.chdir(BASE)

import quark_core as C
import quark_login as L
import _quark_auth as Q

PORT = 8790
HTML = os.path.join(BASE, 'quark_web.html')
_scan_lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        # 精简日志
        if '/api/' in (self.path or ''):
            print('[%s] %s' % (self.command, self.path[:120]))

    def _send(self, code, body, ctype='application/json; charset=utf-8', extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode('utf-8')
        elif isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json_err(self, e):
        msg = str(e)
        expired = 'LOGIN_EXPIRED' in msg or 'require login' in msg
        self._send(200, {
            'ok': False,
            'expired': expired,
            'error': msg,
        })

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        path = u.path

        if path in ('/', '/index.html'):
            try:
                with open(HTML, encoding='utf-8') as f:
                    return self._send(200, f.read(), 'text/html; charset=utf-8')
            except FileNotFoundError:
                return self._send(404, 'quark_web.html not found', 'text/plain; charset=utf-8')

        if path == '/api/status':
            return self._send(200, {
                'ok': True,
                'cookie': C.cookie_info(),
                'cache_age': (int(time.time() - os.path.getmtime(C.CACHE))
                              if os.path.exists(C.CACHE) else None),
            })

        if path == '/api/login/status':
            try:
                return self._send(200, {'ok': True, **L.current_status()})
            except Exception as e:
                return self._send(200, {'ok': False, 'error': str(e)})

        if path == '/api/scan':
            refresh = q.get('refresh', ['0'])[0] == '1'
            try:
                with _scan_lock:
                    items = C.scan_all(use_cache=not refresh)
                return self._send(200, {
                    'ok': True,
                    'items': items,
                    'stats': C.stats(items),
                    'dups': C.find_duplicates(items),
                    'count': len(items),
                })
            except Exception as e:
                return self._json_err(e)

        if path == '/api/recycle':
            try:
                rec = C.recycle_list()
                return self._send(200, {'ok': True, 'items': rec, 'count': len(rec)})
            except Exception as e:
                return self._json_err(e)

        if path == '/api/log':
            try:
                limit = int(q.get('limit', ['100'])[0])
                return self._send(200, {'ok': True, 'items': C.read_log(limit)})
            except Exception as e:
                return self._json_err(e)

        if path == '/api/shares':
            try:
                page = int(q.get('page', ['1'])[0])
                size = int(q.get('size', ['50'])[0])
                lst = C.list_shares(page, size)
                return self._send(200, {'ok': True, 'items': lst, 'count': len(lst)})
            except Exception as e:
                return self._json_err(e)

        if path == '/api/download':
            fid = q.get('fid', [''])[0]
            if not fid:
                return self._send(400, {'ok': False, 'error': 'missing fid'})
            try:
                url, size, name = C.get_download(fid)
                if not url:
                    raise RuntimeError('未拿到下载直链（可能需转存到自己的网盘）')
                self.send_response(302)
                self.send_header('Location', url)
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            except Exception as e:
                return self._json_err(e)

        if path == '/api/proxy':
            # 流式代理下载：解决浏览器直接访问 CDN 的 Referer / 跨域问题
            fid = q.get('fid', [''])[0]
            if not fid:
                return self._send(400, {'ok': False, 'error': 'missing fid'})
            try:
                url, size, name = C.get_download(fid)
                if not url:
                    raise RuntimeError('未拿到下载直链')
                req = urllib.request.Request(url, headers={
                    'User-Agent': Q.UA,
                    'Referer': 'https://pan.quark.cn/',
                })
                with Q._opener.open(req, timeout=60) as r:
                    ctype = r.headers.get('Content-Type', 'application/octet-stream')
                    total = int(r.headers.get('Content-Length') or size or 0)
                    safe = name.replace('\r', '').replace('\n', '').replace('"', '_')
                    from urllib.parse import quote
                    disp = "attachment; filename*=UTF-8''" + quote(safe)
                    self.send_response(200)
                    self.send_header('Content-Type', ctype)
                    self.send_header('Content-Disposition', disp)
                    if total:
                        self.send_header('Content-Length', str(total))
                    self.send_header('Cache-Control', 'no-store')
                    self.end_headers()
                    while True:
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                return
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as e:
                return self._json_err(e)

        return self._send(404, {'ok': False, 'error': 'no such endpoint'})

    def _body(self):
        try:
            n = int(self.headers.get('Content-Length', '0'))
            if n <= 0 or n > 2 * 1024 * 1024:
                return {}
            return json.loads(self.rfile.read(n).decode('utf-8'))
        except Exception:
            return {}

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        path = u.path
        # upload 走 multipart，body 只能在对应分支里读，不能在这里提前消费
        b = {} if path == '/api/upload' else self._body()

        # 写操作全部在这里，前端必须二次确认才会走到这一步。
        try:
            if path == '/api/login/import':
                text = b.get('cookie', '')
                try:
                    r = L.import_login(text, verify=b.get('verify', True))
                    return self._send(200, {'ok': True, **r})
                except Exception as e:
                    return self._send(200, {'ok': False, 'error': str(e)})

            if path == '/api/delete':
                fids = b.get('fids', [])
                names = b.get('names', {})
                r = C.delete_files(fids, names)
                return self._send(200, {'ok': True, **r})

            if path == '/api/rename':
                r = C.rename_file(b.get('fid', ''), b.get('new_name', ''),
                                  b.get('old_name', ''))
                return self._send(200, {'ok': True, **r})

            if path == '/api/move':
                r = C.move_files(b.get('fids', []), b.get('to', ''), b.get('names', {}))
                return self._send(200, {'ok': True, **r})

            if path == '/api/mkdir':
                r = C.mkdir(b.get('pdir', '0'), b.get('name', ''))
                return self._send(200, {'ok': True, **r})

            if path == '/api/recycle/remove':
                r = C.recycle_remove(b.get('records', []))
                return self._send(200, {'ok': True, **r})

            if path == '/api/task':
                r = C.query_task(b.get('task_id', ''))
                return self._send(200, {'ok': True, **r})

            if path == '/api/share/create':
                r = C.create_share(b.get('fids', []), b.get('title', ''),
                                   int(b.get('expire_days') or 0),
                                   b.get('password', ''))
                return self._send(200, {'ok': True, **r})

            if path == '/api/share/delete':
                r = C.delete_share(b.get('share_ids', []))
                return self._send(200, {'ok': True, **r})

            if path == '/api/upload':
                # multipart: file (二进制) + pdir + name
                length = int(self.headers.get('Content-Length') or 0)
                ctype = self.headers.get('Content-Type', '')
                if 'multipart/form-data' not in ctype or length <= 0:
                    return self._send(400, {'ok': False, 'error': '需要 multipart/form-data'})
                boundary = ctype.split('boundary=')[-1].strip().strip('"').encode()
                raw = self.rfile.read(length)
                # 手工解析：取 file 部分（--boundary ... \r\n\r\n data \r\n）
                fields = {}
                file_data = None
                file_name = ''
                for part in raw.split(b'--' + boundary):
                    if b'Content-Disposition:' not in part:
                        continue
                    head, _, body = part.partition(b'\r\n\r\n')
                    body = body[:-2] if body.endswith(b'\r\n') else body
                    hs = head.decode('utf-8', 'replace')
                    nm = ''
                    for seg in hs.split(';'):
                        seg = seg.strip()
                        if seg.startswith('name="'):
                            nm = seg.split('"')[1]
                        if seg.startswith('filename="'):
                            file_name = seg.split('"')[1]
                    if nm == 'file':
                        file_data = body
                    else:
                        fields[nm] = body.decode('utf-8', 'replace').strip()
                if not file_data:
                    return self._send(400, {'ok': False, 'error': '未收到文件'})
                pdir = fields.get('pdir', '0')
                disp = fields.get('name') or file_name
                tmp = os.path.join(C.BASE, '_probe_out',
                                   'upload_tmp_' + str(int(time.time() * 1000)))
                with open(tmp, 'wb') as f:
                    f.write(file_data)
                try:
                    r = C.upload_file(tmp, pdir, disp)
                    return self._send(200, {'ok': True, **r})
                finally:
                    try:
                        os.remove(tmp)
                    except Exception:
                        pass

            return self._send(404, {'ok': False, 'error': 'no such endpoint'})
        except Exception as e:
            return self._json_err(e)


def main():
    print('夸克网盘网页工具')
    print('  打开: http://127.0.0.1:%d/' % PORT)
    print('  停止: Ctrl+C')
    srv = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    srv.daemon_threads = True
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print('\n已停止')
        srv.shutdown()


if __name__ == '__main__':
    main()
