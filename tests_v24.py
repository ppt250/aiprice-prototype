#!/usr/bin/env python3
"""v2.4 回归测试：复现 ChatGPT v2.3 复审的 2 个新 P1 + 3 个 P2，逐项验证修复。
在原型目录副本里运行（PRICE_DB 指向临时库）：
  cp -r aiprice-prototype /tmp/aip24 && cd /tmp/aip24 && PRICE_DB=/tmp/aip24/t.db python3 tests_v24.py
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# v2.4：未显式指定 PRICE_DB 时自动用隔离临时库，不依赖操作者设置（ChatGPT v2.3 复审建议）
if not os.environ.get("PRICE_DB"):
    import tempfile as _tf
    from pathlib import Path as _PP
    os.environ["PRICE_DB"] = str(_PP(_tf.mkdtemp(prefix="aip-test-")) / "test.db")

PASS, FAIL = [], []
def t(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" | {extra}" if extra and not cond else ""))

import publish

# ---------- 1) 发布检查彻底加固（P1-01） ----------
stats = {
    "totals": {"shops": 1, "offers": 6, "snapshots": 6, "seed_shops": 1313},
    "confidence": {"high": 5, "medium": 1, "low": 0},
    "rep_filled_shops": 0,
    "products": [{
        "product": "Gemini Pro", "verified_lowest": 9.0, "lowest_spec": "卡密·季付",
        "review_lowest": 9.5, "lowest_ref_spec": "卡密·季付",
        "channels": 1, "verified_offers": 1, "snapshots": 1,
        "spec_groups": [{"spec": "卡密·季付", "lowest": 9.0, "offers": 1, "channels": 1}],
    }],
    "source_status": [],
}
ROW = ("<tr><td>Gemini Pro</td><td>¥9.00 卡密·季付</td><td>¥9.50 卡密·季付</td>"
       "<td>1 家店铺</td><td>1 条</td><td>1 条</td><td>看渠道</td></tr>")
GROUP = "<div>Gemini Pro｜卡密·季付：最低 ¥9.00（1 条报价 / 1 家店）</div>"
HEAD = ("<p>1 家店铺 · 6 条报价 · 历史快照 6 条 · 已核实 5 · 待复核 1 · 已排除 0 · "
        "商家信誉已填充 0 家 · 种子店铺 1313 家</p>"
        "<p>链动小铺 ldxp：已接入 0 家</p><p>云猫寄售 shopapi_catfk：已接入 0 家</p>")
GOOD = f"<html><body>{HEAD}<table>{ROW}</table>{GROUP}</body></html>"

t("正常页面 check 通过", publish.check(stats, GOOD) == [], str(publish.check(stats, GOOD))[:200])

def variant(row=None, group=None, head=None):
    return (f"<html><body>{head if head is not None else HEAD}"
            f"<table>{row if row is not None else ROW}</table>"
            f"{group if group is not None else GROUP}</body></html>")

t("hidden 属性藏正确价被拦",
  publish.check(stats, variant(row=ROW.replace(
      "¥9.00 卡密·季付", '<span hidden>¥9.00</span>¥999.00 卡密·季付'))) != [])
t("aria-hidden 藏正确价被拦",
  publish.check(stats, variant(row=ROW.replace(
      "¥9.00 卡密·季付", '<span aria-hidden="true">¥9.00</span>¥999.00 卡密·季付'))) != [])
t("opacity:0 藏正确价被拦",
  publish.check(stats, variant(row=ROW.replace(
      "¥9.00 卡密·季付", '<span style="opacity:0">¥9.00</span>¥999.00 卡密·季付'))) != [])
t("¥9.001 精度绕过被拦（数值精确比较）",
  publish.check(stats, variant(row=ROW.replace("¥9.00 卡密·季付", "¥9.001 卡密·季付"))) != [])
t("11 条冒充 1 条被拦（计数全串匹配）",
  publish.check(stats, variant(row=ROW.replace(
      "<td>1 家店铺</td><td>1 条</td>", "<td>1 家店铺</td><td>11 条</td>"))) != [])
t("正确规格行只放 display:none 被拦（分组只认可见行）",
  publish.check(stats, variant(
      group=f'<div style="display:none">{GROUP}</div>')) != [])
t("全局数字藏进隐藏节点被拦（口径只认可见文本）",
  publish.check(stats, variant(head=HEAD.replace(
      "种子店铺 1313 家",
      '<span style="display:none">种子店铺 1313 家</span>种子店铺 9999 家'))) != [])

# ---------- 2) 分页 total 固化（P1-02） ----------
from adapters.shopapi import ShopApi16688Adapter

def make_adapter(pages):
    ad = ShopApi16688Adapter()
    def fake_post(path, payload):
        pg = pages[payload["page"] - 1]
        d = {"list": [{"name": f"商品{payload['page']}-{i}", "price": 10.0,
                       "stock_available_quantity": 5, "goods_no": f"g{payload['page']}{i}"}
                      for i in range(pg["n"])]}
        if pg.get("total") is not None:
            d["total"] = pg["total"]
        return {"data": d}
    ad._post = fake_post
    return ad

shop = {"id": "sx", "url": "https://x.invalid/shop/NO1"}
try:
    make_adapter([{"n": 100, "total": 350}, {"n": 50}]).fetch_shop(shop)
    t("后续页缺 total 不冲掉已知值（应抛 pagination_incomplete）", False, "未抛异常")
except RuntimeError as e:
    t("后续页缺 total 不冲掉已知值（应抛 pagination_incomplete）",
      "pagination_incomplete" in str(e), str(e))
got = make_adapter([{"n": 100, "total": 150}, {"n": 50, "total": 150}]).fetch_shop(shop)
t("total 一致且取全正常返回", len(got) == 150, f"got={len(got)}")
try:
    make_adapter([{"n": 100, "total": 350}, {"n": 50, "total": 300}]).fetch_shop(shop)
    t("多页 total 互相矛盾抛错", False, "未抛异常")
except RuntimeError as e:
    t("多页 total 互相矛盾抛错", "pagination_inconsistent" in str(e), str(e))
try:
    make_adapter([{"n": 100, "total": 120}, {"n": 50, "total": 120}]).fetch_shop(shop)
    t("取多于 total 同样抛错（双向核对）", False, "未抛异常")
except RuntimeError as e:
    t("取多于 total 同样抛错（双向核对）", "pagination_incomplete" in str(e), str(e))

# ---------- 3) 价格上限下沉 sanitize（P2-01） ----------
from storage import sanitize_offers
def offer(price):
    return {"raw_name": "Gemini Pro 卡密", "price": price, "stock": 1,
            "url": "https://x.invalid/g1"}
t("1e20 天文价入库清洗即丢弃", sanitize_offers([offer(1e20)]) == [])
t("恰好 100 万丢弃、999999.99 保留",
  sanitize_offers([offer(1_000_000)]) == [] and len(sanitize_offers([offer(999_999.99)])) == 1)

# ---------- 4) 店名保护覆盖空字典（P2-02，完整 run_real 链） ----------
import json as _json
import crawler
from storage import connect, upsert_shop, replace_offers
conn = connect()
upsert_shop(conn, {"id": "smeta", "name": "Real Shop", "platform": "fakeplat",
                   "url": "https://x.invalid/smeta"})
def _full(name, price, url):
    return {"raw_name": name, "price": price, "stock": 5, "url": url,
            "product_slug": "gemini-pro", "product_name": "Gemini Pro",
            "category": "Gemini", "delivery": "卡密", "is_standard": True,
            "period": "", "confidence": "high"}
replace_offers(conn, "smeta", [
    _full("Gemini Pro 卡密", 10.0, "https://x.invalid/a"),
    _full("Gemini Pro 卡密2", 11.0, "https://x.invalid/b")])
conn.commit()

class FakeAdapter:
    def fetch_shop(self, shop):
        return [{"raw_name": "Gemini Pro 卡密", "price": 10.0, "stock": 1,
                 "url": "https://x.invalid/a"},
                {"raw_name": "Gemini Pro 卡密2", "price": 11.0, "stock": 1,
                 "url": "https://x.invalid/b"}]
    def fetch_shop_meta(self, shop):
        return {}  # 接口异常返回空字典——v2.3 的保护在此整段跳过

src = crawler.ROOT / "_test_shops_v24.json"
src.write_text(_json.dumps({"shops": [
    {"id": "smeta", "name": "seed_placeholder", "platform": "fakeplat",
     "url": "https://x.invalid/smeta"}]}), encoding="utf-8")
_old = crawler.ADAPTERS
crawler.ADAPTERS = {"fakeplat": FakeAdapter}
try:
    crawler.run_real(conn, source="_test_shops_v24.json")
finally:
    crawler.ADAPTERS = _old
    src.unlink(missing_ok=True)
name_now = conn.execute("SELECT name FROM shops WHERE id='smeta'").fetchone()[0]
t("meta 返回 {} 时种子占位名不覆盖库内真实名", name_now == "Real Shop", f"name={name_now}")

print(f"\n== {len(PASS)}/{len(PASS)+len(FAIL)} 通过 ==")
sys.exit(1 if FAIL else 0)
