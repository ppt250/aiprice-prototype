// v2.13 弹层可见性实测：在真实浏览器里量 getComputedStyle(#rp-layer).display。
// 静态测试只能证明「CSS 规则写对了」，只有浏览器能证明「规则真的生效」。
// v2.12 正是栽在这一步：规则写对了、特异性不对，静态断言全绿、线上不可用。
const { spawn } = require('child_process');
const http = require('http');
const os = require('os');
const path = require('path');

const BROWSER = process.env.CHROME_PATH || 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const TARGET = process.env.TARGET_URL || 'http://127.0.0.1:8812/';
const PORT = 9444;

function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }
function api(method, p) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port: PORT, path: p, method }, res => {
      let d = ''; res.on('data', c => d += c); res.on('end', () => resolve(d));
    });
    req.on('error', reject); req.end();
  });
}

const PASS = [], FAIL = [];
function t(name, cond, extra = '') {
  (cond ? PASS : FAIL).push(name);
  console.log((cond ? 'PASS ' : 'FAIL ') + name + (cond || !extra ? '' : ' | ' + extra));
}

(async () => {
  const prof = path.join(os.tmpdir(), 'cdp-vis-' + Date.now());
  const proc = spawn(BROWSER, [
    '--headless=new', '--disable-gpu', '--no-proxy-server', '--no-sandbox',
    '--remote-debugging-port=' + PORT, '--user-data-dir=' + prof, 'about:blank'
  ], { stdio: 'ignore' });

  let ready = false;
  for (let i = 0; i < 80; i++) {
    try { await api('GET', '/json/version'); ready = true; break; } catch (e) { await sleep(250); }
  }
  if (!ready) { console.log('RESULT: 浏览器调试端口未就绪'); proc.kill(); process.exit(1); }

  const page = JSON.parse(await api('PUT', '/json/new?' + encodeURIComponent(TARGET)));
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });

  let id = 0;
  const pending = new Map();
  const jsErrors = [];
  ws.onmessage = ev => {
    const m = JSON.parse(ev.data);
    if (m.method === 'Runtime.exceptionThrown') {
      const d = m.params && m.params.exceptionDetails;
      jsErrors.push((d && (d.text || (d.exception && d.exception.description))) || 'unknown');
    }
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
  };
  function send(method, params) {
    const mid = ++id;
    return new Promise(res => { pending.set(mid, res); ws.send(JSON.stringify({ id: mid, method, params })); });
  }
  async function evaluate(expr) {
    const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true });
    if (r.result && r.result.exceptionDetails) throw new Error('JS 异常: ' + JSON.stringify(r.result.exceptionDetails));
    return r.result && r.result.result ? r.result.result.value : undefined;
  }

  await send('Page.enable');
  await send('Runtime.enable');
  // 等交互就绪哨兵：不能用 readyState —— CDN 的 <script src> 曾阻塞解析，
  // readyState 停在 loading 而 DOM 已经渲染，误判成「页面好了」。
  let rpReady = false;
  for (let i = 0; i < 60; i++) {
    rpReady = (await evaluate('window.__rpReady === 1')) === true;
    if (rpReady) break;
    await sleep(200);
  }
  t('交互脚本已执行（window.__rpReady === 1）', rpReady);
  await sleep(300);

  const disp = () => evaluate("getComputedStyle(document.getElementById('rp-layer')).display");

  // ---------- 状态①：初始必须隐藏 ----------
  const d0 = await disp();
  t('状态① 初始 display === none（弹层不遮挡首页）', d0 === 'none', '实际 ' + d0);
  const visibleText = await evaluate("(document.getElementById('rp-layer').offsetParent !== null) || getComputedStyle(document.getElementById('rp-layer')).display !== 'none'");
  t('状态① 弹层未被渲染为可见（offsetParent/display 双查）', visibleText === false, '实际 ' + visibleText);
  t('状态① 首页表格仍可见（没有被遮住）',
    (await evaluate("document.querySelectorAll('tr').length")) >= 8);

  // ---------- 状态②：点「价格不对？」必须显示 ----------
  const opened = await evaluate(`(() => {
    const a = document.querySelector('a.rp-open');
    if (!a) return 'no-button';
    a.click();
    return getComputedStyle(document.getElementById('rp-layer')).display;
  })()`);
  t('状态② 点「价格不对？」后 display === flex', opened === 'flex', '实际 ' + opened);
  const ctxText = await evaluate("document.getElementById('rp-ctx').textContent || ''");
  t('状态② 弹层带上了产品上下文', ctxText.length > 0, '实际 "' + ctxText + '"');

  // ---------- 状态③：点「取消」必须关闭 ----------
  const closed = await evaluate(`(() => {
    document.getElementById('rp-cancel').click();
    return getComputedStyle(document.getElementById('rp-layer')).display;
  })()`);
  t('状态③ 点「取消」后 display === none（这就是用户报的问题）', closed === 'none', '实际 ' + closed);

  // ---------- 状态④：点遮罩必须关闭 ----------
  const maskClosed = await evaluate(`(() => {
    document.querySelector('a.rp-open').click();
    const l = document.getElementById('rp-layer');
    l.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    return getComputedStyle(l).display;
  })()`);
  t('状态④ 点遮罩后 display === none', maskClosed === 'none', '实际 ' + maskClosed);

  // ---------- 状态⑤：反复开关不错乱 ----------
  const flapped = await evaluate(`(() => {
    const l = document.getElementById('rp-layer');
    const btn = document.querySelector('a.rp-open');
    const seq = [];
    for (let i = 0; i < 3; i++) {
      btn.click(); seq.push(getComputedStyle(l).display);
      document.getElementById('rp-cancel').click(); seq.push(getComputedStyle(l).display);
    }
    return seq.join(',');
  })()`);
  t('状态⑤ 连续 3 轮开关状态不错乱', flapped === 'flex,none,flex,none,flex,none', '实际 ' + flapped);

  // ---------- 状态⑥：确认没有未捕获 JS 异常 ----------
  t('页面无未捕获 JS 异常', jsErrors.length === 0, JSON.stringify(jsErrors).slice(0, 200));

  console.log(`\n== ${PASS.length}/${PASS.length + FAIL.length} 通过 ==`);
  ws.close(); proc.kill();
  process.exit(FAIL.length ? 1 : 0);
})().catch(e => { console.log('RESULT: 脚本异常 ' + e.message); process.exit(1); });
