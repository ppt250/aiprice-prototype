#!/usr/bin/env python3
"""用当前分类器重算存量报价的归类与置信度。

为什么需要这个脚本：
offers 表里的 product_slug / confidence / delivery 是在**抓取当时**由分类器算好写进去的。
分类器后来修了 bug（v2.14：卡密/成品号/邀请码/车位不再算 high，「接马」补进负向词），
但已经被旧逻辑写进库的记录不会自己变——于是页面上仍然会看到
「Claude成品号Free版 ¥1.79」被当成正品最低价。

用法：
  python tools/reclassify.py            # 只报告会怎么变（dry-run，不写库）
  python tools/reclassify.py --apply    # 真正写库

只改归类相关字段（product_slug / product_name / category / delivery /
is_standard / period / confidence / exclude_reason），**不动 price、url、stock、
时间戳**——那是抓取结果，不是分类结果。

改完必须重跑 publish.py 让页面统计跟上（首页消费的是 publish_data.json）。
"""
from __future__ import annotations
import argparse
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from classifier import classify  # noqa: E402
from storage import DB_PATH  # noqa: E402

FIELDS = ("product_slug", "product_name", "category", "delivery",
          "is_standard", "period", "confidence", "exclude_reason")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真正写库（默认只报告）")
    ap.add_argument("--db", default=str(DB_PATH), help="数据库路径")
    args = ap.parse_args()

    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT id, raw_name, product_slug, product_name, category, delivery, "
        "       is_standard, period, confidence, exclude_reason, price FROM offers").fetchall()
    print(f"库: {args.db}")
    print(f"待检查报价: {len(rows)} 条\n")

    changes = []
    conf_matrix = {}
    slug_changes = []
    for r in rows:
        c = classify(r["raw_name"] or "")
        new = {
            "product_slug": c.product_slug, "product_name": c.product_name,
            "category": c.category, "delivery": c.delivery,
            "is_standard": 1 if c.is_standard else 0, "period": c.period or "",
            "confidence": c.confidence, "exclude_reason": c.exclude_reason or "",
        }
        old = {k: r[k] for k in FIELDS}
        # 归一化对比（库里 is_standard 是 0/1，period 可能是 None）
        norm = lambda d: {k: ("" if d[k] is None else d[k]) for k in FIELDS}  # noqa: E731
        if norm(old) != norm(new):
            changes.append((r["id"], r["raw_name"], old, new, r["price"]))
            key = (old["confidence"], new["confidence"])
            conf_matrix[key] = conf_matrix.get(key, 0) + 1
            if old["product_slug"] != new["product_slug"]:
                slug_changes.append((r["raw_name"], old["product_slug"], new["product_slug"], r["price"]))

    print("=== 置信度变化矩阵（旧 → 新 : 条数）===")
    for (a, b), n in sorted(conf_matrix.items(), key=lambda x: -x[1]):
        print(f"  {a:<7} → {b:<7} : {n:>5}")
    if not conf_matrix:
        print("  （无变化）")

    downgraded = sum(n for (a, b), n in conf_matrix.items() if a == "high" and b != "high")
    upgraded = sum(n for (a, b), n in conf_matrix.items() if a != "high" and b == "high")
    print(f"\n需更新: {len(changes)} 条   high→非high: {downgraded}   →high: {upgraded}")

    if slug_changes:
        print(f"\n=== 产品归类有变化的（前 10，共 {len(slug_changes)}）===")
        for name, a, b, price in slug_changes[:10]:
            print(f"  {a:<13} → {b:<13} ¥{price:>8.2f} | {name[:44]}")

    if downgraded:
        print(f"\n=== 被降级的价格最低 10 条（这些原本在充当“最低价”）===")
        lows = [(p, n, o["confidence"], nw["confidence"])
                for _, n, o, nw, p in changes
                if o["confidence"] == "high" and nw["confidence"] != "high"]
        for price, name, oc, nc in sorted(lows)[:10]:
            print(f"  ¥{price:>9.2f} {oc}→{nc} | {name[:52]}")

    if not args.apply:
        print("\n（dry-run，未写库。确认无误后加 --apply）")
        return 0

    with conn:
        for oid, _name, _old, new, _price in changes:
            conn.execute(
                "UPDATE offers SET product_slug=?, product_name=?, category=?, delivery=?, "
                "is_standard=?, period=?, confidence=?, exclude_reason=? WHERE id=?",
                (new["product_slug"], new["product_name"], new["category"], new["delivery"],
                 new["is_standard"], new["period"], new["confidence"], new["exclude_reason"], oid))
    print(f"\n已写库 {len(changes)} 条。记得重跑 publish.py：")
    print(f'  PRICE_DB="{ROOT / "data" / "real.db"}" python publish.py --check')
    return 0


if __name__ == "__main__":
    sys.exit(main())
