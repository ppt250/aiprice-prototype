#!/usr/bin/env python3
"""v2.2 回归测试：复现 ChatGPT/Gemini v2.1 复审的新发现，逐项验证修复。
在原型目录的副本里运行（PRICE_DB 指向临时库），不碰真实库：
  cp -r aiprice-prototype /tmp/aip22 && cd /tmp/aip22 && PRICE_DB=/tmp/aip22/t.db python3 tests_v22.py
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

# 1) 全角分隔符绕过负向（复审 P2-10）
from classifier import classify
for raw in ("Gemini Pro 接－码", "Gemini Pro 接.码", "Gemini Pro 接，码", "Gemini Pro 接码"):
    c = classify(raw)
    t(f"全角/变体负向排除：{raw}", c.confidence == "low" and c.exclude_reason == "negative",
      f"got {c.product_slug}/{c.confidence}/{c.exclude_reason}")

# 2) 负数价格三层拦截（复审 P1-01）
from storage import connect, upsert_shop, replace_offers, lowest_prices, sanitize_offers
conn = connect()
upsert_shop(conn, {"id": "s1", "name": "测试店", "platform": "shopapi_16688", "url": "https://x.invalid/s1"})
neg = [{"raw_name": "Gemini Pro 成品号", "price": -1.0, "stock": 5, "url": "https://x.invalid/g1",
        "product_slug": "gemini-pro", "product_name": "Gemini Pro", "category": "Gemini",
        "delivery": "成品号", "is_standard": True, "period": "", "confidence": "high"}]
t("sanitize 丢弃负数价", sanitize_offers(neg) == [])
replace_offers(conn, "s1", neg)
n = conn.execute("SELECT COUNT(*) FROM offers WHERE shop_id='s1'").fetchone()[0]
t("负数价不入库", n == 0, f"offers={n}")
# 就算直接写库（绕过清洗），聚合层也不许它当最低价
conn.execute("INSERT INTO offers(shop_id,raw_name,product_slug,product_name,category,delivery,"
             "is_standard,price,stock,url,updated_at,period,confidence) VALUES"
             "('s1','Gemini Pro 成品号','gemini-pro','Gemini Pro','Gemini','成品号',1,-1.0,5,"
             "'https://x.invalid/g1',0,'','high')")
conn.commit()
lp = {r["product_slug"]: r for r in lowest_prices(conn)}
t("聚合层拦截负数价", lp.get("gemini-pro", {}).get("lowest") is None,
  f"lowest={lp.get('gemini-pro', {}).get('lowest')}")
conn.execute("DELETE FROM offers WHERE shop_id='s1'"); conn.commit()

# 3) 熔断按去重后计数（复审 P1-03）+ 小店保护
from crawler import should_keep_old
dup = [{"raw_name": "Gemini Pro 成品号", "price": 9.0, "stock": 5, "url": "https://x.invalid/g",
        "product_slug": "gemini-pro", "product_name": "Gemini Pro", "category": "Gemini",
        "delivery": "成品号", "is_standard": True, "period": "", "confidence": "high"}] * 100
clean = sanitize_offers(dup)
t("100 条重复去重后剩 1 条", len(clean) == 1, f"clean={len(clean)}")
t("去重后计数触发熔断（上轮 100）", should_keep_old(100, len(clean)))
t("小店保护：上轮 5 条、本轮 2 条触发", should_keep_old(5, 2))
t("小店正常波动不触发：上轮 5 条、本轮 4 条", not should_keep_old(5, 4))
t("空结果必触发", should_keep_old(3, 0) and should_keep_old(0, 0))

# 4) 分页触及上限必须报错（复审 P1：30 页静默截断）
from adapters.shopapi import ShopApi16688Adapter
ad = ShopApi16688Adapter()
ad._post = lambda path, payload: {"data": {"total": 3500, "list": [
    {"name": f"商品{payload['page']}-{i}", "price": 10, "stock_available_quantity": 5,
     "goods_no": f"g{payload['page']}-{i}"} for i in range(100)]}}
try:
    ad.fetch_shop({"url": "https://www.16688.com.cn/shop/TEST", "shop_no": "TEST"})
    t("分页截断抛错", False, "未抛错")
except RuntimeError as e:
    t("分页截断抛错", "pagination_truncated" in str(e), str(e))

# 5) 信誉数值字段空字符串不覆盖（复审 P2-01）
upsert_shop(conn, {"id": "s2", "name": "信誉店", "platform": "shopapi_16688",
                   "url": "https://x.invalid/s2", "sales_text": "100人付款", "sales_count": 100,
                   "joined_months": 12, "deposit": 100.0, "auth_type": 1})
upsert_shop(conn, {"id": "s2", "name": "", "platform": "shopapi_16688", "url": "https://x.invalid/s2",
                   "sales_text": "", "joined_months": "", "deposit": "", "auth_type": ""})
row = conn.execute("SELECT name,joined_months,deposit,auth_type FROM shops WHERE id='s2'").fetchone()
t("空字符串不覆盖信誉字段", row == ("信誉店", 12, 100.0, 1), f"row={row}")

# 6) selfhosted 冻结（复审 P1-02）
from crawler import ADAPTERS
t("selfhosted 无适配器映射（冻结）", "selfhosted" not in ADAPTERS)

# 7) 规格分组最低价（复审第 5 项 / T2 第一步）
replace_offers(conn, "s1", [
    {"raw_name": "Gemini Pro 卡密 季付", "price": 9.0, "stock": 5, "url": "https://x.invalid/a",
     "product_slug": "gemini-pro", "product_name": "Gemini Pro", "category": "Gemini",
     "delivery": "卡密", "is_standard": True, "period": "季付", "confidence": "high"},
    {"raw_name": "Gemini Pro 成品号 月付", "price": 20.0, "stock": 5, "url": "https://x.invalid/b",
     "product_slug": "gemini-pro", "product_name": "Gemini Pro", "category": "Gemini",
     "delivery": "成品号", "is_standard": True, "period": "月付", "confidence": "high"},
    {"raw_name": "Gemini Pro 成品号 月付", "price": 18.0, "stock": 5, "url": "https://x.invalid/c",
     "product_slug": "gemini-pro", "product_name": "Gemini Pro", "category": "Gemini",
     "delivery": "成品号", "is_standard": True, "period": "月付", "confidence": "high"}])
conn.commit()
g = {x["spec"]: x for x in lowest_prices(conn)[0]["spec_groups"]}
t("规格分组：卡密·季付 ¥9", g.get("卡密·季付", {}).get("lowest") == 9.0, f"groups={list(g)}")
t("规格分组：成品号·月付 ¥18（同组取最低）", g.get("成品号·月付", {}).get("lowest") == 18.0)

# 8) 发布检查逐单元格：隐藏属性骗不过（复审 P1-04）
import publish, server
stats = publish.build_stats(conn)
import json as _json
from pathlib import Path as _P
# v2.4：与 tests_v23 同规矩——写测试统计前备份正式 publish_data.json，测完恢复
_pub = _P(publish.__file__).parent.joinpath("publish_data.json")
_pub_bak = _pub.read_bytes() if _pub.exists() else None
_pub.write_text(_json.dumps(stats, ensure_ascii=False), encoding="utf-8")
good = server.home({}).decode("utf-8")
# v2.16：口径块（总量/置信度/未打通）已从首页搬到 /about，核对文档随之传入，
# 规则不变——仍要求可见、恰好一处、逐值相等，只是换了承载页面。
about_good = server.about().decode("utf-8")
t("正常页面 check 通过", publish.check(stats, good, about_good) == [],
  str(publish.check(stats, good, about_good))[:200])
evil = good.replace("¥9.00", "¥99.00", 1)
# 把正确价格藏进第一个产品行的 title 属性里——v2.1 的整行包含检查会被骗过
import re as _re
evil = _re.sub(r"(<tr>)", r'<tr title="¥9.00">', evil, count=1)
fails = publish.check(stats, evil)
t("隐藏属性假页面被 check 拦下", len(fails) > 0, "fails 为空")

# 9) 种子文件缺失不许伪装成 0（复审 P2-03）
import tempfile
old_root = publish.ROOT
publish.ROOT = _P(tempfile.mkdtemp())
t("种子缺失 total=None", publish.seed_info()["total"] is None)
publish.ROOT = old_root

if _pub_bak is None:
    _pub.unlink(missing_ok=True)
else:
    _pub.write_bytes(_pub_bak)

print(f"\n== {len(PASS)}/{len(PASS)+len(FAIL)} 通过 ==")
sys.exit(1 if FAIL else 0)
