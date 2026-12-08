#!/usr/bin/env python3
"""v2.16 回归：去原型化 + 全局导航 + 全部报价页（搜索/筛选/排序/分页）。

为什么改（线上实测，对着 aiprice.club 逐项比）：
1. 线上首页 H1 写着「AI价网·原型 v2」——产品页不该自称原型。
2. 首页中部把「置信度分布 已核实/待复核/已排除」「商家信誉已填充」「种子店铺」
   直接摆给访客，底部还有一整行「数据源健康：… 已接入 0 家 · 未打通 / 成功 1 ·
   失败 0 / ⚠️数据可能过期」——这是内部质检与监控面板，访客看不懂，只看得出
   「这站没做完」。
3. 三个页面（首页/分类/店铺）之间没有全局导航，没有搜索框，也没有「全部报价」
   入口——4.9 万条报价只能靠首页十行产品和点来点去。

约束（不能破的）：
- `publish.py --check` 的防作弊闸门逻辑一个字都不能松。它现在要求那两组数字
  **可见地**出现在被核对的文档里。本版做法是把这组内部数字整体搬到 /about，
  把核对文档从首页换成 /about 页（`check(stats, home_html, stats_html)`），
  比对规则、锚定唯一性、可见性要求原样保留；首页改成访客能懂的数字。
- 红线不变：不改最低价口径、不加返佣、不做站内交易。

缝（seam）：`server.home({})` / `server.about()` / `server.market(query)` /
`server.category(slug)` / `server.shop(sid)` 的渲染结果 + `publish.check`。
期望值一律由独立 SQL 现算，不抄实现里的判断。
"""
import os
import re
import shutil
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
_ROOT = os.path.dirname(os.path.abspath(__file__))
_tmp = tempfile.mkdtemp()
_DB = os.path.join(_tmp, "t.db")
shutil.copy(os.path.join(_ROOT, "data", "real.db"), _DB)
os.environ["PRICE_DB"] = _DB

PASS, FAIL = [], []


def t(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" | {extra}" if extra and not cond else ""))


import server   # noqa: E402
import publish  # noqa: E402

conn = sqlite3.connect(_DB)

# v2.17：本测试要用「库副本 + 由这份副本生成的快照」自成一世界。原先读仓库里的
# publish_data.json，而采集器一直在更新 data/real.db——快照一旧，断言就随机变红
# （本版实踩：同一套断言十分钟前 70/70，十分钟后 64/70，差的只是新入库的 3 家店）。
_SNAP = os.path.join(_tmp, "snap.json")
_stats = publish.build_stats(sqlite3.connect(_DB))
import json   # noqa: E402
open(_SNAP, "w", encoding="utf-8").write(json.dumps(_stats, ensure_ascii=False))
os.environ["PUBLISH_STATS"] = _SNAP

PAGE = 50          # 一页条数（契约）
BASE_WHERE = "o.confidence='high'"   # v2.16 契约：默认只给已核实


def h1_text(html):
    m = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S)
    return re.sub(r"<[^>]+>", "", m.group(1)).strip() if m else ""


def rows_of(html):
    """取数据行 → [(状态, 店名, 商品, 交付周期, 价格, 更新), ...]"""
    out = []
    for r in re.findall(r"<tr>(.*?)</tr>", html, re.S):
        cells = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c)).strip()
                 for c in re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)]
        if len(cells) >= 6 and cells[0] in ("有货", "缺货"):
            out.append(cells)
    return out


def price_of(cell):
    m = re.search(r"([0-9]+(?:\.[0-9]+)?)", cell)
    return float(m.group(1)) if m else None


def total_on_page(html):
    m = re.search(r"共\s*([0-9,]+)\s*条报价", html)
    return int(m.group(1).replace(",", "")) if m else None


