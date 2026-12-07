"""夸克网盘核心模块：登录态 API 封装 + 全盘扫描 + 下载直链。

复用 _quark_auth.py 的 Cookie 会话（Cookie 文件：_probe_out/quark_cookies.json）。
所有请求直连夸克，不走系统代理。
"""
import os
import sys
import json
import time
import hashlib
from collections import defaultdict

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.chdir(BASE)  # _quark_auth 的 COOKIE_FILE 是相对路径

import _quark_auth as Q

Q.jar()  # 必须：把 Cookie 装进 opener，否则是游客态

CACHE = os.path.join(BASE, '_probe_out', 'drive_full.json')
PAGE_SIZE = 200


def _call(path):
    """调用 API，返回 data dict；登录态失效时抛 RuntimeError。"""
    s, b = Q.get(Q.HOST + path)
    try:
        d = json.loads(b)
    except Exception:
        raise RuntimeError('API 返回非 JSON: ' + b[:200])
    if d.get('code') != 0:
        msg = d.get('message', '')
        if 'login' in msg.lower() or d.get('code') in (401, 403):
            raise RuntimeError('LOGIN_EXPIRED: ' + msg)
        raise RuntimeError(f"API {d.get('code')}: {msg}")
    return d.get('data') or {}


def list_dir(fid='0'):
    """列出目录内全部条目（自动翻页）。"""
    out = []
    page = 1
    while True:
        data = _call(f'file/sort?pr=ucpro&fr=pc&pdir_fid={fid}'
                     f'&_page={page}&_size={PAGE_SIZE}')
        lst = data.get('list', [])
        out.extend(lst)
        if len(lst) < PAGE_SIZE:
            break
        page += 1
        if page > 100:  # 防御
            break
        time.sleep(0.05)
    return out


def scan_all(use_cache=True):
    """扫描全盘，返回扁平条目列表。

    默认只读磁盘缓存（秒返回），只有显式 refresh 才真正联网重扫。
    重扫用按层并发（6 线程），把 134 个目录从串行几十秒压到几秒。
    """
    if use_cache and os.path.exists(CACHE):
        with open(CACHE, encoding='utf-8') as f:
            return json.load(f)

    from concurrent.futures import ThreadPoolExecutor, as_completed

    items = []
    path_of = {'0': ''}
    discovered = {'0'}
    frontier = ['0']

    for _depth in range(30):
        if not frontier:
            break
        results = {}
        with ThreadPoolExecutor(max_workers=6) as ex:
            futs = {ex.submit(list_dir, fid): fid for fid in frontier}
            for fut in as_completed(futs):
                fid = futs[fut]
                try:
                    results[fid] = fut.result()
                except Exception:
                    results[fid] = []

        nxt = []
        for fid in frontier:
            for it in results.get(fid, []):
                name = it.get('file_name', '')
                is_dir = bool(it.get('dir'))
                full = path_of[fid] + '/' + name
                items.append({
                    'fid': it['fid'],
                    'name': name,
                    'path': full,
                    'dir': is_dir,
                    'size': int(it.get('size') or 0),
                    'pdir': fid,
                    'ext': ('' if is_dir else os.path.splitext(name)[1].lower()),
                    'mtime': it.get('l_updated_at') or it.get('updated_at') or 0,
                    'category': it.get('category', 0),
                    'source': it.get('source_display', ''),
                })
                if is_dir and it['fid'] not in discovered:
                    discovered.add(it['fid'])
                    path_of[it['fid']] = full
                    nxt.append(it['fid'])
        frontier = nxt

    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    with open(CACHE, 'w', encoding='utf-8') as f:
        json.dump(items, f, ensure_ascii=False, indent=1)
    return items


def get_download(fid):
    """取单个文件的下载直链，返回 (url, size, name)。"""
    data = _call('file/download?pr=ucpro&fr=pc') if False else None
    s, b = Q.post(Q.HOST + 'file/download?pr=ucpro&fr=pc', {'fids': [fid]})
    d = json.loads(b)
    if d.get('code') != 0 or not d.get('data'):
        raise RuntimeError(f"download {d.get('code')}: {d.get('message')}")
    it = d['data'][0]
    return it.get('download_url'), int(it.get('size') or 0), it.get('file_name')


def get_download_batch(fids):
    """批量取下载直链。"""
    s, b = Q.post(Q.HOST + 'file/download?pr=ucpro&fr=pc', {'fids': fids})
    d = json.loads(b)
    if d.get('code') != 0:
        raise RuntimeError(f"download batch {d.get('code')}: {d.get('message')}")
    return d['data']


