"""带登录 cookie 的夸克 API 客户端（用于走 file/download 拿原文件）"""
import json, urllib.request, urllib.parse, urllib.error, http.cookiejar

COOKIE_FILE = '_probe_out/quark_cookies.json'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
# 分享链接的 pwd_id（可选）。示例占位，实际使用时传入你自己的分享 ID。
PWD = ''
HOST = 'https://drive-h.quark.cn/1/clouddrive/'

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def load_cookies():
    jar = http.cookiejar.CookieJar()
    for c in json.load(open(COOKIE_FILE, encoding='utf-8')):
        dom = c['domain']
        jar.set_cookie(http.cookiejar.Cookie(
            version=0, name=c['name'], value=c['value'], port=None, port_specified=False,
            domain=dom, domain_specified=True, domain_initial_dot=dom.startswith('.'),
            path=c.get('path') or '/', path_specified=True,
            secure=bool(c.get('secure')), expires=c.get('expires') or None,
            discard=False, comment=None, comment_url=None, rest={}, rfc2109=False))
    _opener.add_handler(urllib.request.HTTPCookieProcessor(jar))
    return jar


def jar():
    global _jar
    try:
        return _jar
    except NameError:
        _jar = load_cookies()
        return _jar


def get(url, referer='https://pan.quark.cn/'):
    h = {'User-Agent': UA, 'Accept': 'application/json, text/plain, */*', 'Referer': referer}
    req = urllib.request.Request(url, headers=h)
    try:
        with _opener.open(req, timeout=25) as r:
            return r.status, r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'replace')


def post(url, data, referer='https://pan.quark.cn/'):
    h = {'User-Agent': UA, 'Accept': 'application/json, text/plain, */*',
         'Content-Type': 'application/json', 'Referer': referer, 'Origin': 'https://pan.quark.cn'}
    req = urllib.request.Request(url, data=json.dumps(data).encode(), headers=h, method='POST')
    try:
        with _opener.open(req, timeout=25) as r:
            return r.status, r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'replace')


def get_stoken():
    s, b = post(HOST + f'share/sharepage/token?pr=ucpro&fr=pc&pwd_id={PWD}&passcode=',
                {'pwd_id': PWD, 'passcode': ''})
    d = json.loads(b)
    if d.get('code') != 0:
        raise RuntimeError(f'token failed: {d.get("code")} {d.get("message")}')
    return d['data']['stoken'], d['data']


def list_dir(stoken, pdir_fid, fid_token=None):
    q = urllib.parse.quote(stoken, safe='')
    u = (HOST + f'share/sharepage/detail?pr=ucpro&fr=pc&ver=2&pwd_id={PWD}'
         f'&stoken={q}&pdir_fid={pdir_fid}&force=0&_page=1&_size=100')
    if fid_token:
        u += '&fid_token_list=' + urllib.parse.quote(fid_token, safe='')
    s, b = get(u)
    d = json.loads(b)
    if d.get('code') != 0:
        raise RuntimeError(f'detail failed {pdir_fid}: {d.get("code")} {d.get("message")}')
    return d['data']['list']
