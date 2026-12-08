#!/usr/bin/env python3
"""v2.9 回归：链接安全与完整性（针对 ChatGPT v2.8 复审 P1/P2-01/P2-02/P2-03
+ Gemini v2.8 协议白名单备注）。
- P1：商家 URL 不得注入额外 Markdown 链接；伪协议/含空白 URL 不产生购买链接。
- P2-01：render_md 必须带参考价链接。
- P2-02：LDXP 内嵌 JSON 路径优先提取商品页链接，无商品码才回退店铺页。
- P2-03：同价时空/非法 URL 不得抢占有效购买链接（价格不变）。"""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["PRICE_DB"] = os.path.join(tempfile.mkdtemp(), "t.db")

PASS, FAIL = [], []
def t(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" | {extra}" if extra and not cond else ""))

import storage, publish
from adapters.ldxp import LdxpAdapter

# --- safe_url 基础 ---
t("safe_url 放行 https", storage.safe_url("https://a.example/g/1") == "https://a.example/g/1")
t("safe_url 拦 javascript:", storage.safe_url("javascript:alert(1)") is None)
t("safe_url 拦含空格", storage.safe_url("https://a.example/g 1") is None)
t("safe_url 拦空/None/相对路径",
  storage.safe_url("") is None and storage.safe_url(None) is None
  and storage.safe_url("/goods/1") is None)

# --- sanitize：非法 URL 归一为 None，报价保留 ---
out = storage.sanitize_offers([
    {"raw_name": "Gemini Pro 卡密", "price": 9, "stock": 5, "url": "javascript:alert(1)"},
    {"raw_name": "Gemini Pro 卡密", "price": 10, "stock": 5, "url": "https://ok.example/g"}])
t("sanitize 保留报价、非法 URL 置 None",
  len(out) == 2 and out[0]["url"] is None and out[1]["url"] == "https://ok.example/g")

# --- P1 + P2-03：胜出链接安全与同价补链 ---
conn = storage.connect()
conn.execute("INSERT INTO shops(id,name,platform,url) VALUES ('s1','S','p','https://shop')")
def offer(price, url, stock=5):
    conn.execute(
        "INSERT INTO offers(shop_id,raw_name,product_slug,product_name,category,delivery,"
        "is_standard,price,stock,url,period,confidence) VALUES "
        "('s1','Gemini Pro 商品','gemini-pro','Gemini Pro','Gemini','卡密',1,?,?,?,'季付','high')",
        (price, stock, url))
EVIL = "https://merchant.example/goods/1) [假购买](https://evil.example"
# 同价 ¥100 三条：含空格的伪合法 URL（排序靠前但 safe_url 拦）、空 URL、合法 URL
offer(100, "http://bad url")
offer(100, None)
offer(100, "https://goods.example/WIN")
for p in (110, 120, 130, 140, 150):
    offer(p, f"https://goods.example/{p}")
conn.execute(
    "INSERT INTO offers(shop_id,raw_name,product_slug,product_name,category,delivery,"
    "is_standard,price,stock,url,period,confidence) VALUES "
    "('s1','Gemini Pro 商品','gemini-pro','Gemini Pro','Gemini','成品号',1,55,5,"
    "'https://goods.example/REF','','medium')")
conn.commit()
r = [x for x in storage.lowest_prices(conn) if x["product_slug"] == "gemini-pro"][0]
t("P2-03 同价补链：胜出价不变、链接取合法那条",
  r["lowest"] == 100 and r["lowest_url"] == "https://goods.example/WIN",
  f"{r['lowest']} {r['lowest_url']}")

stats = publish.build_stats(conn)
p0 = [x for x in stats["products"] if x["slug"] == "gemini-pro"][0]
md = publish.render_md(stats)
t("P2-01 参考价链接进 MD",
  p0["review_lowest"] == 55 and p0["review_url"] == "https://goods.example/REF"
  and "参考价商家页" in md and "https://goods.example/REF" in md,
  f"{p0['review_lowest']} {p0['review_url']}")

# P1：把注入 URL 直接塞进 stats 渲染，MD 里不得出现第二个链接
stats2 = dict(stats)
evil_stats = {**stats, "products": [{**p0, "verified_url": EVIL,
                                     "spec_groups": [{**g, "url": EVIL} for g in p0["spec_groups"]]}]}
md2 = publish.render_md(evil_stats)
t("P1 注入 URL 被编码：无 [假购买] 链接、无 evil 裸链接",
  "[假购买]" not in md2 and "](https://evil.example)" not in md2, md2[:400])
t("P1 编码后仍是单个合法链接", md2.count("[去商家购买]") >= 1 and "%29" in md2)

# --- P2-02：LDXP 内嵌 JSON 商品页提取 ---
ad = LdxpAdapter()
html = ('<script id="__NEXT_DATA__" type="application/json">'
        '{"props":{"list":['
        '{"name":"Gemini Pro 卡密","price":9,"stock":3,"goods_key":"AbC123"},'
        '{"name":"ChatGPT Plus 成品号","price":42,"stock":2},'
        '{"name":"Claude Pro 代充","price":150,"stock":1,"detail_url":"/item/XyZ789"}'
        ']}}</script>')
offs = ad._from_embedded_json(html, {"url": "https://wzyp.cn/shop/S1"})
by_name = {o["raw_name"]: o["url"] for o in offs}
t("P2-02 商品码拼出商品页", by_name.get("Gemini Pro 卡密") == "https://wzyp.cn/item/AbC123",
  str(by_name))
t("P2-02 现成 /item/ 链接字段优先", by_name.get("Claude Pro 代充") == "https://wzyp.cn/item/XyZ789")
t("P2-02 无商品码回退店铺页", by_name.get("ChatGPT Plus 成品号") == "https://wzyp.cn/shop/S1")

print(f"\n== {len(PASS)}/{len(PASS)+len(FAIL)} 通过 ==")
sys.exit(1 if FAIL else 0)
