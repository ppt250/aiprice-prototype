// v2.16 手机端布局实测：静态断言证明不了「按钮在不在屏幕里」。
// 上一版就是把手机端规则写在基础规则前面，同特异性被压掉——截图里搜索按钮直接消失。
// 这里在真实浏览器里量 getBoundingClientRect，视野外/零宽都算不合格。
const { spawn } = require('child_process');
const http = require('http');
const os = require('os');
const path = require('path');

const BROWSER = process.env.CHROME_PATH || 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const TARGET = process.env.TARGET_URL || 'http://127.0.0.1:8822/market';
const PORT = 9446;
const W = Number(process.env.VW || 414);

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
  const prof = path.join(os.tmpdir(), 'cdp-mob-' + Date.now());
  const proc = spawn(BROWSER, [
    '--headless=new', '--disable-gpu', '--no-proxy-server', '--no-sandbox',
    '--remote-debugging-port=' + PORT, '--user-data-dir=' + prof, 'about:blank'
  ], { stdio: 'ignore' });

  let ready = false;
  for (let i = 0; i < 80; i++) {
    try { await api('GET', '/json/version'); ready = true; break; } catch (e) { await sleep(250); }
  }
  if (!ready) { console.log('RESULT: 调试端口未就绪'); proc.kill(); process.exit(1); }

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
    { width: W, height: 900, deviceScaleFactor: 2, mobile: true });
  await send('Page.enable'); await send('Runtime.enable');
  await send('Page.reload');
  await sleep(1200);

  const ok = [], bad = [], skip = [];
  const t = (n, c, x = '') => { (c ? ok : bad).push(n); console.log((c ? 'PASS ' : 'FAIL ') + n + (c ? '' : ' | ' + x)); };

  const box = sel => ev(`(()=>{const e=document.querySelector(${JSON.stringify(sel)});
    if(!e) return null; const r=e.getBoundingClientRect();
    return {x:Math.round(r.x),y:Math.round(r.y),w:Math.round(r.width),h:Math.round(r.height),
            right:Math.round(r.right),disp:getComputedStyle(e).display};})()`);

  const btn = await box("form.s button");
  t('搜索按钮存在且有尺寸', !!btn && btn.w > 0 && btn.h > 0, JSON.stringify(btn));
  t('搜索按钮在视口内（不溢出右侧）', !!btn && btn.right <= W + 1 && btn.x >= 0, JSON.stringify(btn));

  const inp = await box("form.s input");
  t('搜索输入框在视口内', !!inp && inp.right <= W + 1, JSON.stringify(inp));
  t('输入框与按钮不重叠', !!inp && !!btn && inp.right <= btn.x + 1,
    `input.right=${inp && inp.right} btn.x=${btn && btn.x}`);

  // v2.17：原来写死「价格在第 5 个 td」+「页面必有 .tbl」，产品页与口径页直接误报。
  // 改成按语义找第一个含 ¥ 的单元格，没有表格容器就量文档本身——一个脚本铺满全站页面。
  // 口径页没有价格表，这两条不适用。显式跳过并单独计数——把不适用的检查算成失败，
  // 只会训练人忽略红色（v2.17：第一次跑全站时 /about 常年 5/7）。
  const hasPrice = await ev(`document.body.innerText.includes('¥')`);
  if (hasPrice) {
    const price = await ev(`(()=>{
      for (const r of document.querySelectorAll('table tr')) {
        for (const td of r.children) {
          if (!td.textContent.includes('¥')) continue;
          const b = td.getBoundingClientRect();
          if (b.height <= 0) continue;
          return {x:Math.round(b.x),right:Math.round(b.right),h:Math.round(b.height),
                  color:getComputedStyle(td).color,text:td.textContent.trim().slice(0,12)};
        }
      }
      return null;})()`);
    t('价格单元格已渲染且非零宽', !!price && price.h > 0 && price.text.includes('¥'), JSON.stringify(price));
    t('价格在视口内（没被横向滚动区吃掉）', !!price && price.right <= W + 1 && price.x >= 0, JSON.stringify(price));
  } else {
    skip.push('价格渲染', '价格可见');
    console.log('SKIP 本页无价格表格（2 条不适用）');
  }

  const overflow = await ev(`(()=>{const d=document.querySelector('.tbl'),de=document.documentElement;
    return d ? {sw:d.scrollWidth, cw:d.clientWidth, on:'.tbl'}
             : {sw:de.scrollWidth, cw:de.clientWidth, on:'document'};})()`);
  t('无横向溢出', !!overflow && overflow.sw <= overflow.cw + 1, JSON.stringify(overflow));

  if (process.env.SHOT) {
    const shot = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
    require('fs').writeFileSync(process.env.SHOT, Buffer.from(shot.result.data, 'base64'));
    console.log('截图已存 ' + process.env.SHOT);
  }
  console.log(`\n===== ${ok.length}/${ok.length + bad.length} 通过` +
    (skip.length ? `（${skip.length} 条不适用）` : '') + ` =====`);
  if (bad.length) { bad.forEach(b => console.log('  - ' + b)); }
  proc.kill();
  process.exit(bad.length ? 1 : 0);
})();
