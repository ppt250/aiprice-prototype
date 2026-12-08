#!/usr/bin/env python3
"""
爬虫主程序 —— 定时轮询种子店铺，归类清洗后入库。

用法：
  python3 crawler.py --demo          # 不碰网络，用内置模拟店铺跑通全链路（先跑这个验证）
  python3 crawler.py --once          # 按 shops.json 真实抓一轮
  python3 crawler.py --interval 3600 # 每小时一轮，常驻（和原站同节奏）

设计对应原站：
- 种子店铺来自 shops.json（原站是商家提交收录后进名单，这里就是改这个文件）
- 平台 -> 适配器分发；新平台只需在 adapters/ 加一个文件并在 ADAPTERS 注册
- 每店整表刷新，失败保留旧数据并打日志，不让一家店拖垮整轮
"""
from __future__ import annotations
import argparse, json, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from classifier import classify
from storage import connect, upsert_shop, replace_offers, log_crawl, sanitize_offers
from adapters.ldxp import LdxpAdapter
from adapters.generic import GenericAdapter
from adapters.shopapi import ShopApi16688Adapter, ShopApiCatfkAdapter

# v2.2：selfhosted 冻结（复审 P1，数据源可信度）——discover 给未识别平台存的是
# aiprice.club 自己的店铺页 URL，映射到 GenericAdapter 等于抓同行聚合页冒充商家原站报价。
# 未确认原始商家域名/商品页之前保持无映射（run_real 会 skip 并留痕），不进正式采集。
ADAPTERS = {"ldxp": LdxpAdapter, "generic": GenericAdapter,
            "shopapi_16688": ShopApi16688Adapter, "shopapi_catfk": ShopApiCatfkAdapter}

def should_keep_old(prev_n: int, new_n: int, prev_q: int = 0, new_q: int = 0) -> bool:
    """抓取熔断（v2.2 重做、v2.3 加质量分层）：new_n 必须是去重+验价后的有效条数
    （v2.1 在去重前计数，重复报价可绕过）。总量规则：0 条必拦；大店（≥10）跌破 30% 拦；
    小店（3–9 条）跌破 50% 也拦。
    v2.3 质量规则（ChatGPT v2.2 复审 P1）：只看总量时，100 条被判 low 的无关商品
    能顶替 100 条有效报价整店刷新。故再对「目标产品有效报价数」（high+medium）同口径
    设防：上轮有有效报价、本轮归零必拦；大店跌破 30%、小店跌破 50% 同拦。"""
    if new_n == 0:
        return True
    if prev_n >= 10 and new_n < prev_n * 0.3:
        return True
    if 3 <= prev_n < 10 and new_n < prev_n * 0.5:
        return True
    if prev_q >= 1 and new_q == 0:
        return True
    if prev_q >= 10 and new_q < prev_q * 0.3:
        return True
    if 3 <= prev_q < 10 and new_q < prev_q * 0.5:
        return True
    return False
ROOT = Path(__file__).parent

# ---- Demo 数据：3 家模拟店、20 条报价，专门用来验证归类/最低价/过滤逻辑 ----
DEMO_SHOPS = [
    {"id": "demo-a", "name": "云边AI小卖部(模拟)", "platform": "demo", "url": "https://example.invalid/shop/a"},
    {"id": "demo-b", "name": "怪兽源头小铺(模拟)", "platform": "demo", "url": "https://example.invalid/shop/b"},
    {"id": "demo-c", "name": "低价引流店(模拟)", "platform": "demo", "url": "https://example.invalid/shop/c"},
]
DEMO_OFFERS = {
    "demo-a": [
        ("Gemini Pro 成品号 12个月", 7.00, 50), ("Gemini Pro 学生认证得12个月一次卡", 6.25, 10),
        ("ChatGPT Plus 代充 月付", 68.00, 20), ("Claude Pro 成品号", 85.00, 5),
        ("Gemini Pro 卡密", 8.80, 0),  # 缺货，不计最低价
    ],
    "demo-b": [
        ("Gemini Pro 成品号", 9.50, 30), ("Gemini Pro 代充 官方直充", 25.00, 6), ("Gemini Ultra 成品号", 49.00, 8),
        ("ChatGPT Plus 成品号", 55.00, 15), ("ChatGPT Plus 拼车车位", 18.00, 40),  # 非标准
        ("Claude Pro 代充", 92.00, 12), ("Cursor Pro 卡密 月付", 45.00, 25),
        ("Grok 成品号", 38.00, 9),
    ],
    "demo-c": [
        ("Gemini Pro 成品号 引流特价", 0.50, 99),  # 异常低价：同产品样本达 5 条后会被中位数规则剔除
        ("Gemini Pro 成品号", 12.00, 20), ("ChatGPT Plus 成品号", 60.00, 7),
        ("Claude Max 成品号", 320.00, 3), ("Copilot Pro 代充", 52.00, 11),
        ("Gemini Pro 日租试用", 1.00, 100),  # 非标准
        ("不知名小工具账号", 3.00, 50),
    ],
}

def normalize(raw_offers: list[dict]) -> list[dict]:
    out = []
    for o in raw_offers:
        c = classify(o["raw_name"])
        out.append({**o, "product_slug": c.product_slug, "product_name": c.product_name,
                    "category": c.category, "delivery": c.delivery, "is_standard": c.is_standard,
                    "period": c.period, "confidence": c.confidence,
                    "exclude_reason": c.exclude_reason})
    return out