# ---------------------------------------------------------------------------
# 文件管理写操作（删除 / 重命名 / 移动 / 建目录 / 回收站）
# 所有写操作统一写审计日志：_probe_out/manage_log.jsonl
# 本模块只提供能力，绝不主动调用；调用方（网页）必须做二次确认。
# ---------------------------------------------------------------------------
LOG_FILE = os.path.join(BASE, '_probe_out', 'manage_log.jsonl')


def _audit(action, detail, ok, extra=None):
    rec = {
        'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
        'action': action,
        'detail': detail,
        'ok': bool(ok),
    }
    if extra:
        rec['extra'] = extra
    os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
    with open(LOG_FILE, 'a', encoding='utf-8') as f:
        f.write(json.dumps(rec, ensure_ascii=False) + '\n')
    return rec


def _post_api(path, payload, params='pr=ucpro&fr=pc&uc_param_str=', action='', detail=None):
    """统一 POST + 审计日志。返回解析后的 JSON dict。"""
    url = Q.HOST + path + '?' + params
    s, b = Q.post(url, payload)
    try:
        d = json.loads(b)
    except Exception:
        _audit(action, detail, False, {'raw': b[:300]})
        raise RuntimeError('API 返回非 JSON: ' + b[:200])
    ok = d.get('code') == 0
    _audit(action, detail or path, ok, {
        'code': d.get('code'), 'message': d.get('message'),
        'task_id': (d.get('data') or {}).get('task_id') if isinstance(d.get('data'), dict) else None,
    })
    if not ok:
        raise RuntimeError(f"{path} {d.get('code')}: {d.get('message')}")
    return d


def delete_files(fids, name_map=None):
    """软删除到回收站（action_type=2，可恢复）。返回 task_id。"""
    if not fids:
        raise ValueError('fids 不能为空')
    name_map = name_map or {}
    detail = {'fids': fids, 'names': [name_map.get(f, '') for f in fids]}
    d = _post_api('file/delete', {
        'action_type': 2,
        'filelist': list(fids),
        'exclude_fids': [],
    }, action='delete', detail=detail)
    data = d.get('data') or {}
    return {'task_id': data.get('task_id'), 'count': len(fids)}


def rename_file(fid, new_name, old_name=''):
    """重命名文件/目录。"""
    if not fid or not new_name:
        raise ValueError('fid 和新名称不能为空')
    d = _post_api('file/rename', {'fid': fid, 'file_name': new_name},
                  action='rename', detail={'fid': fid, 'old': old_name, 'new': new_name})
    return {'ok': True, 'fid': fid, 'new_name': new_name}


def move_files(fids, to_pdir_fid, name_map=None):
    """移动文件/目录（action_type=1）。返回 task_id。"""
    if not fids or not to_pdir_fid:
        raise ValueError('fids 和目标目录不能为空')
    name_map = name_map or {}
    detail = {'fids': fids, 'to': to_pdir_fid,
              'names': [name_map.get(f, '') for f in fids]}
    d = _post_api('file/move', {
        'action_type': 1,
        'to_pdir_fid': to_pdir_fid,
        'filelist': list(fids),
        'exclude_fids': [],
    }, action='move', detail=detail)
    return {'task_id': (d.get('data') or {}).get('task_id'), 'count': len(fids)}


def mkdir(pdir_fid, name):
    """在指定目录下建文件夹。"""
    if not name:
        raise ValueError('目录名不能为空')
    # dir_path 用完整路径形式，pdir_fid 为父目录
    d = _post_api('file', {
        'pdir_fid': pdir_fid or '0',
        'file_name': '',
        'dir_path': '/' + name.strip('/'),
        'dir_init_lock': False,
    }, action='mkdir', detail={'pdir': pdir_fid, 'name': name})
    data = d.get('data') or {}
    return {'fid': data.get('fid'), 'name': name}


def recycle_list(page=1, size=100):
    """回收站列表（自动翻页，最多 20 页）。"""
    out = []
    for p in range(page, page + 20):
        s, b = Q.get(Q.HOST + f'file/recycle/list?_page={p}&_size={size}&pr=ucpro&fr=pc&uc_param_str=')
        d = json.loads(b)
        if d.get('code') != 0:
            raise RuntimeError(f"recycle/list {d.get('code')}: {d.get('message')}")
        lst = (d.get('data') or {}).get('list', [])
        out.extend(lst)
        if len(lst) < size:
            break
    return out