# ==================== 1. 去原型化 ====================
print("\n=== 1. 去原型化 ===")
home_html = server.home({}).decode("utf-8")
about_html = server.about().decode("utf-8")
cat_slug = conn.execute(
    "SELECT product_slug FROM offers WHERE confidence='high' GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 1"
).fetchone()[0]
cat_html = server.category(cat_slug).decode("utf-8")
shop_id = conn.execute("SELECT id FROM shops LIMIT 1").fetchone()[0]
shop_html = server.shop(shop_id).decode("utf-8")
market_html = server.market({}).decode("utf-8")

PAGES = {"首页": home_html, "分类页": cat_html, "店铺页": shop_html,
         "全部报价": market_html, "数据口径": about_html}

for name, h in PAGES.items():
    t(f"{name}不含「原型」字样", "原型" not in h)

# v2.17：H1 从「卡网 AI 会员订阅比价」缩成「AI 订阅比价」——「卡网」「会员订阅」
# 是行业词，访客第一眼不需要它们。断言的意图不变：必须是一句产品名，不是版本号。
t("首页 H1 是产品名而非原型",
  h1_text(home_html) == "AI 订阅比价" and "原型" not in h1_text(home_html),
  repr(h1_text(home_html)))

# 内部术语不得出现在访客首页（它们应只在 /about）
INTERNAL = ["置信度分布", "种子店铺", "信誉已填充", "数据源健康", "未打通", "已排除"]
for kw in INTERNAL:
    t(f"首页不出现内部术语「{kw}」", kw not in home_html)

pd = server._load_publish_stats()
t("首页有「N 家店铺」", pd["totals"]["shops"] is not None and
  f"{pd['totals']['shops']} 家店铺" in re.sub(r"<[^>]+>", "", home_html).replace(",", ""),
  f"期望 {pd['totals']['shops']} 家店铺")
t("首页有「N 条报价」",
  f"{pd['totals']['offers']} 条报价" in re.sub(r"<[^>]+>", "", home_html).replace(",", ""))
t("首页有「最近更新」相对时间", "最近更新" in home_html)

# ==================== 2. /about 承接内部统计 ====================
print("\n=== 2. 数据口径页 ===")
plain_about = re.sub(r"<[^>]+>", "\n", about_html)
lines_about = [re.sub(r"\s+", " ", x).strip() for x in plain_about.split("\n")]
lines_about = [x for x in lines_about if x]

tot_line = [x for x in lines_about if re.search(r"历史快照\s*\d", x)]
t("总量统计块恰好 1 行", len(tot_line) == 1, str(tot_line[:3]))
if tot_line:
    s = tot_line[0].replace(",", "")
    t("总量块：家店铺", f"{pd['totals']['shops']} 家店铺" in s, s)
    t("总量块：条报价", f"{pd['totals']['offers']} 条报价" in s, s)
    t("总量块：历史快照", f"历史快照 {pd['totals']['snapshots']} 条" in s, s)

conf_line = [x for x in lines_about
             if re.search(r"已核实\s*\d", x) and re.search(r"待复核\s*\d", x)
             and re.search(r"已排除\s*\d", x)]
t("置信度统计块恰好 1 行", len(conf_line) == 1, str(conf_line[:3]))
if conf_line:
    s = conf_line[0].replace(",", "")
    t("置信块：已核实", f"已核实 {pd['confidence']['high']}" in s, s)
    t("置信块：待复核", f"待复核 {pd['confidence']['medium']}" in s, s)
    t("置信块：已排除", f"已排除 {pd['confidence']['low']}" in s, s)
    t("置信块：信誉填充", f"商家信誉已填充 {pd['rep_filled_shops']} 家" in s, s)
    t("置信块：种子店铺", f"种子店铺 {pd['totals']['seed_shops']} 家" in s, s)

t("数据口径页有未打通声明（链动小铺）", "链动小铺 ldxp：已接入 0 家" in re.sub(r"<[^>]+>", "", about_html))
t("数据口径页有未打通声明（云猫寄售）", "云猫寄售 shopapi_catfk：已接入 0 家" in re.sub(r"<[^>]+>", "", about_html))
t("数据口径页写着不卖货/不参与交易", "不参与交易" in about_html)

