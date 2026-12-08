// 线上云服务端到端验证：在真实页面上下文里走一遍「价格纠错」上报。
// 用 CDP 直连 Chrome，在页面的 Origin 下执行 SDK 调用——本地 127.0.0.1 因 Origin 不匹配无法验证。
const { spawn } = require('child_process');
const http = require('http');
const os = require('os');
const path = require('path');

const CHROME = process.env.CHROME_PATH;
const TARGET = process.env.TARGET_URL;
const PORT = 9333;

function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

function api(method, p) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port: PORT, path: p, method }, res => {
      let d = '';
      res.on('data', c => d += c);
      res.on('end', () => resolve(d));
    });
    req.on('error', reject);
    req.end();
  });
}

(async () => {
  const prof = path.join(os.tmpdir(), 'cdp-prof-' + Date.now());
  const chrome = spawn(CHROME, [
    '--headless=new', '--disable-gpu', '--no-proxy-server', '--no-sandbox',
    '--remote-debugging-port=' + PORT, '--user-data-dir=' + prof, 'about:blank'
  ], { stdio: 'ignore' });

  let ok = false;
  for (let i = 0; i < 60; i++) {
    try { await api('GET', '/json/version'); ok = true; break; } catch (e) { await sleep(250); }
  }
  if (!ok) { console.log('RESULT: chrome 调试端口未就绪'); chrome.kill(); process.exit(1); }

  const created = JSON.parse(await api('PUT', '/json/new?' + encodeURIComponent(TARGET)));
  const wsUrl = created.webSocketDebuggerUrl;
  if (!wsUrl) { console.log('RESULT: 无法创建标签页', JSON.stringify(created).slice(0, 200)); chrome.kill(); process.exit(1); }

  const ws = new WebSocket(wsUrl);
  let id = 0;
  const pending = new Map();
  ws.addEventListener('message', ev => {
    let m; try { m = JSON.parse(ev.data); } catch (e) { return; }
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
  });
  function send(method, params) {
    return new Promise(resolve => {
      const mid = ++id;
      pending.set(mid, resolve);
      ws.send(JSON.stringify({ id: mid, method, params: params || {} }));
    });
  }
  await new Promise(r => ws.addEventListener('open', r));
  await send('Runtime.enable');
  await sleep(3500); // 等页面与 CDN 脚本

  const expr = `(async () => {
    const log = [];
    for (let i = 0; i < 80 && !window.WorkBuddyCloud; i++) await new Promise(r => setTimeout(r, 250));
    log.push('sdk_loaded=' + (!!window.WorkBuddyCloud));
    if (!window.WorkBuddyCloud) {
      const s = document.querySelector('script[src*="workbuddy-cloud-sdk"]');
      log.push('script_tag=' + (s ? 'present' : 'missing'));
      return log.join(' | ');
    }
    const btn = document.querySelector('a.rp-open');
    if (!btn) { log.push('no_report_button'); return log.join(' | '); }
    log.push('row=' + (btn.getAttribute('data-p') || '').slice(0, 18));
    log.push('slug=' + btn.getAttribute('data-s'));
    log.push('listed=' + btn.getAttribute('data-price'));
    btn.click();
    await new Promise(r => setTimeout(r, 150));
    const layer = document.getElementById('rp-layer');
    log.push('dialog_open=' + (layer.className === ''));
    document.getElementById('rp-actual').value = '46.50';
    document.getElementById('rp-note').value = 'E2E cloud check: merchant page shows 46.50';
    document.getElementById('rp-submit').click();
    const msgEl = document.getElementById('rp-msg');
    let last = '';
    for (let i = 0; i < 100; i++) {
      await new Promise(r => setTimeout(r, 250));
      const t = (msgEl.textContent || '').trim();
      if (t && t.indexOf('提交中') !== 0) { last = t; log.push('msg=' + t); log.push('msg_cls=' + msgEl.className); break; }
    }
    if (!last) log.push('msg=timeout');
    return log.join(' | ');
  })()`;

  const res = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true });
  const val = res.result && res.result.result;
  if (res.result && res.result.exceptionDetails) {
    console.log('RESULT: 执行异常 ' + JSON.stringify(res.result.exceptionDetails).slice(0, 300));
  } else {
    console.log('RESULT: ' + (val && val.value));
  }

  try { ws.close(); } catch (e) {}
  chrome.kill();
  await sleep(400);
  process.exit(0);
})();
