#!/usr/bin/env python3
"""
比价站前台 v2（三方讨论共识修订，2026-11-20）—— 服务端直出 HTML：
- 首页：正式最低价只认 high 置信（已归类+交付已知+标准品），medium 单列「待复核参考价」，
  两档分开 = 风险调整价格的雏形（ChatGPT 建议）
- 单品页：按置信度三段展示——已核实 / 待复核 / 已排除（含排除原因计数），
  每条带周期标签和商家信誉（销量/入驻/保证金/认证，T6）
- 页脚：数据源健康（T7）——每平台最近成功时间与成败计数，过期明确标示，不装新鲜
- 三个路由：/ 首页、/market/category/<slug> 单品、/market/shop/<id> 店铺页

用法：python3 server.py [端口，默认 8080]
"""
from __future__ import annotations
import html, json, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs, quote
sys.path.insert(0, __file__.rsplit("/", 1)[0])

# v2.10（部署）：包内默认库就是 data/real.db，未显式设 PRICE_DB 时自动指向它，
# 避免部署后服务读到不存在的 data/prices.db 而整站空数据。必须在 import storage 前生效
# （storage 在模块导入时就把 PRICE_DB 读进 DB_PATH）。
if not os.environ.get("PRICE_DB"):
    _real_db = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "real.db")
    if os.path.exists(_real_db):
        os.environ["PRICE_DB"] = _real_db

import theme
from storage import connect, lowest_prices, safe_url

CSS = theme.build()

# ============ v2.12：云服务接入（Database 模块）============
# 用途：访客发现「页面展示价」与「商家实际价」不符时上报，落云数据库 price_reports。
# 四条边界，越界会出真事故：
# 1) 只写不读——前端只有 INSERT 权限，SELECT 令牌根本没发；读取走管理侧 SQL（绕过 RLS）。
# 2) 纯前端增强——不改任何服务端数据与统计，publish.py --check 的逐格核对不受影响
#    （_VisibleLines / _RowCells / _RenderedHTML 三个解析器都显式跳过 script）。
# 3) 弹层 DOM 不用 tr/td——check 用 re.findall("<tr>") 抓行，多一个带 td 的 tr 会被
#    判成「页面多出未知产品行」。
# 4) endpoint 必须等于线上发布域名（服务端做 Origin 精确匹配），所以本机 127.0.0.1
#    打开页面时前端调用不可用，云链路只能在线上验证——这是设计如此，不是 bug。
CLOUD_CFG = {
    "endpoint": os.environ.get("WB_CLOUD_ENDPOINT", "https://example-aiprice.app.example.com"),
    "publishableKey": os.environ.get("WB_PUBLISHABLE_KEY", ""),
}

CLOUD_JS = """<div id="rp-layer" class="rp-hide" role="dialog" aria-modal="true">
<div id="rp-card">
<div class="rp-h">价格纠错</div>
<div id="rp-ctx" class="rp-ctx"></div>
<label class="rp-f">你看到的实际价格（元）
<input id="rp-actual" type="number" step="0.01" min="0" inputmode="decimal" placeholder="例如 58"></label>
<label class="rp-f">补充说明（可选）
<textarea id="rp-note" rows="2" maxlength="200" placeholder="例如：该商品需另付 10 元手续费"></textarea></label>
<div class="rp-btns"><button id="rp-cancel" type="button">取消</button><button id="rp-submit" type="button">提交</button></div>
<p id="rp-msg" class="rp-msg"></p>
</div>
</div>
<script>
(function(){
  "use strict";
  var ctx = {};
  function q(id){ return document.getElementById(id); }
  function msg(text, kind){
    var el = q("rp-msg");
    if (!el) return;
    el.textContent = text || "";
    el.className = "rp-msg" + (kind ? " " + kind : "");
  }
  function open(btn){
    ctx = {
      product: btn.getAttribute("data-p") || "",
      slug: btn.getAttribute("data-s") || "",
      shop: btn.getAttribute("data-shop") || "",
      listed: btn.getAttribute("data-price") || ""
    };
    var bits = [ctx.product];
    if (ctx.shop) bits.push(ctx.shop);
    if (ctx.listed) bits.push("页面展示 \u00a5" + ctx.listed);
    q("rp-ctx").textContent = bits.join(" \u00b7 ");
    q("rp-actual").value = "";
    q("rp-note").value = "";
    msg("", "");
    q("rp-layer").className = "";
    try { q("rp-actual").focus(); } catch (e) {}
  }
  function close(){
    var l = q("rp-layer");
    if (l) l.className = "rp-hide";
  }
  function submit(){
    var actual = q("rp-actual").value.trim();
    if (!actual || isNaN(parseFloat(actual)) || parseFloat(actual) < 0) {
      msg("请填写你看到的实际价格", "bad"); return;
    }
    var btn = q("rp-submit");
    btn.disabled = true;
    msg("提交中\u2026", "");
    var done = function(){ btn.disabled = false; };
    // v2.14：提交到本站 /api/report，由服务端限流后转发云库。
    // 不再从浏览器直连云库，也不再加载 CDN 上的 SDK——key 在前端可被无限刷。
    fetch("/api/report", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        product_slug: ctx.slug,
        product_name: ctx.product,
        shop_name: ctx.shop || "",
        listed_price: ctx.listed || "",
        actual_price: actual,
        note: q("rp-note").value.trim(),
        page_url: location.pathname
      })
    }).then(function(r){
      return r.json().then(function(j){ return { status: r.status, body: j || {} }; },
                          function(){ return { status: r.status, body: {} }; });
    }).then(function(res){
      done();
      if (res.status === 200 && res.body.ok) {
        msg("已收到，感谢纠错。", "ok");
        setTimeout(close, 1200);
      } else if (res.status === 429) {
        msg("提交有点频繁，请稍后再试。", "bad");
      } else {
        msg("提交失败，请稍后重试。", "bad");
      }
    }).catch(function(){
      done();
      msg((navigator && navigator.onLine === false)
            ? "网络已断开，请联网后重试" : "网络异常，请稍后重试", "bad");
    });
  }
  document.addEventListener("click", function(ev){
    var t = ev.target;
    if (t && t.classList && t.classList.contains("rp-open")) {
      ev.preventDefault();
      open(t);
    }
  });
  var sb = q("rp-submit"), cb = q("rp-cancel"), l = q("rp-layer");
  if (sb) sb.addEventListener("click", submit);
  if (cb) cb.addEventListener("click", close);
  if (l) l.addEventListener("click", function(ev){ if (ev.target === l) close(); });
  window.__rpReady = 1;  // 交互已就绪（供自动化断言用）
})();
</script>"""

