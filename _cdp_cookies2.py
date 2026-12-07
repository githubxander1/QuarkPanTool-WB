import json, subprocess, os, textwrap

node_script = r'''
import fs from 'node:fs';
const WS = process.argv[2];
(async () => {
  const ws = new WebSocket(WS);
  let id = 0;
  const pending = new Map();
  const send = (method, params = {}, sessionId) => new Promise((res, rej) => {
    const mid = ++id;
    pending.set(mid, { res, rej });
    ws.send(JSON.stringify({ id: mid, method, params, ...(sessionId ? { sessionId } : {}) }));
  });
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) {
      const { res, rej } = pending.get(m.id);
      pending.delete(m.id);
      m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result);
    }
  };
  await new Promise((r) => (ws.onopen = r));
  const t = await send('Target.getTargets');
  const tg = t.targetInfos.find(x => x.type === 'page' && x.url.includes('pan.quark.cn'));
  console.log('TARGET:', tg && tg.url);
  const a = await send('Target.attachToTarget', { targetId: tg.targetId, flatten: true });
  const sid = a.sessionId;
  const r = await send('Network.getCookies', { urls: ['https://pan.quark.cn', 'https://drive-h.quark.cn', 'https://drive-pc.quark.cn'] }, sid);
  const cookies = r.cookies;
  console.log('COOKIE_COUNT:', cookies.length);
  for (const c of cookies) {
    console.log(`  ${c.domain.padEnd(26)} ${String(c.name).padEnd(26)} len=${String(c.value.length).padEnd(6)} httpOnly=${c.httpOnly}`);
  }
  fs.writeFileSync('_probe_out/quark_cookies.json', JSON.stringify(cookies.map(c => ({name:c.name,value:c.value,domain:c.domain,path:c.path,expires:c.expires,httpOnly:c.httpOnly,secure:c.secure})), null, 1));
  console.log('SAVED');
  ws.close();
})().catch(e => { console.error('ERR', e.message); process.exit(1); });
'''

os.makedirs('_probe_out', exist_ok=True)
with open('_probe_out/_cookies.mjs', 'w', encoding='utf-8') as f:
    f.write(node_script)

ws = subprocess.run([
    'python', '-c',
    "import json,urllib.request;"
    "op=urllib.request.build_opener(urllib.request.ProxyHandler({}));"
    "tabs=json.load(op.open('http://127.0.0.1:9222/json/list',timeout=10));"
    "print(next(t['webSocketDebuggerUrl'] for t in tabs if t.get('type')=='page' and 'pan.quark.cn' in t.get('url','')))"
], capture_output=True, text=True, cwd=os.getcwd())
ws_url = ws.stdout.strip()
print('WS:', ws_url)
if not ws_url:
    print('no quark page'); raise SystemExit(1)
r = subprocess.run(['node', '_probe_out/_cookies.mjs', ws_url], capture_output=True, text=True, cwd=os.getcwd())
print(r.stdout)
print(r.stderr[:2000])
