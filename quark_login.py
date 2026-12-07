"""夸克网盘登录态管理（纯标准库，不依赖 CDP / 扫码 / APP）。

提供：
1. parse_cookie_string(text)  —— 从浏览器复制的 Cookie 字符串解析成 JSON 列表
2. verify_cookies(cookies)    —— 实际调 API 验证登录态是否有效
3. save_cookies(cookies)      —— 原子写入 _probe_out/quark_cookies.json
4. import_login(text)         —— 一步完成：解析 → 验证 → 保存

用户在浏览器网页版用手机号验证码登录后，把 Cookie 粘进来即可。
"""
import os
import json
import time
import urllib.request
import urllib.error
import http.cookiejar

BASE = os.path.dirname(os.path.abspath(__file__))
COOKIE_FILE = os.path.join(BASE, '_probe_out', 'quark_cookies.json')
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
HOST = 'https://drive-h.quark.cn/1/clouddrive/'
DOMAINS = ['.quark.cn', 'pan.quark.cn', 'drive-h.quark.cn', 'drive-pc.quark.cn', 'uop.quark.cn']

# 关键 Cookie：缺这些基本可判定登录态无效
AUTH_KEYS = ('__pus', '__puus', '__uid')


def parse_cookie_string(text):
    """解析 Cookie 字符串（支持 `a=b; c=d` 格式、JSON 数组、cURL 的 -H 'cookie:...'）。"""
    text = (text or '').strip()
    if not text:
        raise ValueError('Cookie 不能为空')

    # 支持 JSON 数组（从 CDP 导出的格式）
    if text.startswith('['):
        arr = json.loads(text)
        out = []
        for c in arr:
            if not isinstance(c, dict) or 'name' not in c:
                continue
            out.append({
                'name': c['name'], 'value': str(c.get('value', '')),
                'domain': c.get('domain') or '.quark.cn',
                'path': c.get('path') or '/',
                'expires': c.get('expires'),
                'httpOnly': bool(c.get('httpOnly')),
                'secure': bool(c.get('secure')),
            })
        if not out:
            raise ValueError('JSON 中没有有效的 Cookie')
        return out

    # 去掉 cURL 的 -H 'cookie: ...' 外壳
    if 'cookie:' in text.lower():
        low = text.lower()
        i = low.find('cookie:')
        text = text[i + 7:].strip().strip("'\"")
        text = text.split('\\n')[0].strip()

    out = []
    for pair in text.split(';'):
        pair = pair.strip()
        if not pair or '=' not in pair:
            continue
        name, value = pair.split('=', 1)
        name = name.strip()
        value = value.strip().strip('"')
        if not name:
            continue
        out.append({
            'name': name, 'value': value,
            'domain': '.quark.cn', 'path': '/',
            'expires': None, 'httpOnly': False, 'secure': True,
        })
    if not out:
        raise ValueError('无法解析 Cookie，请检查格式')
    return out


def _make_opener(cookies):
    jar = http.cookiejar.CookieJar()
    for c in cookies:
        dom = c.get('domain') or '.quark.cn'
        try:
            jar.set_cookie(http.cookiejar.Cookie(
                version=0, name=c['name'], value=c['value'], port=None, port_specified=False,
                domain=dom, domain_specified=True, domain_initial_dot=dom.startswith('.'),
                path=c.get('path') or '/', path_specified=True,
                secure=bool(c.get('secure')), expires=c.get('expires') or None,
                discard=False, comment=None, comment_url=None, rest={}, rfc2109=False))
        except Exception:
            continue
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(jar))


def verify_cookies(cookies, timeout=20):
    """实际调 API 验证 Cookie。返回 (ok, info)。"""
    if not cookies:
        return False, {'error': 'Cookie 列表为空'}
    names = {c['name'] for c in cookies}
    missing = [k for k in AUTH_KEYS if k not in names]
    op = _make_opener(cookies)
    url = HOST + 'file/sort?pr=ucpro&fr=pc&pdir_fid=0&_page=1&_size=1'
    req = urllib.request.Request(url, headers={
        'User-Agent': UA, 'Accept': 'application/json, text/plain, */*',
        'Referer': 'https://pan.quark.cn/',
    })
    try:
        with op.open(req, timeout=timeout) as r:
            d = json.loads(r.read().decode('utf-8', 'replace'))
    except Exception as e:
        return False, {'error': f'验证请求失败: {e}'}
    code = d.get('code')
    ok = code == 0
    info = {
        'code': code,
        'message': d.get('message', ''),
        'cookie_count': len(cookies),
        'missing_auth_keys': missing,
        'total': (d.get('metadata') or {}).get('_total'),
    }
    return ok, info


def save_cookies(cookies, path=None):
    """原子写入 Cookie 文件。"""
    if not cookies:
        raise ValueError('Cookie 列表为空，拒绝保存')
    path = path or COOKIE_FILE
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(cookies, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return len(cookies)


def import_login(text, verify=True):
    """一步完成：解析 → 验证 → 保存。返回 dict。"""
    cookies = parse_cookie_string(text)
    if verify:
        ok, info = verify_cookies(cookies)
        if not ok:
            return {'ok': False, 'error': 'Cookie 验证失败', 'detail': info,
                    'cookie_count': len(cookies)}
    else:
        info = {'note': '跳过验证'}
    n = save_cookies(cookies)
    return {'ok': True, 'count': n, 'detail': info}


def current_status():
    """读取当前 Cookie 并返回状态（数量、关键字段到期时间）。"""
    if not os.path.exists(COOKIE_FILE):
        return {'ok': False, 'error': '未找到 Cookie 文件'}
    with open(COOKIE_FILE, encoding='utf-8') as f:
        cookies = json.load(f)
    ok, info = verify_cookies(cookies)
    auth = []
    for c in cookies:
        if c.get('name') in AUTH_KEYS:
            exp = c.get('expires')
            auth.append({
                'name': c['name'],
                'expire_str': time.strftime('%Y-%m-%d', time.localtime(exp))
                if exp and exp > 0 else '会话',
            })
    return {'ok': ok, 'count': len(cookies), 'auth': auth,
            'detail': info, 'missing': [k for k in AUTH_KEYS
                                        if k not in {c['name'] for c in cookies}]}


if __name__ == '__main__':
    import sys
    if len(sys.argv) > 1:
        result = import_login(sys.argv[1])
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(current_status(), ensure_ascii=False, indent=2))