def _report_link(product, slug, price=None, shop=None):
    """价格纠错入口（v2.12）。放操作列（check 不核对第 7 列）与单品页表格，
    用 data-* 携带上下文供前端上报；纯渲染层，不参与任何价格计算。"""
    p = f"{price:.2f}" if isinstance(price, (int, float)) else ""
    return (f" <a href='#' class='rp-open' data-p='{html.escape(product or '')}'"
            f" data-s='{html.escape(slug or '')}' data-price='{p}'"
            f" data-shop='{html.escape(shop or '')}'>价格不对？</a>")

def _fmt_ts(ts):
    return time.strftime("%m-%d %H:%M", time.localtime(ts)) if ts else "—"

def _ago(ts):
    """v2.16：把时间戳说成人话（访客不需要知道 epoch，也不想换算「11-21 15:40」是多久前）。
    新鲜度是比价站的核心信任项，用相对时间才看得出来。"""
    if not ts:
        return "时间未知"
    d = max(0, int(time.time() - ts))
    if d < 60:
        return "刚刚"
    if d < 3600:
        return f"{d // 60} 分钟前"
    if d < 86400:
        return f"{d // 3600} 小时前"
    return f"{d // 86400} 天前（{_fmt_ts(ts)}）"

def _buy_link(url):
    """v2.10（部署验收第 2 条）：首页每个产品最低价同行给「去商家购买」直达商家商品页。
    只消费已生成的 verified_url，且仍过 safe_url 校验（伪协议/非法链接不渲染），
    不绕过 v2.9 的链接安全；纯渲染层，不参与任何价格口径计算。"""
    u = safe_url(url or "")
    if not u:
        return ""
    return (f" <a class='buy' href='{html.escape(u)}' target='_blank' "
            f"rel='nofollow noopener noreferrer'>去商家购买</a>")

def _rep_short(sales_text, joined):
    """列表行用的短信誉：只留「卖了多少、开店多久」。
    保证金与认证类型是店铺级事实，放店铺页说一次就够——每行重复四段等于没重点。"""
    parts = []
    if sales_text:
        parts.append(f"销量 {sales_text}")
    if joined is not None:
        parts.append(f"入驻 {joined} 个月")
    return " · ".join(parts) if parts else "信誉未采集"

def _rep_text(sales_text, joined, deposit, auth):
    parts = []
    if sales_text: parts.append(f"销量 {sales_text}")
    if joined is not None: parts.append(f"入驻 {joined} 个月")
    if deposit is not None:
        try:
            parts.append(f"保证金 ¥{float(deposit):g}")
        except (TypeError, ValueError):
            parts.append(f"保证金 {deposit}")
    if auth is not None: parts.append(f"认证类型 {auth}")
    return " · ".join(parts) if parts else "信誉未采集"

# v2.2：未打通平台写死在代码里（与 crawler.ADAPTERS 的实际能力一致），
# 不再以 source_status 有没有记录为准——v2.1 的写法下，一次失败尝试留下记录
# 就会让「未打通」声明消失（复审 P2）。真打通时改这里与 ADAPTERS 两处。
NOT_CONNECTED = (("ldxp", "链动小铺"), ("shopapi_catfk", "云猫寄售"))

# v2.17：导航只剩两项。「比价」这一项（指向 /）删掉——品牌名本身就是首页链接，
# 同一页面上有两个去首页的入口，第二个就是噪音。`_header` 的 has_nav 契约
# （每页都有 href='/' ）由 brand 承担，test_v216 的断言照旧成立。
NAV = (("market", "/market", "全部报价"), ("about", "/about", "数据口径"))

def _on(flag: bool) -> str:
    """选中态 class。必须在 f-string 外面拼——Python 3.12 之前，
    f-string 的表达式部分不允许出现反斜杠，写 {' class=\\"on\\"' ...} 会在
    沙箱（3.11）上直接 SyntaxError，而本地 3.13 照跑不误，属于只在线上炸的坑。"""
    return " class='on'" if flag else ""

def _header(keyword: str = "", active: str = "") -> str:
    """页头：品牌（首页入口）+ 两项导航 + 搜索。品牌下的副标题在 v2.17 删掉——
    它与首页 H1 说的是同一件事，占一行高度只为了重复自己。"""
    links = "".join(
        f"<a href='{href}'{_on(key == active)}>{label}</a>" for key, href, label in NAV)
    return (f"<header class='top'><div class='wrap'>"
            f"<a class='brand' href='/'>AI价网</a>"
            f"<nav class='g'>{links}</nav>"
            f"<form class='s' action='/market' method='get'>"
            f"<input type='search' name='q' value='{html.escape(keyword)}' "
            f"placeholder='搜索商品或店铺' aria-label='搜索商品或店铺'>"
            f"<button type='submit'>搜索</button></form></div></header>")

def page(title: str, body: str, active: str = "", keyword: str = "") -> bytes:
    """页面外壳：页头 / 正文 / 页脚，三段一层，没有别的容器。

    v2.16 已经把内部指标搬去 /about；v2.17 再砍掉页脚的第二句（「报价由采集程序
    定时同步」）与品牌副标题，并把正文收进 <main class='wrap'>——单列、960px、
    居中，所有页面同一套栅格。卡片、阴影、药丸标签全部不用。
    """
    doc = f"""<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light">
<title>{html.escape(title)}</title>{CSS}</head><body>
{_header(keyword, active)}
<main class="wrap">{body}</main>
<footer class="ft"><div class="wrap">
<span>只做价格比较，不销售商品、不参与交易、不接商家付费推广。价格以商家页面为准。</span>
<a href="/about">数据口径</a></div></footer>
{CLOUD_JS}</body></html>"""
    return doc.encode("utf-8")