def run_demo(conn):
    for shop in DEMO_SHOPS:
        upsert_shop(conn, shop)
        raw = [{"raw_name": n, "price": p, "stock": s, "url": shop["url"]}
               for n, p, s in DEMO_OFFERS[shop["id"]]]
        offers = normalize(raw)
        replace_offers(conn, shop["id"], offers)
        print(f"[demo] {shop['name']}: {len(offers)} 条入库")
    conn.commit()

def run_real(conn, limit: int | None = None, source: str = "shops.json", platform: str | None = None):
    shops_file = ROOT / source
    shops = json.loads(shops_file.read_text(encoding="utf-8"))["shops"]
    if platform:
        shops = [s for s in shops if s["platform"] == platform]
    if limit:
        shops = shops[:limit]
    adapters = {k: v() for k, v in ADAPTERS.items()}
    for shop in shops:
        adapter = adapters.get(shop["platform"])
        if adapter is None:
            print(f"[skip] 未知平台 {shop['platform']}: {shop['name']}")
            continue
        try:
            raw = adapter.fetch_shop(shop)
            # v2.2：先清洗（去重+价格合法性）再判熔断——熔断与入库共用同一份有效条数，
            # 重复报价/非法价格不再能撑大计数绕过保护（复审 P1）。
            offers = sanitize_offers(normalize(raw))
            prev_n = conn.execute("SELECT COUNT(*) FROM offers WHERE shop_id=?",
                                  (shop["id"],)).fetchone()[0]
            # v2.3：熔断同时看质量构成（high+medium 有效报价数），无关商品撑不了数
            prev_q = conn.execute(
                "SELECT COUNT(*) FROM offers WHERE shop_id=? AND confidence IN ('high','medium')",
                (shop["id"],)).fetchone()[0]
            new_q = sum(1 for o in offers if o.get("confidence") in ("high", "medium"))
            if should_keep_old(prev_n, len(offers), prev_q, new_q):
                reason = "empty_result" if not offers else f"suspicious_drop {prev_n}->{len(offers)} q{prev_q}->{new_q}"
                log_crawl(conn, shop["id"], shop["platform"], False, 0, reason)
                conn.commit()
                print(f"[keep] {shop['name']}: 本轮有效 {len(offers)} 条（上轮 {prev_n}，有效报价 {prev_q}->{new_q}），{reason}，保留旧数据")
                continue
            # T6：有 detail 接口的平台顺手采信誉字段（销量/入驻/保证金/认证）
            if hasattr(adapter, "fetch_shop_meta"):
                meta = adapter.fetch_shop_meta(shop) or {}
                if meta:
                    shop = {**shop, **{k: v for k, v in meta.items() if v is not None}}
                # v2.3：接口没给真实店名时，种子名不许盖掉库里已有的真实店名
                # （v2.2 复审 P2：upsert 的空值保护挡不住种子里的非空占位名走合并链覆盖）
                # v2.4：fetch_shop_meta 返回空字典 {} 时同样要保护——v2.3 的判断在
                # if meta: 之内，接口异常返回 {} 就整段跳过（ChatGPT v2.3 复审 P2 复现）。
                if not meta.get("name"):
                    old_name = conn.execute("SELECT name FROM shops WHERE id=?",
                                            (shop["id"],)).fetchone()
                    if old_name and old_name[0]:
                        shop = {**shop, "name": old_name[0]}
            upsert_shop(conn, shop)
            replace_offers(conn, shop["id"], offers)
            log_crawl(conn, shop["id"], shop["platform"], True, len(offers))
            conn.commit()
            print(f"[ok] {shop['name']} ({shop['platform']}): 抓到 {len(raw)} 条，入库 {len(offers)} 条")
        except Exception as e:
            # v2.1：失败必须先回滚本店未提交的删除/插入，再单独记失败日志。
            # 旧实现 except 里直接 commit，会把已执行的 DELETE 落盘（审核故障注入复现数据丢失）。
            conn.rollback()
            log_crawl(conn, shop["id"], shop["platform"], False, 0, f"{type(e).__name__}: {e}")
            conn.commit()
            print(f"[fail] {shop['name']}: {type(e).__name__}: {e}（已回滚，保留旧数据，继续下一家）")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="用模拟数据跑通全链路，不发网络请求")
    ap.add_argument("--once", action="store_true", help="按 shops.json 真实抓一轮")
    ap.add_argument("--interval", type=int, default=0, help="常驻模式：每 N 秒一轮，如 3600")
    ap.add_argument("--limit", type=int, default=None, help="只抓前 N 家店（单店试跑调适配器用）")
    ap.add_argument("--source", default="shops.json", help="店铺名单文件，如 shops_full.json（discover.py 生成）")
    ap.add_argument("--platform", default=None, help="只抓某平台，如 shopapi_16688")
    args = ap.parse_args()
    conn = connect()
    if args.demo:
        run_demo(conn)
    elif args.interval:
        while True:
            print(f"--- 新一轮 {time.strftime('%Y-%m-%d %H:%M:%S')} ---")
            run_real(conn, args.limit, args.source, args.platform)
            time.sleep(args.interval)
    else:
        run_real(conn, args.limit, args.source, args.platform)
    # 每轮结束打印比价摘要，方便在终端直接验收
    from storage import lowest_prices
    print("\n== 当前最低价（有货/标准商品） ==")
    for r in lowest_prices(conn):
        low = f"¥{r['lowest']:.2f}" if r["lowest"] is not None else "—（无高置信）"
        ref = f" · 参考最低 ¥{r['lowest_ref']:.2f}（待复核）" if r["lowest_ref"] is not None else ""
        print(f"{r['category']:8} {r['product_name']:16} 最低 {low}{ref} · {r['channels']} 家店 · 高置信 {r['offers']} 条")

if __name__ == "__main__":
    main()
