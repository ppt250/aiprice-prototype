#!/usr/bin/env python3
"""v2.6 回归测试：复现 ChatGPT v2.5 终审新发现的 3 个发布检查误通过（只动 publish.py）。
1) CSS `opacity:0 !important` 绕过声明解析（旧正则要求零值后紧跟分号/结尾）；
2) 488.9 冒充 488（数字边界没排除小数点）；
3) 当前统计写错、页内别处正确数字替它满足全页存在性核对（decoy）。
修法：声明解析前剥 !important；全局口径改「标签锚定出现值」核对（唯一语境
处处相等、复现型指标首现值等于总量、数字 token 整体抓取）。夹具与 v25 同口径。"""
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

# 1) !important 三种形态
css_imp = (f"<html><head><style>.gone {{ opacity:0 !important }}</style></head>"
           f"<body>{HEAD}<table class=\"gone\">{ROW}</table>{GROUP}</body></html>")
t("样式表 opacity:0 !important 隐藏整表被拦", publish.check(stats, css_imp) != [])
css_imp2 = (f"<html><head><style>.gone {{ display:none !important }}</style></head>"
            f"<body>{HEAD}<table class=\"gone\">{ROW}</table>{GROUP}</body></html>")
t("样式表 display:none !important 隐藏整表被拦", publish.check(stats, css_imp2) != [])
t("inline opacity:0!important 隐藏整表被拦",
  publish.check(stats, GOOD.replace("<table>", '<table style="opacity:0!important">', 1)) != [])

# 2) 小数冒充（ChatGPT 验收案例）
t("488.9 冒充已核实 488 被拦",
  publish.check(stats, GOOD.replace("已核实 488", "已核实 488.9")) != [])
t("5363.5 冒充报价数被拦",
  publish.check(stats, GOOD.replace("5363 条报价", "5363.5 条报价")) != [])

# 3) decoy 替代（ChatGPT 验收案例）
decoy = GOOD.replace("已核实 488", "已核实 999").replace(
    "</body>", "<p>历史记录：已核实 488</p></body>")
t("当前统计 999 + 历史说明 488 的 decoy 被拦", publish.check(stats, decoy) != [])
t("店铺总量首现写错被拦（首现值规则）",
  publish.check(stats, GOOD.replace("133 家店铺", "132 家店铺", 1)) != [])

# 反向：合法复现不误杀（规格行多值、说明里同值复述）
t("规格行多值复现不误杀", publish.check(
    stats, GOOD.replace("</body>", "<p>某组（9 条报价 / 2 家店铺）</p></body>")) == [])
t("说明里同值复述不误杀", publish.check(
    stats, GOOD.replace("</body>", "<p>口径说明：已核实 488 条为正式价样本。</p></body>")) == [])

print(f"\n== {len(PASS)}/{len(PASS)+len(FAIL)} 通过 ==")
sys.exit(1 if FAIL else 0)