def _load_publish_stats():
    """v2.1：首页消费 publish.py 生成的统一统计（publish_data.json），不再各算各的；
    文件不存在时回退实时查库。返回 (stats_dict 或 None)。

    v2.17：路径可由 `PUBLISH_STATS` 覆盖。测试要的是「库副本 + 由它生成的快照」这一对，
    否则仓库里的快照会随采集器更新库而变旧，测试随机变红（本版实踩：一次跑绿、十分钟
    后 6 项红，差的只是采集器刚写进库的 3 家店）。
    """
    import json
    import os
    from pathlib import Path
    p = Path(os.environ.get("PUBLISH_STATS") or (Path(__file__).parent / "publish_data.json"))
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None

def home(query: dict) -> bytes:
    # v2.3：整页查库异常兜底（v2.2 复审 P2：此前只有 page() 外壳能示警，
    # home/category 自己查库抛错会直接 500）——异常时明确示警，不装正常。
    try:
        return _home_inner(query)
    except Exception:
        return page("数据暂不可用",
                    "<p class='muted'>数据库读取失败，数据暂不可用，请稍后重试。</p>")

def _home_inner(query: dict) -> bytes:
    stats = _load_publish_stats()
    conn = connect()
    if stats:
        rows = stats["products"]
    else:
        rows = [{"product": r["product_name"], "category": r["category"], "slug": r["product_slug"],
                 "verified_lowest": r["lowest"], "review_lowest": r["lowest_ref"],
                 "verified_url": r.get("lowest_url"), "review_url": r.get("lowest_ref_url"),
                 "lowest_spec": r.get("lowest_spec", ""), "lowest_ref_spec": r.get("lowest_ref_spec", ""),
                 "channels": r["channels"], "verified_offers": r["offers"],
                 "review_offers": r["offers_ref"],
                 "spec_groups": r.get("spec_groups", [])} for r in lowest_prices(conn)]
    snap_counts = dict(conn.execute(
        "SELECT product_slug, COUNT(*) FROM offer_snapshots GROUP BY product_slug").fetchall())
    # v2.17：数量与产品表必须同源。产品表来自发布快照，数量若读实时库，采集器一跑
    # 就会出现「表是 10 点时算的、数是 11 点时数的」——访客看不出来，测试却会随机变红
    # （本版实踩：同一套断言跑绿十分钟后 6 项红，差的只是采集器刚写进库的 3 家店）。
    tot = (stats or {}).get("totals") or {}
    shops_n = tot.get("shops")
    offers_n = tot.get("offers")
    if shops_n is None or offers_n is None:      # 没有快照才退回实时查库
        shops_n = conn.execute("SELECT COUNT(*) FROM shops").fetchone()[0]
        offers_n = conn.execute("SELECT COUNT(*) FROM offers").fetchone()[0]
    last_ts = conn.execute("SELECT MAX(updated_at) FROM offers").fetchone()[0]
    conn.close()
    # v2.17：首页第一屏只有四样东西——H1、一行数量、品类型页签、产品表。
    # 原先 H1 下面那两段（这个站是干什么的 / 最低价怎么算）整体删除：口径在 /about
    # 有完整一页，摆在首页只会让人先读 120 字才看到价格。
    meta = (f"<p class='meta'>{shops_n} 家店铺 · {offers_n} 条报价 · "
            f"最近更新 {_ago(last_ts)}</p>")
    g = (query.get("g") or [""])[0].lower()
    cats = sorted({r["category"] for r in rows})
    tabs = "".join(
        [f"<a href='/'{_on(not g)}>全部</a>"]
        + [f"<a href='/?g={html.escape(c.lower())}'{_on(g == c.lower())}>{html.escape(c)}</a>"
           for c in cats])
    if g:
        rows = [r for r in rows if r["category"].lower() == g]

    def money(v):
        return f"¥{v:.2f}" if v is not None else "—"

    def spec_line(spec):
        """规格紧跟在价格后面（只隔一个 <br>）。publish.check 的 expect_price 会
        把「价格之后的剩余文本」跟 lowest_spec 全等比对，中间插任何字符都会判不一致。"""
        return f"<br><span class='sp'>{html.escape(spec)}</span>" if spec else ""

    trs = "".join(
        f"<tr>"
        # 产品名即入口：原来另有「查看」链接，同一行两个去同一页的入口是噪音
        f"<td><a href='/market/category/{r['slug']}'>{html.escape(r['product'])}</a></td>"
        f"<td class='r'><span class='p'>{money(r['verified_lowest'])}</span>"
        f"{spec_line(r.get('lowest_spec', ''))}</td>"
        f"<td class='r'><span class='p ref'>{money(r['review_lowest'])}</span>"
        f"{spec_line(r.get('lowest_ref_spec', ''))}</td>"
        # 计数单元格的数字与单位分开写，只为排版；文本仍是「381家店铺」，
        # check 的 expect_count 用 (\d+)\s*家店铺 全等匹配，照样过。
        f"<td class='r'>{r['channels']}<span class='u'>家店铺</span></td>"
        f"<td class='r'>{r['verified_offers']}<span class='u'>条</span></td>"
        f"<td class='r dim'>{r.get('snapshots', snap_counts.get(r['slug'], 0))}"
        f"<span class='u'>条</span></td>"
        f"<td class='act'>{_buy_link(r.get('verified_url'))}"
        f"{_report_link(r['product'], r['slug'], r['verified_lowest'])}</td></tr>"
        for r in rows)

    # v2.2 同规格比价：产品级最低价是跨规格总览，下面按（交付×周期）分组给同规格最低价。
    # 文本格式与 publish.check 的核对口径绑死（整行全等），所以 span 之间不能有空白符。
    def _group_li(pname, grp, first):
        u = safe_url(grp.get("url") or "")
        price = f"<b>¥{grp['lowest']:.2f}</b>"
        if u:
            price = (f"<a href='{html.escape(u)}' target='_blank' "
                     f"rel='nofollow noopener noreferrer'>{price}</a>")
        # 产品名在每一行都必须出现（check 按整行全等核对），但只有同产品的第一行
        # 加重——后几行是同一产品的其他规格，视觉上应该是续行而不是新条目。
        # 三段各自是网格项：左段是「产品｜规格：最低」，价格单独一列右对齐，
        # 这样 19 行的价格能对齐成一条竖线（价格是这个区块唯一要对齐的东西），
        # 而文字拼接起来仍然是一个完整句子（check 按整行全等核对）。
        kcls = "k first" if first else "k"
        return (f"<li><span class='t'><span class='{kcls}'>{html.escape(pname)}</span>"
                f"<span class='q'>｜{html.escape(grp['spec'])}：最低 </span></span>"
                f"<span class='pr'>{price}</span>"
                f"<span class='c'>（{grp['offers']} 条报价 / {grp['channels']} 家店）</span></li>")

    lis = "".join(_group_li(r["product"], grp, i == 0)
                  for r in rows for i, grp in enumerate(r.get("spec_groups", [])))
    groups_html = f"<h3>同规格最低价</h3><ul class='specs'>{lis}</ul>" if lis else ""
    return page("AI 订阅比价 · ChatGPT / Claude / Gemini / Grok / Cursor 最低价",
                f"<h1>AI 订阅比价</h1>{meta}"
                f"<div class='tabs'>{tabs}</div>"
                f"<div class='tbl'><table class='home'><thead><tr>"
                f"<th>产品</th><th class='r'>已核实最低价</th><th class='r'>待复核参考价</th>"
                f"<th class='r'>渠道</th><th class='r'>已核实</th><th class='r'>快照</th><th></th>"
                f"</tr></thead><tbody>{trs}</tbody></table></div>"
                f"{groups_html}", active="home")