def recycle_remove(record_list):
    """彻底删除（永久，不可恢复）。record_list 来自 recycle_list 的条目。"""
    if not record_list:
        raise ValueError('record_list 不能为空')
    detail = [{'fid': r.get('fid'), 'name': r.get('file_name')} for r in record_list]
    _post_api('file/recycle/remove', {
        'select_mode': 2,
        'record_list': record_list,
    }, action='recycle_remove', detail=detail)
    return {'ok': True, 'count': len(record_list)}


def query_task(task_id, timeout=30):
    """轮询异步任务直到 status=2。"""
    import random
    start = time.time()
    retry = 0
    while time.time() - start < timeout:
        url = (Q.HOST + f'task?pr=ucpro&fr=pc&uc_param_str=&task_id={task_id}'
               f'&retry_index={retry}&__dt={int(random.uniform(1, 5) * 60000)}&__t={time.time()}')
        s, b = Q.get(url)
        d = json.loads(b)
        if d.get('code') != 0:
            raise RuntimeError(f"task {d.get('code')}: {d.get('message')}")
        data = d.get('data') or {}
        if data.get('status') == 2:
            return {'done': True, 'title': data.get('task_title'), 'task_id': task_id}
        retry += 1
        time.sleep(0.5)
    return {'done': False, 'task_id': task_id, 'note': '超时，任务可能仍在执行'}


# ---------------------------------------------------------------------------
# 分享管理（能力移植自 QuarkManager MIT 项目，接口参数经实测校正）
#   create_share : POST share        -> 轮询 task -> POST share/password 取详情
#   list_shares  : GET  share/mypage/detail
#   delete_share : POST share/delete  （注意：必须传 share_ids 数组，
#                  传单个 share_id 接口返回 ok 但实际不删除 —— 上游实现的 bug）
# ---------------------------------------------------------------------------

def create_share(fids, title='', expire_days=0, password=''):
    """创建分享链接。返回 {share_url, share_id, pwd_id, passcode}。

    fids       : 文件 id 列表（可含目录）
    title      : 分享标题，空则用第一个文件名
    expire_days: 有效天数，0 = 永久
    password   : 提取码，空 = 无提取码
    """
    if not fids:
        raise ValueError('fids 不能为空')
    title = (title or '').strip()
    payload = {
        'fid_list': list(fids),
        'title': title,
        'url_type': 2 if password else 1,   # 1=公开链接, 2=私密链接
        'expired_type': 1 if not expire_days else 2,
    }
    if expire_days:
        payload['expired_at'] = int((time.time() + expire_days * 86400) * 1000)
    if password:
        # 夸克要求提取码恰好 4 位（数字或字母），否则报 41000 提取码不符合规范
        if len(password) != 4:
            raise ValueError('提取码必须是 4 位数字或字母')
        payload['passcode'] = password

    d = _post_api('share', payload, action='create_share',
                  detail={'fids': fids, 'title': title,
                          'expire_days': expire_days, 'has_pwd': bool(password)})
    task_id = (d.get('data') or {}).get('task_id')
    if not task_id:
        raise RuntimeError('创建分享未返回 task_id')

    # 轮询任务直到完成，拿到 share_id
    share_id = None
    start = time.time()
    retry = 0
    while time.time() - start < 30:
        url = (Q.HOST + f'task?pr=ucpro&fr=pc&uc_param_str=&task_id={task_id}'
               f'&retry_index={retry}')
        s, b = Q.get(url)
        tdata = (json.loads(b).get('data') or {})
        if tdata.get('status') == 2:
            share_id = tdata.get('share_id')
            break
        if tdata.get('status') == 3:
            raise RuntimeError('创建分享失败: ' + str(tdata.get('message')))
        retry += 1
        time.sleep(0.6)
    if not share_id:
        raise RuntimeError('创建分享超时')

    info = get_share_detail(share_id)
    info['task_id'] = task_id
    return info


def get_share_detail(share_id):
    """按 share_id 取分享详情（含 share_url / pwd_id）。"""
    d = _post_api('share/password', {'share_id': share_id},
                  action='get_share_detail', detail={'share_id': share_id})
    data = d.get('data') or {}
    return {
        'share_id': share_id,
        'share_url': data.get('share_url'),
        'pwd_id': data.get('pwd_id'),
        'title': data.get('title'),
        'url_type': data.get('url_type'),
        'expired_type': data.get('expired_type'),
        'expired_at': data.get('expired_at'),
        'file_num': data.get('file_num'),
        'size': data.get('size'),
    }