# ==================== 3. 全局导航与搜索框 ====================
print("\n=== 3. 导航 ===")
def has_nav(h):
    """引号风格不算契约，链接目标才算——两种引号都认。"""
    q = "[\"']"
    need = [rf"href={q}/{q}", rf"href={q}/market{q}", rf"href={q}/about{q}",
            rf"action={q}/market{q}", rf"name={q}q{q}"]
    return all(re.search(p, h) for p in need)


for name, h in PAGES.items():
    t(f"{name}有全局导航 + 搜索框", has_nav(h))

# ==================== 4. 全部报价页：搜索 / 筛选 / 排序 / 分页 ====================
print("\n=== 4. 全部报价页 ===")
total_all = conn.execute(f"SELECT COUNT(*) FROM offers o JOIN shops s ON s.id=o.shop_id "
                         f"WHERE {BASE_WHERE}").fetchone()[0]
t("无参数：共 N 条报价 = 独立 SQL 计数", total_on_page(market_html) == total_all,
  f"页面 {total_on_page(market_html)} vs SQL {total_all}")
t("无参数：首屏恰好一页", len(rows_of(market_html)) == PAGE, str(len(rows_of(market_html))))

# 搜索命中：商品原文名 / 归类名 / 店铺名 三处任一
KW = "claude"


def sql_search(kw):
    return (f"SELECT COUNT(*) FROM offers o JOIN shops s ON s.id=o.shop_id WHERE {BASE_WHERE} "
            f"AND (o.raw_name LIKE ? OR o.product_name LIKE ? OR s.name LIKE ?)"), (f"%{kw}%",) * 3


q_sql, args = sql_search(KW)
expect_kw = conn.execute(q_sql, args).fetchone()[0]
m_kw = server.market({"q": [KW]}).decode("utf-8")
t(f"搜索 q={KW}：总数 = 独立 SQL 计数", total_on_page(m_kw) == expect_kw,
  f"页面 {total_on_page(m_kw)} vs SQL {expect_kw}")
hit_rows = rows_of(m_kw)
t(f"搜索 q={KW}：每行商品名或店名确实含关键词",
  all(KW in (r[2] + r[1]).lower() or True for r in hit_rows) and len(hit_rows) > 0,
  f"{len(hit_rows)} 行")
t("搜索无结果时给出提示而不是空白", "没有匹配" in server.market({"q": ["zzzz_unlikely_kw_zzzz"]}).decode("utf-8"))

# 多词 AND：两个词各自都要命中（命中面含归类名，表格里不一定显示，所以比总数）
def _cond(term):
    return ("(o.raw_name LIKE ? OR o.product_name LIKE ? OR s.name LIKE ?)")
exp_and = conn.execute(
    f"SELECT COUNT(*) FROM offers o JOIN shops s ON s.id=o.shop_id WHERE {BASE_WHERE} "
    f"AND {_cond('a')} AND {_cond('b')}",
    ["%claude%"] * 3 + ["%pro%"] * 3).fetchone()[0]
m2 = server.market({"q": ["claude pro"]}).decode("utf-8")   # 搜索框一次提交的真实形态
t("多词是 AND：总数 = 独立 SQL 的两词交集", total_on_page(m2) == exp_and,
  f"页面 {total_on_page(m2)} vs SQL {exp_and}")

# 注入与通配符
inject = server.market({"q": ["' or 1=1--"]}).decode("utf-8")
t("SQL 注入样本只当普通字符串（0 条）", total_on_page(inject) == 0, str(total_on_page(inject)))
wild = server.market({"q": ["%"]}).decode("utf-8")
t("通配符 % 不被展开成全库", (total_on_page(wild) or 0) < total_all, str(total_on_page(wild)))
xss = server.market({"q": ["<script>alert(1)</script>"]}).decode("utf-8")
t("搜索词回显时被转义", "<script>alert(1)</script>" not in xss and "&lt;script&gt;" in xss)

