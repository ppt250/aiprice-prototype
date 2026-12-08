// v2.14 鲁棒性实测：所有外部域名不可达时，页面是否仍然完整可用。
//
// 背景演进：
//   v2.12 把 <script src="cdn.jsdelivr.net/..."> 放在 inline 脚本之前且无 async，
//         浏览器阻塞解析等它下载；国内访问不稳时点击监听器都没注册（「点了没反应」）。
//   v2.13 改成 async + 后置，缓解了阻塞，但外部依赖还在。
//   v2.14 把提交改走本站 /api/report，彻底删掉 CDN 依赖。
//
// 本脚本用 CDP 把外部域名全部拉黑，验证最坏网络下：
//   1. 交互脚本照样立刻执行（不依赖任何外部资源）；
//   2. 弹层开关正常；
//   3. 页面没有发起任何外部资源请求；
//   4. 提交只打同源 /api/report。
const { spawn } = require('child_process');
const http = require('http');
const os = require('os');
const path = require('path');

const BROWSER = process.env.CHROME_PATH || 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const TARGET = process.env.TARGET_URL || 'http://127.0.0.1:8812/';
const PORT = 9466;

const sleep = ms => new Promise(r => setTimeout(r, ms));
function api(method, p) {
  return new Promise((res, rej) => {
    const req = http.request({ host: '127.0.0.1', port: PORT, path: p, method }, r => {
      let d = ''; r.on('data', c => d += c); r.on('end', () => res(d));
    });
    req.on('error', rej); req.end();
  });
}

const PASS = [], FAIL = [];
function t(name, cond, extra = '') {
  (cond ? PASS : FAIL).push(name);
  console.log((cond ? 'PASS ' : 'FAIL ') + name + (cond || !extra ? '' : ' | ' + extra));
}

(async () => {
  const proc = spawn(BROWSER, ['--headless=new', '--disable-gpu', '--no-proxy-server', '--no-sandbox',
    '--remote-debugging-port=' + PORT, '--user-data-dir=' + path.join(os.tmpdir(), 'extblk-' + Date.now()), 'about:blank'],
    { stdio: 'ignore' });

  for (let i = 0; i < 80; i++) { try { await api('GET', '/json/version'); break; } catch (e) { await sleep(250); } }

  const page = JSON.parse(await api('PUT', '/json/new?' + encodeURIComponent('about:blank')));
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });

  let id = 0; const pend = new Map();
  const reqs = [];
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.method === 'Network.requestWillBeSent') reqs.push(m.params.request.url);
    if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); }
  };
  const send = (method, params) => { const mid = ++id; return new Promise(r => { pend.set(mid, r); ws.send(JSON.stringify({ id: mid, method, params })); }); };
  const evaluate = async x => {
    const r = await send('Runtime.evaluate', { expression: x, awaitPromise: true, returnByValue: true });
    if (r.result && r.result.exceptionDetails) return 'EXC';
    return r.result && r.result.result ? r.result.result.value : undefined;
  };

  const origin = new URL(TARGET).origin;
  await send('Network.enable');
  await send('Network.setBlockedURLs', { urls: ['*jsdelivr*', '*cdn*', '*unpkg*', '*googleapis*', '*gstatic*'] });
  await send('Page.enable');
  await send('Runtime.enable');

  const t0 = Date.now();
  await send('Page.navigate', { url: TARGET });

  let rpReady = false;
  for (let i = 0; i < 60; i++) {
    rpReady = (await evaluate('window.__rpReady === 1')) === true;
    if (rpReady) break;
    await sleep(100);
  }
  const elapsed = Date.now() - t0;
  t('外部域名全不可达时交互仍就绪（__rpReady === 1）', rpReady);
  t('交互就绪在 3 秒内（无外部依赖拖累）', rpReady && elapsed < 3000, `实际 ${elapsed}ms`);

  t('静态内容照常渲染（≥8 行）', (await evaluate("document.querySelectorAll('tr').length")) >= 8);
  t('弹层初始仍隐藏',
    (await evaluate("getComputedStyle(document.getElementById('rp-layer')).display")) === 'none');

  const external = await evaluate(`(() => {
    return performance.getEntriesByType('resource')
      .map(e => e.name)
      .filter(u => { try { return new URL(u).origin !== location.origin; } catch (e) { return false; } });
  })()`);
  t('页面没有发起任何外部资源请求（零 CDN 依赖）',
    Array.isArray(external) && external.length === 0, JSON.stringify(external).slice(0, 200));

  const opened = await evaluate(`(()=>{const a=document.querySelector('a.rp-open'); if(!a) return 'no-btn';
     a.click(); return getComputedStyle(document.getElementById('rp-layer')).display;})()`);
  t('仍能打开弹层', opened === 'flex', '实际 ' + opened);
  const closed = await evaluate(`(()=>{document.getElementById('rp-cancel').click();
     return getComputedStyle(document.getElementById('rp-layer')).display;})()`);
  t('「取消」仍能关闭', closed === 'none', '实际 ' + closed);

  reqs.length = 0;
  const submitted = await evaluate(`(async ()=>{
     document.querySelector('a.rp-open').click();
     document.getElementById('rp-actual').value = '46.5';
     document.getElementById('rp-submit').click();
     await new Promise(r=>setTimeout(r,1500));
     return JSON.stringify({
       msg: document.getElementById('rp-msg').textContent,
       disabled: document.getElementById('rp-submit').disabled
     });
   })()`);
  const st = JSON.parse(submitted);
  const reportReqs = reqs.filter(u => u.includes('/api/report'));
  t('提交打到了同源 /api/report', reportReqs.length === 1, JSON.stringify(reqs).slice(0, 240));
  t('提交没有任何跨域请求',
    reqs.every(u => { try { return new URL(u).origin === origin; } catch (e) { return true; } }),
    JSON.stringify(reqs).slice(0, 240));
  t('提交有明确结果提示（不静默失败）', !!st.msg, JSON.stringify(st));
  t('提交按钮已复位', st.disabled === false, JSON.stringify(st));

  console.log(`\n== ${PASS.length}/${PASS.length + FAIL.length} 通过 ==`);
  ws.close(); proc.kill();
  process.exit(FAIL.length ? 1 : 0);
})().catch(e => { console.log('RESULT: 脚本异常 ' + e.message); process.exit(1); });