def list_shares(page=1, size=50):
    """我的分享列表。"""
    url = (Q.HOST + 'share/mypage/detail?pr=ucpro&fr=pc'
           f'&_page={page}&_size={size}&_order_field=created_at'
           '&_order_type=desc&_fetch_total=1&_fetch_notify_follow=1')
    s, b = Q.get(url)
    d = json.loads(b)
    if d.get('code') != 0:
        raise RuntimeError(f"share/mypage/detail {d.get('code')}: {d.get('message')}")
    data = d.get('data') or {}
    lst = data.get('list') or []
    out = []
    for it in lst:
        out.append({
            'share_id': it.get('share_id'),
            'pwd_id': it.get('pwd_id'),
            'share_url': it.get('share_url'),
            'title': it.get('title'),
            'url_type': it.get('url_type'),
            'expired_type': it.get('expired_type'),
            'expired_at': it.get('expired_at'),
            'file_num': it.get('file_num'),
            'created_at': it.get('created_at'),
            'expired_left': it.get('expired_left'),
            'click_pv': it.get('click_pv'),
            'save_pv': it.get('save_pv'),
            'download_pv': it.get('download_pv'),
            'status': it.get('status'),
            'first_file': (it.get('first_file') or {}).get('file_name'),
        })
    return out


def delete_share(share_ids):
    """删除分享。注意必须传 share_ids 数组——传单个 share_id 会静默失败。"""
    if not share_ids:
        raise ValueError('share_ids 不能为空')
    if isinstance(share_ids, str):
        share_ids = [share_ids]
    _post_api('share/delete', {'share_ids': list(share_ids)},
              action='delete_share', detail={'share_ids': list(share_ids)})
    return {'ok': True, 'count': len(share_ids)}



# ---------------------------------------------------------------------------
# 上传（阿里云 OSS 分片上传，5 步：pre -> hash -> part* -> commit -> finish）
# 参考 OpenList drivers/quark_uc/{driver.go,util.go}
# 所有写操作统一写审计日志；本模块只提供能力，不主动调用。
# ---------------------------------------------------------------------------
OSS_UA = 'aliyun-sdk-js/6.6.1 Chrome 98.0.4758.80 on Windows 10 64-bit'


def _oss_time():
    """Go http.TimeFormat: Mon, 02 Jan 2006 15:04:05 GMT"""
    import email.utils
    return email.utils.formatdate(usegmt=True)


def _upload_post(path, payload, action, detail):
    """上传类 POST，统一审计。"""
    url = Q.HOST + path + '?pr=ucpro&fr=pc'
    s, b = Q.post(url, payload)
    try:
        d = json.loads(b)
    except Exception:
        _audit(action, detail, False, {'raw': b[:300]})
        raise RuntimeError('上传 API 返回非 JSON: ' + b[:200])
    ok = d.get('code') == 0
    _audit(action, detail, ok, {'code': d.get('code'), 'message': d.get('message')})
    if not ok:
        raise RuntimeError(f"{path} {d.get('code')}: {d.get('message')}")
    return d


def upload_pre(local_path, pdir_fid='0', display_name=None):
    """步骤1：预上传。返回 (pre_data, metadata, md5, sha1)。
    若服务端 finish=True 表示秒传成功。"""
    import mimetypes
    with open(local_path, 'rb') as f:
        data = f.read()
    md5 = hashlib.md5(data).hexdigest()
    sha1 = hashlib.sha1(data).hexdigest()
    name = display_name or os.path.basename(local_path)
    mime = mimetypes.guess_type(name)[0] or 'application/octet-stream'
    now = int(time.time() * 1000)
    payload = {
        'ccp_hash_update': True,
        'dir_name': '',
        'file_name': name,
        'format_type': mime,
        'l_created_at': now,
        'l_updated_at': now,
        'pdir_fid': pdir_fid,
        'size': len(data),
        'md5': md5,
        'sha1': sha1,
    }
    d = _upload_post('file/upload/pre', payload, 'upload_pre',
                     {'name': name, 'size': len(data), 'pdir': pdir_fid})
    return d.get('data') or {}, d.get('metadata') or {}, md5, sha1


def upload_hash(md5, sha1, task_id):
    """步骤2：hash 秒传检测。返回 True 表示服务端已有该文件（秒传成功）。"""
    d = _upload_post('file/update/hash', {'md5': md5, 'sha1': sha1, 'task_id': task_id},
                     'upload_hash', {'task_id': task_id, 'md5': md5})
    return bool((d.get('data') or {}).get('finish'))


