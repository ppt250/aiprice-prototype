#!/usr/bin/env python3
"""v2.8 回归：购买直达链接随最低价一起带出（storage.lowest_prices + publish.build_stats）。
胜出报价的 url 必须与胜出价格同源：异常低价被过滤时不能带出它的链接、
缺货报价不参与、参考价（medium）同样带链接、规格组带组内胜出链接。"""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["PRICE_DB"] = os.path.join(tempfile.mkdtemp(), "t.db")

PASS, FAIL = [], []
def t(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" | {extra}" if extra and not cond else ""))

import storage, publish

conn = storage.connect()
conn.execute("INSERT INTO shops(id,name,platform,url) VALUES ('s1','Shop1','shopapi_16688','https://shop1')")
def offer(price, conf, url, stock=5, dlv="卡密", per="季付", shop="s1"):
    conn.execute(
        "INSERT INTO offers(shop_id,raw_name,product_slug,product_name,category,delivery,"
        "is_standard,price,stock,url,period,confidence) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (shop, "Gemini Pro 商品", "gemini-pro", "Gemini Pro", "Gemini", dlv, 1,
         price, stock, url, per, conf))
# high 组：¥10 是异常引流价（池 6 条，中位数 115，30% 阈值 34.5）必须被滤，
# 胜出应为 ¥100 的链接；¥90 缺货不参与。
offer(10, "high", "https://goods/BAIT")
for p, u in [(100, "https://goods/WIN"), (110, "https://goods/B"), (120, "https://goods/C"),
             (130, "https://goods/D"), (140, "https://goods/E")]:
    offer(p, "high", u)
offer(90, "high", "https://goods/NOSTOCK", stock=0)
offer(55, "medium", "https://goods/REF", dlv="成品号", per="")
conn.commit()

rows = storage.lowest_prices(conn)
r = [x for x in rows if x["product_slug"] == "gemini-pro"][0]
t("正式最低价为过滤异常后的 ¥100", r["lowest"] == 100, str(r["lowest"]))
t("正式价链接与胜出报价同源（非引流价链接）", r["lowest_url"] == "https://goods/WIN",
  str(r["lowest_url"]))
t("参考价带出 medium 胜出链接", r["lowest_ref"] == 55 and r["lowest_ref_url"] == "https://goods/REF",
  f"{r['lowest_ref']} {r['lowest_ref_url']}")
g = [x for x in r["spec_groups"] if x["spec"] == "卡密·季付"][0]
t("规格组带组内胜出链接", g["lowest"] == 100 and g["url"] == "https://goods/WIN",
  f"{g['lowest']} {g['url']}")

stats = publish.build_stats(conn)
p = [x for x in stats["products"] if x["slug"] == "gemini-pro"][0]
t("build_stats 透传 verified_url/review_url",
  p["verified_url"] == "https://goods/WIN" and p["review_url"] == "https://goods/REF")
t("build_stats 规格组透传 url",
  [x for x in p["spec_groups"] if x["spec"] == "卡密·季付"][0].get("url") == "https://goods/WIN")
md = publish.render_md(stats)
t("render_md 带购买直达链接", "https://goods/WIN" in md and "去商家购买" in md)

print(f"\n== {len(PASS)}/{len(PASS)+len(FAIL)} 通过 ==")
sys.exit(1 if FAIL else 0)
