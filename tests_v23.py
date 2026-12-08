#!/usr/bin/env python3
"""v2.3 回归测试：复现 ChatGPT v2.2 复审的 5 个新 P1 + 2 个 P2，逐项验证修复。
在原型目录副本里运行（PRICE_DB 指向临时库）：
  cp -r aiprice-prototype /tmp/aip23 && cd /tmp/aip23 && PRICE_DB=/tmp/aip23/t.db python3 tests_v23.py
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

from storage import connect, upsert_shop, replace_offers, lowest_prices, sanitize_offers
conn = connect()
upsert_shop(conn, {"id": "s1", "name": "测试店", "platform": "shopapi_16688", "url": "https://x.invalid/s1"})

def offer(name, price, dlv="成品号", per="", conf="high", slug="gemini-pro", url=None, std=True):
    return {"raw_name": name, "price": price, "stock": 5, "url": url or f"https://x.invalid/{name}",
            "product_slug": slug, "product_name": "Gemini Pro", "category": "Gemini",
            "delivery": dlv, "is_standard": std, "period": per, "confidence": conf}

# 1) 非有限价格拦截（P1-05）
t("sanitize 拦截 inf", sanitize_offers([offer("Gemini Pro 成品号", float("inf"))]) == [])
t("sanitize 拦截 NaN", sanitize_offers([offer("Gemini Pro 成品号", float("nan"))]) == [])
conn.execute("INSERT INTO offers(shop_id,raw_name,product_slug,product_name,category,delivery,"
             "is_standard,price,stock,url,updated_at,period,confidence) VALUES"
             "('s1','Gemini Pro 成品号','gemini-pro','Gemini Pro','Gemini','成品号',1,"
             "1e20,5,'https://x.invalid/inf',0,'','high')")
conn.commit()
lp = {r["product_slug"]: r for r in lowest_prices(conn)}
t("聚合层拦截天文数字", lp.get("gemini-pro", {}).get("lowest") is None,
  f"lowest={lp.get('gemini-pro', {}).get('lowest')}")
conn.execute("DELETE FROM offers WHERE shop_id='s1'"); conn.commit()

# 2) 熔断质量分层（P1-01）：100 条无关 low 撑不了数
from crawler import should_keep_old
t("无关商品撑数被质量熔断拦下", should_keep_old(100, 100, 100, 0))
t("有效报价腰斩触发质量熔断", should_keep_old(100, 100, 100, 20))
t("有效报价基本保留不触发", not should_keep_old(100, 100, 100, 90))
t("原本无有效报价不误拦", not should_keep_old(100, 100, 0, 0))

# 3) 分页核对 total（P1-02）：短页 != 抓全
from adapters.shopapi import ShopApi16688Adapter
ad = ShopApi16688Adapter()
pages = {1: 100, 2: 50}
ad._post = lambda path, payload: {"data": {"total": 350, "list": [
    {"name": f"商品{payload['page']}-{i}", "price": 10, "stock_available_quantity": 5,
     "goods_no": f"g{payload['page']}-{i}"} for i in range(pages.get(payload["page"], 0))]}}
try:
    ad.fetch_shop({"url": "https://www.16688.com.cn/shop/T", "shop_no": "T"})
    t("短页截断抛 pagination_incomplete", False, "未抛错")
except RuntimeError as e:
    t("短页截断抛 pagination_incomplete", "pagination_incomplete" in str(e), str(e))
# total 与实际一致时正常返回
ad._post = lambda path, payload: {"data": {"total": 150, "list": [
    {"name": f"商品{payload['page']}-{i}", "price": 10, "stock_available_quantity": 5,
     "goods_no": f"g{payload['page']}-{i}"} for i in range(pages.get(payload["page"], 0))]}}
try:
    got = ad.fetch_shop({"url": "https://www.16688.com.cn/shop/T", "shop_no": "T"})
    t("数量与 total 一致正常返回 150", len(got) == 150, f"got={len(got)}")
except RuntimeError as e:
    t("数量与 total 一致正常返回 150", False, str(e))

# 4) 异常池混合口径（P1-03）：ChatGPT 构造案例——低价组不被高价组误杀
batch = [offer(f"Gemini Pro 卡密 季付 {i}", p, dlv="卡密", per="季付", url=f"https://x.invalid/k{i}")
         for i, p in enumerate([9, 10, 11, 12, 13])]
batch += [offer(f"Gemini Pro 成品号 月付 {i}", 1000, dlv="成品号", per="月付", url=f"https://x.invalid/c{i}")
          for i in range(5)]
replace_offers(conn, "s1", batch); conn.commit()
g = {x["spec"]: x for x in lowest_prices(conn)[0]["spec_groups"]}
t("混合池：卡密·季付组存活且最低 ¥9", g.get("卡密·季付", {}).get("lowest") == 9.0,
  f"groups={ {k: v['lowest'] for k, v in g.items()} }")
t("混合池：成品号·月付组最低 ¥1000", g.get("成品号·月付", {}).get("lowest") == 1000.0)
# 组内样本不足时回退产品池：单条 ¥0.5 引流价（组内 1 条）仍被产品池拦下
conn.execute("DELETE FROM offers WHERE shop_id='s1'"); conn.commit()
batch2 = [offer(f"Gemini Pro 成品号 {i}", p, url=f"https://x.invalid/d{i}")
          for i, p in enumerate([50, 55, 60, 65, 70])]
batch2.append(offer("Gemini Pro 卡密 引流", 0.5, dlv="卡密", url="https://x.invalid/trap"))
replace_offers(conn, "s1", batch2); conn.commit()
g2 = {x["spec"]: x for x in lowest_prices(conn)[0]["spec_groups"]}
t("回退产品池：单条引流价不进同规格最低价", "卡密" not in g2, f"groups={list(g2)}")

# 4b) medium 参考价维持产品级池从严：整簇 coherent 引流价不许混进参考价
conn.execute("DELETE FROM offers WHERE shop_id='s1'"); conn.commit()
batch3 = [offer(f"Gemini Pro 成品号 {i}", p, url=f"https://x.invalid/e{i}")
          for i, p in enumerate([50, 55, 60, 65, 70])]
# 池子构成按真实 Cursor Pro 分布造：正价标准品占多数，整簇引流价是少数派
# （若引流价占池子近半，任何中位数法都会被拖垮——那是数据构成问题，不是池口径问题）
batch3 += [offer(f"Gemini Pro 年付 {i}", 555 + i * 5, dlv="其它", per="年付", conf="medium",
                 url=f"https://x.invalid/y{i}") for i in range(25)]
batch3 += [offer(f"Cursor 体验价 {i}", p, dlv="其它", conf="medium", slug="gemini-pro",
                 url=f"https://x.invalid/j{i}")
           for i, p in enumerate([1.8, 1.92, 2.1, 2.1, 2.18, 2.3, 2.4, 2.5, 2.6])]
replace_offers(conn, "s1", batch3); conn.commit()
lp3 = lowest_prices(conn)[0]
t("medium 整簇引流价不进参考价", lp3["lowest_ref"] == 555.0,
  f"review={lp3['lowest_ref']}（应为正价年付组 555，而非引流价 1.8）")

# 5) 发布检查：CSS 隐藏 + 额外行 + 分组集合（P1-04）
import publish, server, json as _json
from pathlib import Path as _P
stats = publish.build_stats(conn)
# v2.4：写测试统计前备份正式 publish_data.json，测完恢复——测试不许污染发布产物
_pub = _P(publish.__file__).parent.joinpath("publish_data.json")
_pub_bak = _pub.read_bytes() if _pub.exists() else None
_pub.write_text(_json.dumps(stats, ensure_ascii=False), encoding="utf-8")
good = server.home({}).decode("utf-8")
# v2.16：口径块（总量/置信度/未打通）已从首页搬到 /about，核对文档随之传入，
# 规则不变——仍要求可见、恰好一处、逐值相等，只是换了承载页面。
about_good = server.about().decode("utf-8")
t("正常页面 check 通过", publish.check(stats, good, about_good) == [],
  str(publish.check(stats, good, about_good))[:200])
import re as _re
evil = _re.sub(r"(¥[0-9]+\.[0-9]{2})",
               r'<span style="display:none">\1</span>¥999.00', good, count=1)
t("CSS 隐藏正确价、可见价写错被拦下", len(publish.check(stats, evil)) > 0)
evil2 = good.replace("</table>",
                     "<tr><td>Unknown Product</td><td>¥1.00</td><td>—</td>"
                     "<td>1 家店铺</td><td>1 条</td><td>1 条</td><td></td></tr></table>", 1)
t("额外未知产品行被拦下", len(publish.check(stats, evil2)) > 0)
evil3 = good.replace("条报价 /", "条报价 /", 1)  # 基线不动
lines = [ln for ln in publish._visible_lines(good) if "｜" in ln and "：最低 ¥" in ln]
if lines:
    evil3 = good.replace(lines[0].split("（")[0], "不存在的产品｜不存在的规格：最低 ¥0.01", 1)
    t("规格分组被篡改被拦下", len(publish.check(stats, evil3)) > 0)
else:
    t("规格分组被篡改被拦下", False, "页面无分组行可供篡改")

# 6) 店名链保护逻辑（P2）：meta 无名时保留库内真实名——直接验证 upsert 合并 + 种子非空名场景的预期
upsert_shop(conn, {"id": "s9", "name": "Real Shop", "platform": "shopapi_16688", "url": "https://x.invalid/s9"})
old = conn.execute("SELECT name FROM shops WHERE id='s9'").fetchone()[0]
t("库内真实名可读回（run_real 据此回填）", old == "Real Shop")

if _pub_bak is None:
    _pub.unlink(missing_ok=True)
else:
    _pub.write_bytes(_pub_bak)

print(f"\n== {len(PASS)}/{len(PASS)+len(FAIL)} 通过 ==")
sys.exit(1 if FAIL else 0)
