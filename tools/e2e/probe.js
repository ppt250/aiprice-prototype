// 在真实浏览器里跑一段 JS 并把结果打出来（v2.17）。
//
// 为什么需要它：静态断言证明不了「页面高 170825px」这种事到底是布局炸了还是行数太多。
// 有了探针，量一个元素的实际盒子/行数/计算样式只要一条命令，不用改测试、不用截图猜。
//
// 用法：
//   TARGET_URL=http://127.0.0.1:8822/market/category/chatgpt-plus \
//     JS="document.querySelectorAll('table tr').length" node tools/e2e/probe.js
//   VW=414 JS="..." node tools/e2e/probe.js
const { spawn } = require('child_process');
const http = require('http');
const os = require('os');
const path = require('path');

const BROWSER = process.env.CHROME_PATH || 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const TARGET = process.env.TARGET_URL || 'http://127.0.0.1:8822/';
const PORT = Number(process.env.CDP_PORT || 9488);
const W = Number(process.env.VW || 1180);
const H = Number(process.env.VH || 900);
const JS = process.env.JS || 'document.documentElement.scrollHeight';

const sleep = ms => new Promise(r => setTimeout(r, ms));
const api = (method, p) => new Promise((resolve, reject) => {
  const req = http.request({ host: '127.0.0.1', port: PORT, path: p, method }, res => {
    let d = ''; res.on('data', c => d += c); res.on('end', () => resolve(d));
  });
  req.on('error', reject); req.end();
});

(async () => {
  const proc = spawn(BROWSER, [
    '--headless=new', '--disable-gpu', '--no-proxy-server', '--no-sandbox',
    '--remote-debugging-port=' + PORT, '--user-data-dir=' + path.join(os.tmpdir(), 'cdp-probe-' + Date.now()),
    'about:blank'
  ], { stdio: 'ignore' });

  let ready = false;
  for (let i = 0; i < 80; i++) {
    try { await api('GET', '/json/version'); ready = true; break; } catch (e) { await sleep(250); }
  }
  if (!ready) { console.log('调试端口未就绪'); proc.kill(); process.exit(1); }

  const page = JSON.parse(await api('PUT', '/json/new?' + encodeURIComponent(TARGET)));
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let id = 0; const pending = new Map();
  ws.onmessage = ev => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
  };
  const send = (method, params) => new Promise(res => {
    const mid = ++id; pending.set(mid, res); ws.send(JSON.stringify({ id: mid, method, params }));
  });

  await send('Emulation.setDeviceMetricsOverride', { width: W, height: H, deviceScaleFactor: 1, mobile: false });
  await send('Page.enable'); await send('Runtime.enable');
  await send('Page.reload');
  await sleep(1000);

  const r = await send('Runtime.evaluate', { expression: JS, awaitPromise: true, returnByValue: true });
  if (r.result && r.result.exceptionDetails) {
    console.log('抛错：' + JSON.stringify(r.result.exceptionDetails.text || r.result.exceptionDetails));
  } else {
    console.log(JSON.stringify(r.result && r.result.result ? r.result.result.value : null, null, 1));
  }
  proc.kill(); process.exit(0);
})();