def about() -> bytes:
    """v2.16：数据口径与收录说明页。

    这里承接原先摆在首页中部的两组内部指标（总量与置信度分布）、数据源健康与
    未打通声明——它们对访客是噪音，对「这个站到底可不可信」却是必须公开的事实，
    所以搬到独立页而不是删掉。publish.py 的核对现在也指向本页，比对规则不变。
    """
    try:
        stats = _load_publish_stats()
        conn = connect()
        # 同 home：口径页的数字与首页的表必须来自同一份快照，否则两页互相打脸
        tot = (stats or {}).get("totals") or {}
        shops_n = tot.get("shops")
        offers_n = tot.get("offers")
        snap_n = tot.get("snapshots")
        if None in (shops_n, offers_n, snap_n):
            shops_n = conn.execute("SELECT COUNT(*) FROM shops").fetchone()[0]
            offers_n = conn.execute("SELECT COUNT(*) FROM offers").fetchone()[0]
            snap_n = conn.execute("SELECT COUNT(*) FROM offer_snapshots").fetchone()[0]
        src = conn.execute("SELECT platform,last_ok,ok_count,fail_count FROM source_status").fetchall()
        conn.close()
    except Exception:
        return page("数据暂不可用",
                    "<p class='muted'>数据库读取失败，暂时无法展示数据口径，请稍后重试。</p>",
                    active="about")
    if stats:
        conf = stats["confidence"]
        conf_line = (f"<p class='meta'>已核实 {conf['high']} · 待复核 {conf['medium']} · "
                     f"已排除 {conf['low']}｜商家信誉已填充 {stats['rep_filled_shops']} 家｜"
                     f"种子店铺 {stats['totals']['seed_shops']} 家｜统计时点 {stats['generated_at']}</p>")
    else:
        conf = dict(_query_conf())
        conf_line = (f"<p class='meta'>已核实 {conf.get('high', 0)} · "
                     f"待复核 {conf.get('medium', 0)} · 已排除 {conf.get('low', 0)}</p>")
    totals_line = f"<p class='meta'>{shops_n} 家店铺 · {offers_n} 条报价 · 历史快照 {snap_n} 条</p>"
    now = int(time.time())
    nc = {p for p, _ in NOT_CONNECTED}
    health = []
    for plat, last_ok, okc, failc in src:
        if plat in nc:
            continue
        stale = "（数据可能过期）" if last_ok and now - last_ok > 2 * 3600 else ""
        health.append(f"{html.escape(plat)}：最近成功 {_fmt_ts(last_ok)}，成功 {okc} / 失败 {failc}{stale}")
    body = (
        f"<h1>数据口径</h1>{totals_line}{conf_line}"
        f"<h3>报价从哪来</h3>"
        f"<p class='prose'>来自第三方卡网店铺的公开商品页，定时抓取商品名、价格、库存与链接。抓不到库存记为未知，"
        f"不按有货算。价格、库存与发货以商家页面为准，本站不做担保、不参与交易。</p>"
        f"<h3>什么算已核实</h3>"
        f"<p class='prose'>三条同时满足：归到标准商品（能对上具体档位）、交付方式明确（代充/成品号/卡密/车位之一）、"
        f"是标准品（非日抛、非教程、非接码、非引流的拼车或短质保）。只满足一部分进「待复核」，"
        f"只在分类页出现、不进任何最低价；接码、教程、激活链接直接排除。</p>"
        f"<h3>最低价怎么算</h3>"
        f"<p class='prose'>只在已核实报价里取最低价，并按 交付 × 周期 分组给同规格最低价。不同交付形态之间不做单一排名"
        f"（成品号与代充不是一个东西）。缺货报价计入条数，不算最低价。</p>"
        f"<h3>数据源</h3>"
        + ("<p class='prose'>数据源健康：" + "；".join(health) + "</p>" if health else "")
        + "<p class='prose'>" + "；".join(
            f"{label} {plat}：已接入 0 家 · 已抓报价 0 条 · 未打通" for plat, label in NOT_CONNECTED)
        + "</p>"
        f"<h3>本站不做什么</h3>"
        f"<p class='prose'>不销售商品、不参与交易、不接商家付费推广位，排序不受任何商家影响；不收集账号、不代下单。"
        f"发现页面价格与商家实际价格不符，可在报价行点「价格不对」提交，我们会复核。</p>"
    )
    return page("数据口径", body, active="about")

def _query_conf():
    conn = connect()
    try:
        return conn.execute(
            "SELECT confidence, COUNT(*) FROM offers GROUP BY confidence").fetchall()
    finally:
        conn.close()

