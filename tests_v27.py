#!/usr/bin/env python3
"""v2.7 回归测试：复现 ChatGPT v2.6 验收新构造的 2 个发布检查误通过（只动 publish.py）。
A) 当前统计缺失（改成「已核实统计暂缺」）、历史记录里的正确值独自满足出现值核对；
B) <body> 后前置正确总量、真统计头改错——首现值被 decoy 抢占。
修法（其建议的区域锚定，不改模板）：总量块=含「历史快照」的可见行、置信块=
同一行齐备三档带数字的可见行，两种块全页恰好一个，指标只在块内提取、每项
恰好一次且全等；块外同名数字不参与核对。夹具与 v25/v26 同口径。"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

if not os.environ.get("PRICE_DB"):
    import tempfile as _tf
    from pathlib import Path as _PP
    os.environ["PRICE_DB"] = str(_PP(_tf.mkdtemp(prefix="aip-test-")) / "test.db")

PASS, FAIL = [], []
def t(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" | {extra}" if extra and not cond else ""))

import publish

stats = {
    "totals": {"shops": 133, "offers": 5363, "snapshots": 2242, "seed_shops": 1313},
    "confidence": {"high": 488, "medium": 426, "low": 4449},
    "rep_filled_shops": 31,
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
HEAD = ("<p>133 家店铺 · 5363 条报价 · 历史快照 2242 条 · 已核实 488 · 待复核 426 · "
        "已排除 4449 · 商家信誉已填充 31 家 · 种子店铺 1313 家</p>"
        "<p>链动小铺 ldxp：已接入 0 家</p><p>云猫寄售 shopapi_catfk：已接入 0 家</p>")
GOOD = f"<html><body>{HEAD}<table>{ROW}</table>{GROUP}</body></html>"

t("正常页面 check 通过", publish.check(stats, GOOD) == [], str(publish.check(stats, GOOD))[:200])

# 案例 A：当前统计缺失、历史文字替代（ChatGPT 原构造）
case_a = GOOD.replace("已核实 488", "已核实统计暂缺").replace(
    "</body>", "<p>历史记录：已核实 488</p></body>")
t("案例 A：统计缺失+历史正确值替代被拦", publish.check(stats, case_a) != [])
# 案例 B：前置正确总量、真统计头改错（ChatGPT 原构造）
case_b = GOOD.replace("<body>", "<body><p>页面索引：133 家店铺；5363 条报价</p>", 1).replace(
    "133 家店铺 · 5363 条报价", "999 家店铺 · 999 条报价", 1)
t("案例 B：前置 decoy+真总量改错被拦", publish.check(stats, case_b) != [])
# 变体：整块复制 decoy（总量块/置信块各多出一份）——锚定块不唯一
dup_totals = GOOD.replace("</body>",
    "<p>133 家店铺 · 5363 条报价 · 历史快照 2242 条</p></body>")
t("变体：总量块被整块复制被拦（锚定不唯一）", publish.check(stats, dup_totals) != [])
dup_conf = GOOD.replace("已核实 488", "已核实 999").replace(
    "</body>", "<p>已核实 488 · 待复核 426 · 已排除 4449</p></body>")
t("变体：置信块改错+整块 decoy 被拦", publish.check(stats, dup_conf) != [])
# 反向：块外同名数字不干扰（历史记录/说明与统计块并存）
t("反向：页尾历史记录同值并存不误杀", publish.check(
    stats, GOOD.replace("</body>", "<p>历史记录：已核实 488</p></body>")) == [])
t("反向：页首索引行（无快照锚）不误杀", publish.check(
    stats, GOOD.replace("<body>", "<body><p>页面索引：133 家店铺；5363 条报价</p>", 1)) == [])

print(f"\n== {len(PASS)}/{len(PASS)+len(FAIL)} 通过 ==")
sys.exit(1 if FAIL else 0)
