// 桌面/手机通用的整页截图工具（v2.17）。
// 为什么要它：headless Chrome 的 --screenshot --window-size=414 是「窗口」尺寸不是
// 布局视口，媒体查询按窗口算、内容却按布局算，给过我们一次「按钮消失」的假象
// （v2.16 实踩）。这里一律走 CDP 的 Emulation.setDeviceMetricsOverride，
// 量出来的就是真实布局视口。
//
// 用法：
//   TARGET_URL=http://127.0.0.1:8822/ VW=1180 SHOT=../shot.png node tools/e2e/shot.js
//   VW=414 MOBILE=1 SHOT=../shot-mobile.png node tools/e2e/shot.js
const { spawn } = require('child_process');
const http = require('http');
const os = require('os');
const path = require('path');
const fs = require('fs');

const BROWSER = process.env.CHROME_PATH || 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const TARGET = process.env.TARGET_URL || 'http://127.0.0.1:8822/';
const PORT = Number(process.env.CDP_PORT || 9447);
const W = Number(process.env.VW || 1180);
const H = Number(process.env.VH || 900);
const MOBILE = process.env.MOBILE === '1';
const SHOT = process.env.SHOT || 'shot.png';
const FULL = process.env.FULL !== '0';
const SCROLL = Number(process.env.SCROLL || 0);   // 截第二屏时用它，不必改视口高度
const INJECT = process.env.INJECT || '';          // 截图前注入的 JS（A/B 布局对比用，
                                                  // 不必改样式表再重启服务）

const sleep = ms => new Promise(r => setTimeout(r, ms));
const api = (method, p) => new Promise((resolve, reject) => {
  const req = http.request({ host: '127.0.0.1', port: PORT, path: p, method }, res => {
    let d = ''; res.on('data', c => d += c); res.on('end', () => resolve(d));
  });
  req.on('error', reject); req.end();
});

(async () => {
  const prof = path.join(os.tmpdir(), 'cdp-shot-' + Date.now());
  const proc = spawn(BROWSER, [
    '--headless=new', '--disable-gpu', '--no-proxy-server', '--no-sandbox',
    '--remote-debugging-port=' + PORT, '--user-data-dir=' + prof, 'about:blank'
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
  const ev = async expr => {
    const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true });
    return r.result && r.result.result ? r.result.result.value : undefined;
  };

  await send('Emulation.setDeviceMetricsOverride',
    { width: W, height: H, deviceScaleFactor: 2, mobile: MOBILE });
  await send('Page.enable'); await send('Runtime.enable');
  await send('Page.reload');
  await sleep(900);
  if (SCROLL) { await ev(`window.scrollTo(0, ${SCROLL})`); await sleep(250); }
  if (INJECT) { await ev(INJECT); await sleep(200); }

  const diag = await ev(`(()=>{
    const d=document.documentElement;
    return {scrollW:d.scrollWidth, innerW:window.innerWidth, h:d.scrollHeight,
            overflowX:d.scrollWidth>window.innerWidth+1};
  })()`);
  if (diag && diag.overflowX) console.log('警告：出现横向溢出 ' + JSON.stringify(diag));

  const MAXH = Number(process.env.MAXH || 16000);   // Chrome 单张截图上限约 16000px
  const clipH = Math.min(diag.h, MAXH);
  const shot = await send('Page.captureScreenshot',
    { format: 'png', captureBeyondViewport: !!FULL,
      clip: FULL && diag.h > MAXH ? { x: 0, y: 0, width: W, height: clipH, scale: 1 } : undefined });
  if (!shot.result || !shot.result.data) {
    console.log('截图失败：' + JSON.stringify(shot.error || shot).slice(0, 300));
    proc.kill(); process.exit(1);
  }
  if (diag.h > MAXH) console.log(`注意：页面高 ${diag.h}，超过单张上限 ${MAXH}，只截了前 ${clipH}px`);
  fs.writeFileSync(SHOT, Buffer.from(shot.result.data, 'base64'));
  console.log(`已存 ${SHOT}｜${W}x${H}${MOBILE ? ' 手机' : ' 桌面'}｜页面高 ${diag && diag.h}｜横向溢出 ${diag && diag.overflowX}`);
  proc.kill();
  process.exit(0);
})();
