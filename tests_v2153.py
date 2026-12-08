#!/usr/bin/env python3
"""v2.15.3 回归：店铺页补「原商品页」列 + 分类页店名改站内内链。

为什么改（线上实测）：
1. 店铺页（/market/shop/<id>）的五列是「商品/归类/价格/库存/置信度」——**没有购买入口**。
   用户从分类页点进店铺，看到一堆报价却无处可点，只能退回分类页再找。而报价的
   url 本来就在库里，是渲染层没消费。
2. 分类页的「店铺/信誉」列把店名当纯文本渲染，无法从报价追溯到店铺主页——
   而店铺页的存在意义就是「这家店还有什么、信誉如何」。

纪律（任务书红线）：链接一律先过 `storage.safe_url`，伪协议/含空白的 URL 不渲染成
链接；不加返佣参数、不做站内交易；店铺库 `/market/shops` 本轮不做。

缝（seam）：`server._shop_inner(shop_id)` 与 `server.category(slug)` 渲染出的 HTML，
外加 `server.shop()` 路由落点。期望值由独立 SQL 现算（哪几条报价有合法 url），
不抄实现里的分支判断。
"""
import html as _h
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


import server            # noqa: E402
from storage import safe_url  # noqa: E402

conn = sqlite3.connect(_DB)

# ---------- 选样本：报价最多且带合法链接的店 ----------
shop_id, shop_name = max(
    ((sid, nm) for sid, nm in conn.execute("SELECT id,name FROM shops")),
    key=lambda x: conn.execute(
        "SELECT COUNT(*) FROM offers WHERE shop_id=? AND url IS NOT NULL AND url<>''",
        (x[0],)).fetchone()[0])
rows = conn.execute("SELECT raw_name,price,url FROM offers WHERE shop_id=? ORDER BY price",
                    (shop_id,)).fetchall()
with_url = [(n, p, u) for n, p, u in rows if safe_url(u)]
no_url = [(n, p, u) for n, p, u in rows if not safe_url(u)]
print(f"# 样本店铺：{shop_id}（{shop_name}）  报价 {len(rows)} 条，其中可点 {len(with_url)} 条")
t("样本店铺有足够数据（≥10 条报价、≥5 条带链接）", len(rows) >= 10 and len(with_url) >= 5,
  f"{len(rows)}/{len(with_url)}")

page = server._shop_inner(shop_id).decode("utf-8")

# ---------- 1. 表头新增「原商品页」列 ----------
t("店铺页表头含「原商品页」", "原商品页" in page)
t("店铺页保留原有五列（商品/归类/价格/库存/置信度）",
  all(k in page for k in ("<th>商品</th>", "<th>归类</th>", "<th>价格</th>",
                          "<th>库存</th>", "<th>置信度</th>")))

# ---------- 2. 链接数量与「库内合法 url 条数」严格相等 ----------
links = re.findall(r"<a href='([^']*)'[^>]*>原商品页</a>", page)
t(f"每条合法链接渲染一个「原商品页」({len(links)} = {len(with_url)})",
  len(links) == len(with_url), f"links={len(links)} expect={len(with_url)}")
t("全页面没有 javascript: 伪协议链接", "javascript:" not in page.lower())

# ---------- 3. 落点正确：抽查最低价那条 ----------
if with_url:
    n0, p0, u0 = with_url[0]
    t(f"最低价报价的链接落点正确（¥{p0:.2f}）",
      f"href='{_h.escape(safe_url(u0))}'" in page, safe_url(u0))

# ---------- 4. 无链接的报价显示占位符，而不是死链 ----------
if no_url:
    t("无合法链接的报价显示「—」", ">—<" in page, page.count(">—<"))

# ---------- 5. 外链属性：新窗口 + noopener、nofollow ----------
t("原商品页链接 target=_blank", page.count("target='_blank'") == len(links), page.count("target='_blank'"))
t("外链带 noopener / nofollow",
  page.count("noopener") == len(links) and page.count("nofollow") == len(links))

# ---------- 6. 分类页店名改内链 /market/shop/<id> ----------
cat = server.category("gemini-pro").decode("utf-8")
hi_shops = [r[0] for r in conn.execute(
    "SELECT DISTINCT o.shop_id FROM offers o WHERE o.product_slug='gemini-pro' AND o.confidence='high'"
    " LIMIT 40")]
missing = [s for s in hi_shops if f"href='/market/shop/{_h.escape(s)}'" not in cat]
t(f"分类页店名为内链（抽查 {len(hi_shops)} 家）", not missing,
  f"缺 {len(missing)} 家，如 {missing[:3]}")
t("分类页仍保留「原商品页」外链（不回归）", ">原商品页</a>" in cat)

# ---------- 7. 内链落点真实可用：走 server.shop() 路由 ----------
target = hi_shops[0]
landed = server.shop(target).decode("utf-8")
real_name = conn.execute("SELECT name FROM shops WHERE id=?", (target,)).fetchone()[0]
t(f"内链落点 /market/shop/{target} 能打开且是这家店",
  _h.escape(real_name) in landed and "店铺不存在" not in landed)

# ---------- 8. safe_url 拒收伪协议（新用例，防渲染层绕过）----------
bogus = server._shop_inner(shop_id).decode("utf-8")
t("safe_url 拒收 javascript: 伪协议", safe_url("javascript:alert(1)") is None)
t("safe_url 拒收含空白的链接", safe_url("https://a.com/a b") is None)
t("页面里不存在以伪协议开头的 href", not re.search(r"href='\s*javascript", bogus, re.I))

# ---------- 9. 店铺库本轮不做：路由未加 ----------
t("本轮不新增 /market/shops 路由",
  "market/shops" not in open(os.path.join(_ROOT, "server.py"), encoding="utf-8").read())

conn.close()
print(f"\n== {len(PASS)}/{len(PASS)+len(FAIL)} 通过 ==")
sys.exit(1 if FAIL else 0)
