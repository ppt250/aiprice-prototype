#!/usr/bin/env python3
"""v2.5 回归测试：复现 ChatGPT v2.4 终审的 2 个发布检查绕过 + Gemini 低危边角。
在原型目录副本里运行（PRICE_DB 指向临时库）：
  cp -r aiprice-prototype /tmp/aip25 && cd /tmp/aip25 && PRICE_DB=/tmp/aip25/t.db python3 tests_v25.py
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

# 1) ChatGPT 复现 A：整张商品表被样式表 class 隐藏
css_hide = (f"<html><head><style>.gone {{ display:none }}</style></head>"
            f"<body>{HEAD}<table class=\"gone\">{ROW}</table>{GROUP}</body></html>")
t("样式表 class 隐藏整表被拦（复现 A）", publish.check(stats, css_hide) != [])
css_hide_id = (f"<html><head><style>#tbl {{ visibility:hidden }}</style></head>"
               f"<body>{HEAD}<table id=\"tbl\">{ROW}</table>{GROUP}</body></html>")
t("样式表 id 选择器隐藏整表被拦", publish.check(stats, css_hide_id) != [])
css_ok = (f"<html><head><style>.red {{ color:red }} .gone {{ font-weight:bold }}</style></head>"
          f"<body>{HEAD}<table class=\"gone\">{ROW}</table>{GROUP}</body></html>")
t("样式表非隐藏声明不误杀", publish.check(stats, css_ok) == [],
  str(publish.check(stats, css_ok))[:200])

# 2) ChatGPT 复现 B：全局置信度数字子串绕过（488→4880 等）
bad_num = GOOD.replace("已核实 488", "已核实 4880").replace(
    "待复核 426", "待复核 4260").replace("已排除 4449", "已排除 44490")
t("全局数字 4880/4260/44490 子串绕过被拦（复现 B）", publish.check(stats, bad_num) != [])
bad_offers = GOOD.replace("5363 条报价", "53630 条报价")
t("全局报价数 53630 子串绕过被拦", publish.check(stats, bad_offers) != [])

# 3) Gemini 低危边角：opacity:.0 变体
op = GOOD.replace("¥9.00 卡密·季付",
                  '<span style="opacity:.0">¥9.00</span>¥999.00 卡密·季付', 1)
t("opacity:.0 藏正确价被拦", publish.check(stats, op) != [])

# 4) template 内容不算渲染：正确行只放 template 里
tpl = f"<html><body>{HEAD}<template><table>{ROW}</table></template>{GROUP}</body></html>"
t("正确行只放 <template> 被拦", publish.check(stats, tpl) != [])

print(f"\n== {len(PASS)}/{len(PASS)+len(FAIL)} 通过 ==")
sys.exit(1 if FAIL else 0)