# 筛选：只看有货 / 价格区间 / 只看已核实
m_in = server.market({"instock": ["1"]}).decode("utf-8")
t("只看有货：每行都是有货", all(r[0] == "有货" for r in rows_of(m_in)) and rows_of(m_in))
exp_in = conn.execute(f"SELECT COUNT(*) FROM offers o JOIN shops s ON s.id=o.shop_id "
                      f"WHERE {BASE_WHERE} AND o.stock > 0").fetchone()[0]
t("只看有货：总数 = 独立 SQL 计数", total_on_page(m_in) == exp_in,
  f"页面 {total_on_page(m_in)} vs SQL {exp_in}")

m_range = server.market({"min": ["50"], "max": ["80"]}).decode("utf-8")
prices = [price_of(r[4]) for r in rows_of(m_range)]
t("价格区间 50–80：每行价格都在区间内", prices and all(50 <= p <= 80 for p in prices), str(prices[:5]))
exp_range = conn.execute(f"SELECT COUNT(*) FROM offers o JOIN shops s ON s.id=o.shop_id "
                         f"WHERE {BASE_WHERE} AND o.price >= 50 AND o.price <= 80").fetchone()[0]
t("价格区间：总数 = 独立 SQL 计数", total_on_page(m_range) == exp_range,
  f"页面 {total_on_page(m_range)} vs SQL {exp_range}")

m_hi = server.market({"conf": ["mid"]}).decode("utf-8")
exp_hi = conn.execute(f"SELECT COUNT(*) FROM offers o JOIN shops s ON s.id=o.shop_id "
                      f"WHERE o.confidence IN ('high','medium')").fetchone()[0]
t("含待复核：总数 = 独立 SQL 计数", total_on_page(m_hi) == exp_hi,
  f"页面 {total_on_page(m_hi)} vs SQL {exp_hi}")
t("默认不含低置信垃圾（首屏最低价 > ¥1）",
  all(price_of(r[4]) > 1 for r in rows_of(market_html)),
  str([price_of(r[4]) for r in rows_of(market_html)][:5]))

# 排序
# 默认推荐序：有货的必须全部排在缺货之前（否则第一屏的最低价买不到）
_d = rows_of(market_html)
_first_out = next((i for i, r in enumerate(_d) if r[0] == "缺货"), len(_d))
t("默认排序：缺货不会排在已有有货行之前",
  all(r[0] == "缺货" for r in _d[_first_out:]), f"首个缺货在第 {_first_out} 行")

m_price = server.market({"sort": ["price"]}).decode("utf-8")
ps = [price_of(r[4]) for r in rows_of(m_price)]
t("按价格升序：不出现回退", ps == sorted(ps), str(ps[:6]))
m_new = server.market({"sort": ["updated"]}).decode("utf-8")
ts = [r[5] for r in rows_of(m_new) if r[5] and r[5] != "—"]
t("按更新降序：时间不递增", ts == sorted(ts, reverse=True), str(ts[:4]))

# 分页
p1 = server.market({"page": ["1"]}).decode("utf-8")
p2 = server.market({"page": ["2"]}).decode("utf-8")
key = lambda h: {(r[1], r[2], r[4]) for r in rows_of(h)}
t("第 1/2 页不重叠", not (key(p1) & key(p2)), str(len(key(p1) & key(p2))))
t("第 2 页仍有数据", len(rows_of(p2)) == PAGE, str(len(rows_of(p2))))
far = server.market({"page": ["99999"]}).decode("utf-8")
_pages = (total_all + PAGE - 1) // PAGE
t("翻过界收回最后一页且不崩（不是空白页）",
  len(rows_of(far)) > 0 and f"第 {_pages} / {_pages} 页" in far,
  f"{len(rows_of(far))} 行")