def _oss_auth(task_id, auth_info, auth_meta):
    """换取 OSS 临时签名 key。"""
    d = _upload_post('file/upload/auth', {
        'auth_info': auth_info, 'auth_meta': auth_meta, 'task_id': task_id,
    }, 'upload_auth', {'task_id': task_id})
    return (d.get('data') or {}).get('auth_key')


def _oss_put(pre, mime, part_number, chunk, ts):
    """PUT 单个分片到 OSS，返回 ETag。"""
    import urllib.request
    import urllib.error
    bucket = pre['bucket']
    obj_key = pre['obj_key']
    upload_id = pre['upload_id']
    url = f"https://{bucket}.{pre['upload_url'][7:]}/{obj_key}"
    meta = (f"PUT\n\n{mime}\n{ts}\nx-oss-date:{ts}\n"
            f"x-oss-user-agent:{OSS_UA}\n"
            f"/{bucket}/{obj_key}?partNumber={part_number}&uploadId={upload_id}")
    key = _oss_auth(pre['task_id'], pre['auth_info'], meta)
    q = urllib.parse.urlencode({'partNumber': part_number, 'uploadId': upload_id})
    req = urllib.request.Request(url + '?' + q, data=chunk, method='PUT', headers={
        'Authorization': key,
        'Content-Type': mime,
        'Referer': 'https://pan.quark.cn/',
        'x-oss-date': ts,
        'x-oss-user-agent': OSS_UA,
        'User-Agent': Q.UA,
    })
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with op.open(req, timeout=60) as r:
            return r.headers.get('ETag') or r.headers.get('Etag') or ''
    except urllib.error.HTTPError as e:
        body = e.read().decode('utf-8', 'replace')
        raise RuntimeError(f"OSS PUT part {part_number} 失败 {e.code}: {body[:400]}")


def _oss_commit(pre, etags):
    """合并分片（POST XML 到 OSS）。"""
    import urllib.request
    import urllib.error
    import base64
    bucket = pre['bucket']
    obj_key = pre['obj_key']
    upload_id = pre['upload_id']
    ts = _oss_time()
    xml = '<?xml version="1.0" encoding="UTF-8"?>\n<CompleteMultipartUpload>\n'
    for i, tag in enumerate(etags, 1):
        xml += f'<Part>\n<PartNumber>{i}</PartNumber>\n<ETag>{tag}</ETag>\n</Part>\n'
    xml += '</CompleteMultipartUpload>'
    content_md5 = base64.b64encode(hashlib.md5(xml.encode()).digest()).decode()
    cb = json.dumps(pre['callback'], separators=(',', ':'), ensure_ascii=False).encode()
    cb_b64 = base64.b64encode(cb).decode()
    meta = (f"POST\n{content_md5}\napplication/xml\n{ts}\n"
            f"x-oss-callback:{cb_b64}\nx-oss-date:{ts}\n"
            f"x-oss-user-agent:{OSS_UA}\n"
            f"/{bucket}/{obj_key}?uploadId={upload_id}")
    key = _oss_auth(pre['task_id'], pre['auth_info'], meta)
    url = f"https://{bucket}.{pre['upload_url'][7:]}/{obj_key}"
    url += '?' + urllib.parse.urlencode({'uploadId': upload_id})
    req = urllib.request.Request(url, data=xml.encode(), method='POST', headers={
        'Authorization': key,
        'Content-MD5': content_md5,
        'Content-Type': 'application/xml',
        'Referer': 'https://pan.quark.cn/',
        'x-oss-callback': cb_b64,
        'x-oss-date': ts,
        'x-oss-user-agent': OSS_UA,
        'User-Agent': Q.UA,
    })
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with op.open(req, timeout=60) as r:
            if r.status != 200:
                raise RuntimeError(f"OSS commit 状态 {r.status}")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"OSS commit 失败 {e.code}: {e.read().decode('utf-8','replace')[:400]}")


def upload_finish(pre):
    """步骤5：完成上传，落库。"""
    d = _upload_post('file/upload/finish', {
        'obj_key': pre['obj_key'], 'task_id': pre['task_id'],
    }, 'upload_finish', {'task_id': pre['task_id'], 'obj_key': pre['obj_key']})
    return {'ok': True, 'fid': pre.get('fid'), 'file_name': pre.get('file_name')}


