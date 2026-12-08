#!/usr/bin/env python3
"""
v2.1 回归测试：逐条复现 ChatGPT/Gemini 源码审核的故障案例，验证修复。
用法：python3 tests_v21.py（全过退出码 0）
"""
from __future__ import annotations
import json, os, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
# v2.4：未显式指定 PRICE_DB 时自动用隔离临时库，不依赖操作者设置（ChatGPT v2.3 复审建议）
if not os.environ.get("PRICE_DB"):
    import tempfile as _tf
    from pathlib import Path as _PP
    os.environ["PRICE_DB"] = str(_PP(_tf.mkdtemp(prefix="aip-test-")) / "test.db")

import storage, crawler
from classifier import classify, is_abnormal_low

PASS, FAIL = [], []

def case(name, fn):
    try:
        fn()
        PASS.append(name)
        print(f"  PASS {name}")
    except AssertionError as e:
        FAIL.append(f"{name}: {e}")
        print(f"  FAIL {name}: {e}")

def fresh_db():
    f = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    f.close()
    storage.DB_PATH = Path(f.name)
    return storage.connect()

# 1) 负向变体绕过（Gemini 点名）
def t_negative_variants():
    assert classify("Gemini Pro 短信验证账号").exclude_reason == "negative"
    assert classify("接-码平台 Gemini 代充").exclude_reason == "negative"
    assert classify("Claude API额度充值").exclude_reason == "negative"
    # v2.13 口径变更：成品号不是订阅服务本体，此前被判 high 进正式比价，
    # 导致「Gemini 成品号 ¥24」「claude 兑换码 ¥11.70」把首页最低价拉到不合理水平。
    # 现在最多 medium（只作待复核参考）。
    assert classify("Gemini Pro 成品号").confidence == "medium"
    assert classify("Gemini Pro 官方代充 月付").confidence == "high"
case("负向变体绕过", t_negative_variants)

# 2) 偶数样本中位数（ChatGPT 复现案例：¥20 不应被误杀）
def t_median():
    assert is_abnormal_low(20, [1, 10, 20, 100, 100, 100]) is False
    assert is_abnormal_low(1, [50, 60, 70, 80, 90, 100]) is True
case("偶数样本中位数", t_median)

# 3) 非标 medium 进参考价（ChatGPT 动态复现案例：¥5 拼车不能被遗漏）
def t_nonstandard_ref():
    conn = fresh_db()
    storage.upsert_shop(conn, {"id": "s1", "name": "店", "platform": "t", "url": "u"})
    raw = [{"raw_name": n, "price": p, "stock": 5, "url": "u"} for n, p in [
        ("Gemini Pro 成品号 一年", 9), ("Gemini Pro 成品号 月付", 30),
        ("Gemini Pro 拼车车位 月付", 5), ("Gemini Pro 成品号 月付", 18)]]
    storage.replace_offers(conn, "s1", crawler.normalize(raw))
    conn.commit()
    rows = {r["product_slug"]: r for r in storage.lowest_prices(conn)}
    g = rows["gemini-pro"]
    # v2.13 口径变更：这批全是「成品号 / 拼车车位」，没有一条是订阅本体，
    # 所以正式最低价为空（旧断言期望 9.0，那是把成品号当正品的错误口径）；
    # 参考价仍要含非标拼车 ¥5，不遗漏信息。
    assert g["lowest"] is None, f"成品号不应进正式最低价，实际 {g['lowest']}"
    assert g["lowest_ref"] == 5.0, f"参考价应含非标拼车 ¥5，实际 {g['lowest_ref']}"
case("非标 medium 进参考价", t_nonstandard_ref)

