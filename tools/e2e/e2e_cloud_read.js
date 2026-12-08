// 验证安全边界：前台匿名角色对 price_reports 只能写、不能读。
// 期望 SELECT 被拒（42501 或权限不足），而不是返回已写入的行。
const { spawn } = require('child_process');
const http = require('http');
const os = require('os');
const path = require('path');

const CHROME = process.env.CHROME_PATH;
const TARGET = process.env.TARGET_URL;
const PORT = 9334;

function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }
function api(method, p) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port: PORT, path: p, method }, res => {
      let d = ''; res.on('data', c => d += c); res.on('end', () => resolve(d));
    });
    req.on('error', reject); req.end();
  });
}

(async () => {
  const prof = path.join(os.tmpdir(), 'cdp-prof-r-' + Date.now());
  const chrome = spawn(CHROME, [
    '--headless=new', '--disable-gpu', '--no-proxy-server', '--no-sandbox',
    '--remote-debugging-port=' + PORT, '--user-data-dir=' + prof, 'about:blank'
  ], { stdio: 'ignore' });

  let ok = false;
  for (let i = 0; i < 60; i++) {
    try { await api('GET', '/json/version'); ok = true; break; } catch (e) { await sleep(250); }
  }
  if (!ok) { console.log('RESULT: chrome 未就绪'); chrome.kill(); process.exit(1); }

  const created = JSON.parse(await api('PUT', '/json/new?' + encodeURIComponent(TARGET)));
  const ws = new WebSocket(created.webSocketDebuggerUrl);
  let id = 0; const pending = new Map();
  ws.addEventListener('message', ev => {
    let m; try { m = JSON.parse(ev.data); } catch (e) { return; }
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
  });
  function send(method, params) {
    return new Promise(resolve => {
      const mid = ++id; pending.set(mid, resolve);
      ws.send(JSON.stringify({ id: mid, method, params: params || {} }));
    });
  }
  await new Promise(r => ws.addEventListener('open', r));
  await send('Runtime.enable');
  await sleep(3500);

  const expr = `(async () => {
    for (let i = 0; i < 80 && !window.WorkBuddyCloud; i++) await new Promise(r => setTimeout(r, 250));
    if (!window.WorkBuddyCloud) return 'sdk_not_loaded';
    const cfg = { endpoint: location.origin, publishableKey: window.__PK__ };
    return 'need_pk';
  })()`;

  // 直接从页面里取已初始化的客户端：点一次按钮让模块初始化不现实，
  // 这里改用页面已有的 CLOUD_CFG（内联脚本里可见）
  const expr2 = `(async () => {
    for (let i = 0; i < 80 && !window.WorkBuddyCloud; i++) await new Promise(r => setTimeout(r, 250));
    if (!window.WorkBuddyCloud) return 'sdk_not_loaded';
    const src = Array.from(document.querySelectorAll('script')).map(s => s.textContent).join(' ');
    const m = src.match(/wbpk_[A-Za-z0-9_]+/);
    if (!m) return 'pk_not_found,len=' + src.length;
    const pk = m[0];
    const c = window.WorkBuddyCloud.createWorkBuddyCloud({
      endpoint: location.origin,
      publishableKey: pk
    });
    const out = [];
    try {
      const r = await c.database.from('price_reports').select('id, product_name, actual_price');
      out.push('error=' + (r.error ? ((r.error.code || '?') + ':' + (r.error.message || '')) : 'none'));
      out.push('rows=' + (Array.isArray(r.data) ? r.data.length : JSON.stringify(r.data)));
    } catch (e) {
      out.push('throw=' + ((e && e.message) || e));
    }
    return out.join(' | ');
  })()`;

  const res = await send('Runtime.evaluate', { expression: expr2, awaitPromise: true, returnByValue: true });
  if (res.result && res.result.exceptionDetails) {
    console.log('RESULT: 异常 ' + JSON.stringify(res.result.exceptionDetails).slice(0, 300));
  } else {
    console.log('RESULT: ' + (res.result.result && res.result.result.value));
  }
  try { ws.close(); } catch (e) {}
  chrome.kill(); await sleep(400); process.exit(0);
})();