def upload_file(local_path, pdir_fid='0', display_name=None, progress=None):
    """完整上传流程。progress(pct, note) 可选回调。
    返回 {'mode': 'instant'|'full', 'fid':..., 'name':..., 'size':...}"""
    def note(p, s):
        if progress:
            progress(p, s)

    note(0, '预上传')
    pre, meta, md5, sha1 = upload_pre(local_path, pdir_fid, display_name)
    if pre.get('finish'):
        _audit('upload_instant', {'name': display_name or os.path.basename(local_path)}, True)
        return {'mode': 'instant', 'fid': pre.get('fid'),
                'name': display_name or os.path.basename(local_path)}

    note(5, '检测秒传')
    if upload_hash(md5, sha1, pre['task_id']):
        _audit('upload_instant', {'name': display_name or os.path.basename(local_path)}, True)
        return {'mode': 'instant', 'fid': pre.get('fid'),
                'name': display_name or os.path.basename(local_path)}

    part_size = int(meta.get('part_size') or 10 * 1024 * 1024)
    mime = pre.get('format_type') or 'application/octet-stream'
    with open(local_path, 'rb') as f:
        data = f.read()
    total = len(data)
    n_parts = max(1, (total + part_size - 1) // part_size)
    ts = _oss_time()
    etags = []
    for i in range(n_parts):
        chunk = data[i * part_size:(i + 1) * part_size]
        tag = _oss_put(pre, mime, i + 1, chunk, ts)
        etags.append(tag)
        note(5 + int(85 * (i + 1) / n_parts), f'分片 {i+1}/{n_parts}')

    note(92, '合并分片')
    _oss_commit(pre, etags)
    note(97, '完成')
    result = upload_finish(pre)
    result.update({'mode': 'full', 'size': total,
                   'name': display_name or os.path.basename(local_path)})
    note(100, '完成')
    return result


def read_log(limit=100):
    """读取操作审计日志（最近 N 条，倒序）。"""
    if not os.path.exists(LOG_FILE):
        return []
    with open(LOG_FILE, encoding='utf-8') as f:
        lines = [x.strip() for x in f if x.strip()]
    out = []
    for line in lines[-limit:]:
        try:
            out.append(json.loads(line))
        except Exception:
            pass
    out.reverse()
    return out


def find_duplicates(items):
    """按 (文件名, 大小) 分组找重复文件。"""
    groups = defaultdict(list)
    for it in items:
        if it['dir']:
            continue
        groups[(it['name'], it['size'])].append(it)
    dups = [v for v in groups.values() if len(v) > 1]
    dups.sort(key=lambda g: -(len(g) - 1) * g[0]['size'])
    return dups


def stats(items):
    files = [i for i in items if not i['dir']]
    dirs = [i for i in items if i['dir']]
    ext = defaultdict(lambda: [0, 0])
    for f in files:
        ext[f['ext'] or '(无扩展名)'][0] += 1
        ext[f['ext'] or '(无扩展名)'][1] += f['size']
    return {
        'file_count': len(files),
        'dir_count': len(dirs),
        'total_size': sum(f['size'] for f in files),
        'by_ext': sorted(
            [{'ext': k, 'count': v[0], 'size': v[1]} for k, v in ext.items()],
            key=lambda x: -x['size']),
    }


def cookie_info():
    """返回 Cookie 数量与关键登录字段的过期时间。"""
    with open(os.path.join(BASE, '_probe_out', 'quark_cookies.json'), encoding='utf-8') as f:
        cookies = json.load(f)
    keys = ['__pus', '__puus', '__pugs', '__uid']
    info = []
    for c in cookies:
        if c['name'] in keys:
            exp = c.get('expires')
            info.append({
                'name': c['name'],
                'expires': exp,
                'expire_str': time.strftime('%Y-%m-%d', time.localtime(exp)) if exp and exp > 0 else '会话',
            })
    return {'count': len(cookies), 'auth': info}


if __name__ == '__main__':
    print('Cookie:', cookie_info())
    items = scan_all(use_cache=False)
    st = stats(items)
    print(f"扫描完成: {st['file_count']} 文件, {st['dir_count']} 目录, "
          f"{st['total_size']/1024**3:.2f} GB")
    print('类型 TOP10:')
    for e in st['by_ext'][:10]:
        print(f"  {e['ext']:<14} {e['count']:>5} 个  {e['size']/1024**3:>7.2f} GB")
    dups = find_duplicates(items)
    print(f'重复组: {len(dups)}')