# 4) 空抓取保留旧数据（两方 P1）
def t_empty_keeps_old():
    conn = fresh_db()
    storage.upsert_shop(conn, {"id": "s1", "name": "店", "platform": "fake", "url": "u"})
    storage.replace_offers(conn, "s1", crawler.normalize(
        [{"raw_name": "Gemini Pro 成品号", "price": 9, "stock": 5, "url": "u"}]))
    conn.commit()
    class EmptyAdapter:
        def fetch_shop(self, shop): return []
    crawler.ADAPTERS["fake"] = EmptyAdapter
    shops = {"shops": [{"id": "s1", "name": "店", "platform": "fake", "url": "u"}]}
    (Path(__file__).parent / "_test_shops.json").write_text(json.dumps(shops), encoding="utf-8")
    crawler.run_real(conn, source="_test_shops.json")
    n = conn.execute("SELECT COUNT(*) FROM offers WHERE shop_id='s1'").fetchone()[0]
    assert n == 1, f"空抓取后旧报价应保留，实际 {n}"
    ok = conn.execute("SELECT ok FROM crawl_logs ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert ok == 0, "空抓取应记失败而非成功"
case("空抓取保留旧数据", t_empty_keeps_old)

# 5) 刷新中途失败回滚（ChatGPT 故障注入复现）
def t_rollback():
    conn = fresh_db()
    storage.upsert_shop(conn, {"id": "s1", "name": "店", "platform": "fake2", "url": "u"})
    storage.replace_offers(conn, "s1", crawler.normalize(
        [{"raw_name": "Gemini Pro 成品号", "price": 9, "stock": 5, "url": "u"}]))
    conn.commit()
    class GoodAdapter:
        def fetch_shop(self, shop):
            return [{"raw_name": "Gemini Pro 成品号", "price": 8, "stock": 5, "url": "u"}]
    crawler.ADAPTERS["fake2"] = GoodAdapter
    orig = crawler.replace_offers
    def broken(conn_, shop_id, offers):
        conn_.execute("DELETE FROM offers WHERE shop_id=?", (shop_id,))
        raise RuntimeError("injected failure after DELETE")
    crawler.replace_offers = broken
    try:
        shops = {"shops": [{"id": "s1", "name": "店", "platform": "fake2", "url": "u"}]}
        (Path(__file__).parent / "_test_shops.json").write_text(json.dumps(shops), encoding="utf-8")
        crawler.run_real(conn, source="_test_shops.json")
    finally:
        crawler.replace_offers = orig
    n = conn.execute("SELECT COUNT(*) FROM offers WHERE shop_id='s1'").fetchone()[0]
    assert n == 1, f"失败回滚后旧报价应保留，实际 {n}"
case("失败回滚保留旧数据", t_rollback)

# 6) 分页取全 + 库存字符串 -1（Gemini/ChatGPT 点名）
def t_pagination_stock():
    from adapters.shopapi import ShopApi16688Adapter
    ad = ShopApi16688Adapter()
    all_items = [{"name": f"Gemini Pro 成品号 {i}", "price": 10 + i,
                  "stock_available_quantity": "-1" if i == 0 else 3,
                  "goods_no": str(i)} for i in range(150)]
    def fake_post(path, payload):
        page, size = payload["page"], payload["page_size"]
        part = all_items[(page - 1) * size: page * size]
        return {"data": {"list": part, "total": len(all_items)}}
    ad._post = fake_post
    offers = ad.fetch_shop({"url": "https://x/shop/ABC"})
    assert len(offers) == 150, f"应取全 150 条，实际 {len(offers)}"
    assert offers[0]["stock"] == 9999, f"字符串 -1 应转不限量，实际 {offers[0]['stock']}"
case("分页取全+库存字符串-1", t_pagination_stock)

# 7) 销量「万」解析 + 保证金类型规范化（两方同判）
def t_meta_parse():
    from adapters.shopapi import ShopApi16688Adapter
    ad = ShopApi16688Adapter()
    ad._post = lambda path, payload: {"data": {"name": "店", "merchant": {
        "sales_count_text": "1.2万人付款", "joined_months": "14",
        "deposit_money": "100", "auth_type": "1"}}}
    meta = ad.fetch_shop_meta({"url": "https://x/shop/ABC", "name": "店"})
    assert meta["sales_count"] == 12000, meta
    assert meta["deposit"] == 100.0 and isinstance(meta["deposit"], float), meta
    assert meta["joined_months"] == 14, meta
case("信誉字段解析规范化", t_meta_parse)

# 8) upsert 空字符串不覆盖旧信誉（ChatGPT 复现）
def t_upsert_empty_guard():
    conn = fresh_db()
    storage.upsert_shop(conn, {"id": "s1", "name": "店", "platform": "t", "url": "u",
                               "sales_text": "706人付款", "sales_count": 706})
    conn.commit()
    storage.upsert_shop(conn, {"id": "s1", "name": "店", "platform": "t", "url": "u",
                               "sales_text": "", "sales_count": None})
    conn.commit()
    row = conn.execute("SELECT sales_text,sales_count FROM shops WHERE id='s1'").fetchone()
    assert row == ("706人付款", 706), row
case("空字符串不覆盖信誉", t_upsert_empty_guard)

# 9) publish --check 能拦假页面（ChatGPT 复现：旧 check 会误通过）
def t_check_catches_fake():
    import publish, server
    conn = fresh_db()
    storage.upsert_shop(conn, {"id": "s1", "name": "店", "platform": "t", "url": "u"})
    storage.replace_offers(conn, "s1", crawler.normalize(
        [{"raw_name": "Gemini Pro 成品号 一年", "price": 9, "stock": 5, "url": "u"}]))
    conn.commit()
    stats = publish.build_stats(conn)
    orig_home, orig_load = server.home, server._load_publish_stats
    server._load_publish_stats = lambda: stats
    fake = ("<html><body><p>1 家店铺 · 1 条报价 · 历史快照 1 条</p>"
            "<p>已核实 1 · 待复核 0 · 已排除 0 商家信誉已填充 0 家 种子店铺 0 家</p>"
            "链动小铺 ldxp：已接入 0 家 云猫寄售 shopapi_catfk：已接入 0 家</body></html>")
    server.home = lambda q: fake.encode()
    try:
        fails = publish.check(stats)
    finally:
        server.home, server._load_publish_stats = orig_home, orig_load
    assert fails, "无真实产品行的假页面必须被 check 拦下"
case("publish check 拦假页面", t_check_catches_fake)

# 10) 同批重复报价去重（Gemini 点名）
def t_dedupe():
    conn = fresh_db()
    storage.upsert_shop(conn, {"id": "s1", "name": "店", "platform": "t", "url": "u"})
    o = crawler.normalize([{"raw_name": "Gemini Pro 成品号", "price": 9, "stock": 5, "url": "u"}])
    storage.replace_offers(conn, "s1", o + o)
    conn.commit()
    n = conn.execute("SELECT COUNT(*) FROM offers").fetchone()[0]
    ns = conn.execute("SELECT COUNT(*) FROM offer_snapshots").fetchone()[0]
    assert (n, ns) == (1, 1), (n, ns)
case("同批重复去重", t_dedupe)

Path(Path(__file__).parent / "_test_shops.json").unlink(missing_ok=True)
print(f"\n== {len(PASS)} 通过 / {len(FAIL)} 失败 ==")
sys.exit(1 if FAIL else 0)