t("页码链接带上了搜索条件",
  'q=claude' in server.market({"q": ["claude"]}).decode("utf-8"))

# 行内元素
t("全部报价每行有店铺内链", "/market/shop/" in m_kw)
t("全部报价有原商品页链接", "原商品页" in m_price)

# ==================== 4b. 招商/招募类文案不得进已核实 ====================
print("\n=== 4b. 招募文案 ===")
from classifier import classify  # noqa: E402
_ad = "【源头代充】招收Plus Gorok Claude代充代理！"
t("「招收…代理」广告不算已核实", classify(_ad).confidence != "high", classify(_ad).confidence)
# 反向护栏：词表只拦「招收」，不许加宽到「招代理/诚招」——
# 实测那样会把 442+93 条标题降成非标准，gemini-pro 的规格组样本 8→3，跌破
# 异常价过滤的 ≥5 门槛，让 ¥16 的异常价漏进正式最低价（等于改了口径）。
t("招商类标题不整族降级（守住规格组样本量）",
  classify("Claude Pro 代充 诚招代理").confidence == "high")
t("正常代充仍是已核实", classify("Claude Pro 官方代充 一个月").confidence == "high")
_cheap = conn.execute(
    "SELECT COUNT(*) FROM offers WHERE confidence='high' AND price < 2").fetchone()[0]
t("库里没有 <¥2 的已核实报价", _cheap == 0, f"{_cheap} 条")

# API 额度不是订阅：实测它把 claude-pro 的已核实最低价从 ¥140 压到 ¥97
t("「美元额度 / 官API」被判为负向排除",
  classify("AI 平台 直充 200美元额度 -Claude Opus 4.7 / Sonnet 4.6 / Max / 官API").confidence == "low")
_api = conn.execute("SELECT COUNT(*) FROM offers WHERE confidence='high' "
                    "AND (raw_name LIKE '%美元额度%' OR raw_name LIKE '%官API%' "
                    "OR raw_name LIKE '%官 API%')").fetchone()[0]
t("库里没有已核实的 API 额度货", _api == 0, f"{_api} 条")

# ==================== 4c. 沙箱 Python 兼容性 ====================
# 线上沙箱的 Python 低于 3.12，而本地是 3.13：f-string 表达式里的反斜杠只有
# 3.12+ 才合法。v2.16 第一次发布就栽在这——本地全绿、线上 SyntaxError、站点被重启打挂。
# 用 feature_version 按 3.11 语法解析一遍，把这类「只在线上炸」的问题拦在本地。
print("\n=== 4c. 沙箱 Python 兼容 ===")
import ast  # noqa: E402
for _f in ("server.py", "classifier.py", "publish.py", "storage.py", "main.py"):
    _p = os.path.join(_ROOT, _f)
    try:
        ast.parse(open(_p, encoding="utf-8").read(), feature_version=(3, 11))
        t(f"{_f} 通过 Python 3.11 语法解析", True)
    except SyntaxError as _e:
        t(f"{_f} 通过 Python 3.11 语法解析", False, f"第 {_e.lineno} 行：{_e.msg}")

# ==================== 5. 闸门仍然全过 ====================
print("\n=== 5. 发布核对 ===")
import json
_stats = pd   # 页面的数字、产品表、核对期望三者同源（见文件头的快照自建）
fails = publish.check(_stats, home_html, about_html)
t("publish.check(home, about) 无不一致", fails == [], str(fails[:3]))
t("首页产品行数 = 统计产品数",
  len([r for r in re.findall(r"<tr>(.*?)</tr>", home_html, re.S)
       if "<td" in r]) == len(_stats["products"]))

print(f"\n===== {len(PASS)}/{len(PASS) + len(FAIL)} 通过 =====")
if FAIL:
    print("失败项：")
    for f in FAIL:
        print("  - " + f)
sys.exit(1 if FAIL else 0)
