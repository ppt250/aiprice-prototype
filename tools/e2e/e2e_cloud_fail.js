// 验证失败路径不静默：页面加载后模拟断网，再提交一次，必须给用户明确错误提示。
const { spawn } = require('child_process');
const http = require('http');
const os = require('os');
const path = require('path');

const CHROME = process.env.CHROME_PATH;
const TARGET = process.env.TARGET_URL;
const PORT = 9335;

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
  const prof = path.join(os.tmpdir(), 'cdp-prof-f-' + Date.now());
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
  await send('Network.enable');
  await sleep(3500);

  // 先确认 SDK 已加载，再断网
  const pre = await send('Runtime.evaluate', {
    expression: '!!window.WorkBuddyCloud', returnByValue: true
  });
  const sdkOk = pre.result && pre.result.result && pre.result.result.value;
  console.log('sdk_loaded=' + sdkOk);

  await send('Network.emulateNetworkConditions', {
    offline: true, latency: 0, downloadThroughput: 0, uploadThroughput: 0
  });
  await sleep(300);

  const expr = `(async () => {
    const btn = document.querySelector('a.rp-open');
    if (!btn) return 'no_button';
    btn.click();
    await new Promise(r => setTimeout(r, 120));
    document.getElementById('rp-actual').value = '51.00';
    document.getElementById('rp-submit').click();
    const msgEl = document.getElementById('rp-msg');
    let last = '';
    for (let i = 0; i < 60; i++) {
      await new Promise(r => setTimeout(r, 250));
      const t = (msgEl.textContent || '').trim();
      if (t && t !== '提交中…') { last = t; break; }
    }
    const btnSub = document.getElementById('rp-submit');
    return 'msg=' + (last || 'TIMEOUT(无提示=静默失败)') + ' | btn_reenabled=' + (!btnSub.disabled);
  })()`;

  const res = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true });
  if (res.result && res.result.exceptionDetails) {
    console.log('RESULT: 异常 ' + JSON.stringify(res.result.exceptionDetails).slice(0, 200));
  } else {
    console.log('RESULT: ' + (res.result.result && res.result.result.value));
  }
  try { ws.close(); } catch (e) {}
  chrome.kill(); await sleep(400); process.exit(0);
})();