# ============ v2.16：全部报价页（搜索 / 筛选 / 排序 / 分页）============
# 为什么加：原先只有「首页十个产品 → 分类页 → 店铺页」一条路，4.9 万条报价既搜不了、
# 也翻不完。参考站的核心入口就是一个可搜索可筛选的全量列表，这里补上。
MARKET_PAGE = 50          # 一页条数（tests_v216 以此为契约）
# 默认「推荐」= 有货优先再按价：纯按价排会把缺货报价顶到第一屏，
# 买家看到的最低价点进去买不到，等于白看。
MARKET_SORTS = {"smart": "(o.stock > 0) DESC, o.price ASC, o.id ASC",
                "price": "o.price ASC, o.id ASC", "updated": "o.updated_at DESC, o.id DESC"}
# v2.17：排序标签缩短，它们现在活在下拉里，不需要一句解释性长句。
SORT_LABEL = {"smart": "推荐（有货优先）", "price": "价格从低到高", "updated": "最近更新"}
# v2.16：默认只给「已核实」。实测把 high+medium 一起按价格升序排，头屏全是
# ¥0.01 的「各类业务咨询」「死号 … 无售后」——中置信里混着广告与残次品，
# 放在比价页第一屏等于自砸招牌。要看全量得自己点开。
CONF_MAP = {"": "o.confidence='high'", "mid": "o.confidence IN ('high','medium')",
            "all": "1=1"}

def _q1(query, key, default=""):
    v = query.get(key)
    if isinstance(v, (list, tuple)):
        return (v[0] if v else default) or default
    return (v or default) if isinstance(v, str) else default

def _like(term):
    """搜索词进 LIKE 前把 % _ \\ 转义掉：否则访客输入一个 % 就等于把全库拉出来
    （既是性能坑，也会让「搜索结果 48985 条」变成假命中）。"""
    return "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"

def _platform_slugs(platform):
    """平台筛选（GPT/Claude/Gemini…）落到 product_slug 集合，映射来自发布统计，
    避免在 SQL 里猜前缀——分类是分类器给的，不是猜的。"""
    stats = _load_publish_stats()
    if not stats:
        return None
    slugs = [p["slug"] for p in stats["products"]
             if (p.get("category") or "").lower() == platform.lower()]
    return slugs

def market(query: dict) -> bytes:
    try:
        return _market_inner(query)
    except Exception:
        return page("数据暂不可用",
                    "<p class='muted'>数据库读取失败，暂时无法检索报价，请稍后重试。</p>", active="market")

def _market_inner(query: dict) -> bytes:
    # 多值 q（?q=a&q=b）拼成一句再按空格切，行为和搜索框提交一次完全一致
    kw = " ".join(x for x in (query.get("q") or []) if isinstance(x, str)).strip()[:80]
    platform = _q1(query, "platform").strip()[:20]
    conf = _q1(query, "conf", "")
    conf = conf if conf in CONF_MAP else ""
    sort = _q1(query, "sort", "smart")
    sort = sort if sort in MARKET_SORTS else "smart"
    instock = _q1(query, "instock") in ("1", "on", "true")
    try:
        vmin = float(_q1(query, "min")) if _q1(query, "min") else None
    except ValueError:
        vmin = None
    try:
        vmax = float(_q1(query, "max")) if _q1(query, "max") else None
    except ValueError:
        vmax = None
    try:
        page_no = max(1, int(_q1(query, "page", "1")))
    except ValueError:
        page_no = 1

    where = [CONF_MAP[conf]]
    args: list = []
    if kw:
        for term in kw.split():
            where.append("(o.raw_name LIKE ? ESCAPE '\\' OR o.product_name LIKE ? ESCAPE '\\' "
                         "OR s.name LIKE ? ESCAPE '\\')")
            args += [_like(term)] * 3
    if platform:
        slugs = _platform_slugs(platform)
        if not slugs:
            where.append("1=0")          # 未知平台 → 空结果，不静默放行成全库
        else:
            where.append("o.product_slug IN (" + ",".join("?" * len(slugs)) + ")")
            args += slugs
    if vmin is not None:
        where.append("o.price >= ?"); args.append(vmin)
    if vmax is not None:
        where.append("o.price <= ?"); args.append(vmax)
    if instock:
        where.append("o.stock > 0")
    w = " AND ".join(where)

    conn = connect()
    total = conn.execute(
        f"SELECT COUNT(*) FROM offers o JOIN shops s ON s.id=o.shop_id WHERE {w}", args).fetchone()[0]
    pages = max(1, (total + MARKET_PAGE - 1) // MARKET_PAGE)
    page_no = min(page_no, pages)
    rows = conn.execute(
        f"SELECT s.name,o.raw_name,o.price,o.stock,o.delivery,o.is_standard,o.url,o.updated_at,"
        f"o.period,s.sales_text,s.joined_months,s.deposit,s.auth_type,o.shop_id "
        f"FROM offers o JOIN shops s ON s.id=o.shop_id WHERE {w} "
        f"ORDER BY {MARKET_SORTS[sort]} LIMIT ? OFFSET ?",
        args + [MARKET_PAGE, (page_no - 1) * MARKET_PAGE]).fetchall()
    conn.close()
    table_rows = [(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8],
                   _rep_short(r[9], r[10]), r[13]) for r in rows]

    # 链接一律带上当前筛选条件，翻页 / 切排序不丢上下文
    def url(**over):
        qs = {"q": kw, "platform": platform, "conf": conf, "min": _q1(query, "min"),
              "max": _q1(query, "max"), "sort": sort, "instock": "1" if instock else "",
              "page": ""}
        qs.update(over)
        pairs = [(k, v) for k, v in qs.items() if v not in ("", None)]
        return "/market" + ("?" + "&".join(f"{k}={quote(str(v))}" for k, v in pairs) if pairs else "")

    cats = sorted({(p.get("category") or "") for p in (_load_publish_stats() or {}).get("products", [])})
    plt_tabs = "".join(
        [f"<a href='{url(platform='', page='')}'{_on(not platform)}>全部</a>"]
        + [f"<a href='{url(platform=c, page='')}'"
           f"{_on(platform.lower() == c.lower())}>{html.escape(c)}</a>"
           for c in cats if c])
    # v2.17：范围与排序从「两行药丸标签」收进同一个表单的两个下拉。
    # 这两个开关改得少（大多数人按默认口径看），占两行标签只为了让页面显得功能多。
    def _opts(items, cur):
        return "".join(
            f"<option value='{html.escape(k)}'"
            + (" selected" if k == cur else "")
            + f">{html.escape(lbl)}</option>" for k, lbl in items)
    bar = (f"<form class='fbar' action='/market' method='get'>"
           f"<input type='search' name='q' value='{html.escape(kw)}' placeholder='商品名或店名'>"
           f"<input type='number' name='min' step='0.01' min='0' "
           f"value='{html.escape(_q1(query, 'min'))}' placeholder='最低价' aria-label='最低价'>"
           f"<span class='dim'>–</span>"
           f"<input type='number' name='max' step='0.01' min='0' "
           f"value='{html.escape(_q1(query, 'max'))}' placeholder='最高价' aria-label='最高价'>"
           f"<label><input type='checkbox' name='instock' value='1'"
           f"{' checked' if instock else ''}> 只看有货</label>"
           f"<select name='conf' aria-label='报价范围'>"
           + _opts((("", "只看已核实"), ("mid", "含待复核"), ("all", "含已排除")), conf)
           + f"</select><select name='sort' aria-label='排序'>"
           + _opts(tuple(SORT_LABEL.items()), sort)
           + f"</select><button type='submit'>筛选</button>"
           f"<a class='reset' href='/market'>重置</a></form>")
    pg = ""
    if pages > 1:
        nums = [n for n in (page_no - 2, page_no - 1, page_no, page_no + 1, page_no + 2)
                if 1 <= n <= pages]
        parts = [f"<a href='{url(page=1)}'>首页</a>"]
        if page_no > 1:
            parts.append(f"<a href='{url(page=page_no - 1)}'>上一页</a>")
        parts += [f"<b>{n}</b>" if n == page_no else f"<a href='{url(page=n)}'>{n}</a>" for n in nums]
        if page_no < pages:
            parts.append(f"<a href='{url(page=page_no + 1)}'>下一页</a>")
        parts.append(f"<a href='{url(page=pages)}'>末页 {pages}</a>")
        pg = "<div class='pg'>" + "".join(parts) + "</div>"

    if total == 0:
        body = (f"<h1>全部报价</h1>"
                f"<p class='meta'>共 0 条报价</p>{bar}"
                f"<p class='empty'>没有匹配的报价，换个关键词或放宽价格区间。</p>")
    else:
        body = (f"<h1>全部报价</h1>"
                f"<p class='meta'>共 {total} 条报价 · 第 {page_no} / {pages} 页</p>"
                f"<div class='tabs'>{plt_tabs}</div>{bar}"
                # 全部报价是原始流水，逐行纠错入口留到首页与产品页——那两处才是
                # 我们「报出这个价」的地方；50 行各挂一个链接只是噪音。
                f"<div class='tbl'>{_offer_table(table_rows, report=False)}</div>{pg}")
    return page("全部报价 · 搜索与筛选", body, active="market", keyword=kw)


def _stock_heading(label: str, rows, suffix: str = "") -> str:
    """v2.15.1：分区标题补有货/缺货口径。

    原口径只写「已核实报价（74 条）」，但列表里混着缺货行——缺货也占条数与渠道数，
    读者会以为 74 条都能买。改成「共 N 条：有货 X 条，缺货 Y 条」；无缺货时退回
    「（N 条）」，不制造空信息。只改标题文案，不拆列表、不动行内缺货标记。
    """
    total = len(rows)
    instock = sum(1 for r in rows if (r[3] or 0) > 0)
    outstock = total - instock
    if total and outstock:
        return f"<h3>{label}（共 {total} 条：有货 {instock} 条，缺货 {outstock} 条{suffix}）</h3>"
    return f"<h3>{label}（{total} 条{suffix}）</h3>"


def _offer_table(rows, slug="", report=True):
    """报价表：一行一条报价。

    v2.17 改动只在表现层——状态从「有货/缺货」两个词改成绿点/灰点 + 词（点不占文字），
    交付与周期从两个药丸标签改成一行小字，操作列只留一个外链。列序一动都不能动：
    tests_v216 的 rows_of() 按位置读 [0]状态 [1]店铺 [2]商品 [4]价格 [5]更新，
    手机端 e2e 也按 `.market tr` 的第 5 个子元素取价格。
    """
    trs = ""
    for shop, raw, price, stock, dlv, std, url, ts, period, rep, sid in rows:
        spec = " · ".join(x for x in (dlv, period) if x)
        if not std:
            spec = (spec + " · 非标准") if spec else "非标准"
        rep_link = _report_link(raw, slug or "", price, shop) if report else ""
        # v2.15.3：店名改站内内链，可从任意一条报价追溯「这家店还有什么」。
        # 店 id 来自库，仍走 html.escape；内链不涉及外跳，不需要 nofollow。
        shop_cell = (f"<a href='/market/shop/{html.escape(str(sid or ''))}'>{html.escape(shop)}</a>"
                     if sid else html.escape(shop))
        dot = "<span class='dot'></span>" if stock > 0 else "<span class='dot off'></span>"
        goods = safe_url(url)
        # v2.9：外链先过 safe_url（伪协议/含空白的 URL 不渲染成链接）。
        goods_cell = (f"<a href='{html.escape(goods)}' target='_blank' rel='nofollow noopener'>原商品页</a>"
                      if goods else "")
        trs += (f"<tr><td>{dot}{'有货' if stock > 0 else '缺货'}</td>"
                f"<td>{shop_cell}<br><span class='dim'>{html.escape(rep)}</span></td>"
                f"<td title='{html.escape(raw)}'>{html.escape(raw)}</td>"
                f"<td class='dim'>{html.escape(spec)}</td>"
                f"<td class='r'><span class='p'>¥{price:.2f}</span></td>"
                f"<td class='dim'>{_fmt_ts(ts)}</td>"
                f"<td class='act'>{goods_cell}{rep_link}</td></tr>")
    return (f"<table class='market'><thead><tr><th>状态</th><th>店铺</th><th>商品</th>"
            f"<th>交付</th><th class='r'>价格</th><th>更新</th><th></th></tr></thead>"
            f"<tbody>{trs}</tbody></table>")

def category(slug: str) -> bytes:
    try:
        return _category_inner(slug)
    except Exception:
        return page("数据暂不可用",
                    "<p class='muted'>数据库读取失败，数据暂不可用，请稍后重试。</p>")

def _category_inner(slug: str) -> bytes:
    conn = connect()
    base = ("SELECT s.name,o.raw_name,o.price,o.stock,o.delivery,o.is_standard,o.url,o.updated_at,"
            "o.period,s.sales_text,s.joined_months,s.deposit,s.auth_type,o.confidence,o.product_name,"
            "o.shop_id "
            # v2.17：有货优先再按价。纯按价会把买不到的缺货报价顶到第一屏，
            # 和首页/全部报价的默认口径不一致。
            "FROM offers o JOIN shops s ON s.id=o.shop_id WHERE o.product_slug=? "
            "ORDER BY (o.stock > 0) DESC, o.price")
    rows = conn.execute(base, (slug,)).fetchall()
    neg_n = conn.execute(
        "SELECT COUNT(*) FROM offers WHERE product_slug='other'").fetchone()[0]
    conn.close()
    if not rows:
        return page("未找到", "<p class='empty'>暂无该产品的报价。</p>")
    def split(conf):
        return [(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8],
                 _rep_short(r[9], r[10]), r[15]) for r in rows if r[13] == conf]
    hi, mid = split("high"), split("medium")
    low_n = len([r for r in rows if r[13] == "low"])
    pname = rows[0][14] if rows else slug
    # 只统计有货：缺货报价计入条数但从不参与最低价（v2.9 起的全站口径）。
    # 首版这里漏了 stock>0，产品页头条一度显示缺货的 ¥10.00。
    best = min((r[2] for r in hi if r[2] is not None and (r[3] or 0) > 0), default=None)
    facts = ([f"最低 ¥{best:.2f}"] if best is not None else []) + [
        f"{len(hi)} 条已核实", f"{len(mid)} 条待复核"]
    body = (f"<h1>{html.escape(pname)}</h1><p class='meta'>{' · '.join(facts)}</p>"
            + _stock_heading("已核实报价", hi)
            + (f"<div class='tbl'>{_offer_table(hi, slug)}</div>" if hi
               else "<p class='empty'>暂无</p>")
            + _stock_heading("待复核", mid, "，交付未知或非标准，不作购买依据")
            + (f"<div class='tbl'>{_offer_table(mid, slug)}</div>" if mid
               else "<p class='empty'>暂无</p>")
            + f"<h3>已排除</h3><p class='empty'>本产品低置信 {low_n} 条；全库另有 {neg_n} 条未归类或负向排除"
            f"（接码、教程、激活链接等），均不参与比价。</p>")
    return page(f"{pname} 价格对比", body, active="market")

def shop(shop_id: str) -> bytes:
    try:
        return _shop_inner(shop_id)
    except Exception:
        return page("数据暂不可用",
                    "<p class='muted'>数据库读取失败，数据暂不可用，请稍后重试。</p>")

def _shop_inner(shop_id: str) -> bytes:
    conn = connect()
    info = conn.execute(
        "SELECT name,platform,url,sales_text,joined_months,deposit,auth_type FROM shops WHERE id=?",
        (shop_id,)).fetchone()
    rows = conn.execute(
        "SELECT raw_name,price,stock,product_name,confidence,url FROM offers WHERE shop_id=? ORDER BY price",
        (shop_id,)).fetchall()
    conn.close()
    if not info:
        return page("未找到", "<p>店铺不存在。</p>")
    rep = _rep_text(info[3], info[4], info[5], info[6])

    def _goods_cell(u):
        """v2.15.3：店铺页原先只有五列、没有任何购买入口——用户点进店铺后无处可去。
        链接先过 safe_url，不合法就显示占位符而不是死链；外跳统一新窗口 + noopener。
        v2.17 只把内联样式换成类名：本页 test_v2153 会数 target/noopener/nofollow
        的出现次数必须等于链接数，所以这里不能多出任何一种。"""
        safe = safe_url(u)
        if not safe:
            return "—"
        return (f"<a href='{html.escape(safe)}' target='_blank' "
                f"rel='nofollow noopener noreferrer'>原商品页</a>")

    # 置信度原本直接印 high/medium/low，给访客看的是英文枚举；这里是唯一一处
    # 展示它的地方，翻成中文不涉及任何数据与口径。
    CONF_CN = {"high": "已核实", "medium": "待复核", "low": "已排除"}
    trs = "".join(
        f"<tr><td>{html.escape(n)}</td><td class='dim'>{html.escape(pn)}</td>"
        f"<td class='r'><span class='p'>¥{p:.2f}</span></td>"
        f"<td class='r'>{'不限量' if s == 9999 else s}</td>"
        f"<td class='dim'>{CONF_CN.get(cf or '', html.escape(cf or ''))}</td>"
        f"<td class='act'>{_goods_cell(u)}</td></tr>"
        for n, p, s, pn, cf, u in rows)
    shop_url = safe_url(info[2])
    # 这一行刻意不加 target/rel：本页有「target/noopener/nofollow 计数 == 原商品页链接数」
    # 的回归断言（tests_v2153），多一个属性就判外链属性泄漏。
    shop_link = (f"<a href='{html.escape(shop_url)}'>原店 ↗</a>"
                 if shop_url else "（链接不合法）")
    return page(info[0], f"<h1>{html.escape(info[0])}</h1>"
                         f"<p class='meta tight'>{html.escape(info[1])} · {shop_link}</p>"
                         f"<p class='facts'>{html.escape(rep)}</p>"
                         f"<div class='tbl'><table class='shop'><thead><tr>"
                         f"<th>商品</th><th>归类</th><th>价格</th><th>库存</th><th>置信度</th>"
                         f"<th>原商品页</th></tr></thead><tbody>{trs}</tbody></table></div>",
                         active="market")

# ============ v2.14：纠错提交改服务端代理 + IP 限流 ============
# 为什么改：v2.12/v2.13 是前端直连云库。publishableKey 本来就是公开值（要放进前端代码），
# 所以任何人拿到页面源码都能无限量往 price_reports 灌数据——这不是「可能的隐患」，是
# 打开页面就能复现的现状。云服务的 auth 刻意不提供匿名登录（官方文档明确不支持），
# 因此没法用「身份」做限流。
# 改法：前端只提交到本站 /api/report，服务端做 IP + 时间窗限流，再转发云库。
# 限流发生在服务端，绕不过前端；访客也不用注册登录。
# 顺带收益：前端不再依赖 cdn.jsdelivr 的 SDK（国内访问不稳），少一个失败点。
REPORT_RL = {"window": 3600, "per_ip": 5, "total": 200}
_rl_ip = {}          # ip -> [时间戳]
_rl_global = []      # 全站时间戳，兜底防分布式刷
_rl_lock = threading.Lock()

def report_rate_check(ip, now=None):
    """记账式限流：放行即计数。返回 (是否放行, 拒绝范围 'ip'/'global')。
    只在校验通过后调用——用户填错价格不该消耗配额。"""
    now = time.time() if now is None else now
    cutoff = now - REPORT_RL["window"]
    with _rl_lock:
        bucket = [t for t in _rl_ip.get(ip, []) if t > cutoff]
        glob = [t for t in _rl_global if t > cutoff]
        if len(bucket) >= REPORT_RL["per_ip"]:
            _rl_ip[ip] = bucket
            return False, "ip"
        if len(glob) >= REPORT_RL["total"]:
            _rl_global[:] = glob
            return False, "global"
        bucket.append(now); glob.append(now)
        _rl_ip[ip] = bucket
        _rl_global[:] = glob
        if len(_rl_ip) > 20000:      # 防内存膨胀：清掉窗口内已空的 IP
            for k in [k for k, v in _rl_ip.items() if not v]:
                del _rl_ip[k]
        return True, ""

def reset_rate_limit():
    """测试用：清空限流状态。"""
    with _rl_lock:
        _rl_ip.clear()
        _rl_global.clear()

def client_ip(handler):
    """取真实客户端 IP。多了一层反向代理，X-Forwarded-For 形如「客户端, 代理1, 代理2」，
    末尾一段是最近一层代理看到的地址，取它比取首段安全（首段可被请求方伪造）。"""
    xff = handler.headers.get("X-Forwarded-For", "")
    if xff:
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        if parts:
            return parts[-1]
    return handler.client_address[0]

CLOUD_REST = CLOUD_CFG["endpoint"] + "/.cloud/database/rest/price_reports"

def clean_report(payload):
    """校验并收敛前端提交体。返回 (row, 错误码)；row 为 None 表示不合法。"""
    if not isinstance(payload, dict):
        return None, "bad_payload"
    def s(key, limit):
        v = payload.get(key)
        return v.strip()[:limit] if isinstance(v, str) else ""
    slug, name = s("product_slug", 60), s("product_name", 80)
    if not slug or not name:
        return None, "missing_product"
    try:
        actual = float(payload.get("actual_price"))
    except (TypeError, ValueError):
        return None, "bad_price"
    if not (0 <= actual <= 100000):
        return None, "bad_price"
    listed = None
    raw_listed = payload.get("listed_price")
    if raw_listed not in (None, ""):
        try:
            listed = float(raw_listed)
        except (TypeError, ValueError):
            listed = None
        if listed is not None and not (0 <= listed <= 100000):
            listed = None
    return {
        "product_slug": slug,
        "product_name": name,
        "shop_name": s("shop_name", 80) or None,
        "listed_price": listed,
        "actual_price": actual,
        "issue_type": "price_mismatch",
        "note": s("note", 200) or None,
        "page_url": s("page_url", 200) or "/",
    }, ""

def push_report(row, timeout=8):
    """服务端转发到云库。失败返回 (False, 原因码)，不抛异常。"""
    import urllib.error
    import urllib.request
    data = json.dumps(row, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(CLOUD_REST, data=data, method="POST", headers={
        "Content-Type": "application/json",
        "x-wb-webapp-access-key": CLOUD_CFG["publishableKey"],
        "Prefer": "return=minimal",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return (200 <= r.status < 300), ""
    except urllib.error.HTTPError as e:
        return False, "upstream_%s" % e.code
    except Exception:
        return False, "upstream_error"

class Handler(BaseHTTPRequestHandler):
    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def do_POST(self):
        u = urlparse(self.path)
        if u.path != "/api/report":
            self._json(404, {"ok": False, "error": "not_found"}); return
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            n = 0
        if n <= 0 or n > 4096:
            self._json(413, {"ok": False, "error": "bad_length"}); return
        try:
            payload = json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            self._json(400, {"ok": False, "error": "bad_json"}); return
        row, err = clean_report(payload)
        if row is None:
            self._json(400, {"ok": False, "error": err}); return
        ok, why = report_rate_check(client_ip(self))
        if not ok:
            self._json(429, {"ok": False, "error": "rate_limited", "scope": why,
                             "retry_after": REPORT_RL["window"]}); return
        ok, upstream = push_report(row)
        if ok:
            self._json(200, {"ok": True})
        else:
            self._json(502, {"ok": False, "error": upstream})

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            body = home(parse_qs(u.query))
        elif u.path == "/market":
            body = market(parse_qs(u.query))
        elif u.path == "/about":
            body = about()
        elif u.path.startswith("/market/category/"):
            body = category(u.path.rsplit("/", 1)[-1])
        elif u.path.startswith("/market/shop/"):
            body = shop(u.path.rsplit("/", 1)[-1])
        else:
            self.send_response(404); self.end_headers()
            self.wfile.write("404".encode()); return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass

if __name__ == "__main__":
    # v2.10（部署）：托管平台注入 PORT 并要求绑 0.0.0.0。保留原位置参数写法兼容本地开发；
    # 本地只想对内开放时设 BIND=127.0.0.1。
    port = int(os.environ.get("PORT") or (sys.argv[1] if len(sys.argv) > 1 else 8080))
    host = os.environ.get("BIND", "0.0.0.0")
    print(f"比价站原型 v2 已启动：http://{host}:{port}/", flush=True)
    HTTPServer((host, port), Handler).serve_forever()
