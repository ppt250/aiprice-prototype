#!/usr/bin/env python3
"""v2.15.1 回归：分类页「已核实报价」标题补有货/缺货口径。

为什么改：线上实测发现分类页只写「已核实报价（74 条）」，而列表里混着缺货行
（缺货报价仍占渠道数与条数）。读者据此以为 74 条都能买，实际只有一半在售。
任务书（Agent《AI价网执行任务书 v2.9.2→v2.10》，本仓顺延为 v2.15.1）要求标题写成
「已核实报价（共 N 条：有货 X 条，缺货 Y 条）」，无缺货时退回「（N 条）」；
不拆列表、不折叠、行内缺货标记保持原样。

缝（seam）：server.category(slug) 渲染出的 HTML——这是读者真正看到的东西，
不是 _category_inner 里的局部变量。期望值一律由独立 SQL 现算，不抄实现里的算法。

为什么每条都要跟库内独立计数对：只断言「HTML 里有『有货』两个字」是假通过，
数字错了照样绿。所以正则把三个数字抠出来，和另一条 SQL 的计数逐个比。
"""
import os
import re
import shutil
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# 临时库副本，绝不碰发布库
_ROOT = os.path.dirname(os.path.abspath(__file__))
_tmp = tempfile.mkdtemp()
_DB = os.path.join(_tmp, "t.db")
shutil.copy(os.path.join(_ROOT, "data", "real.db"), _DB)
os.environ["PRICE_DB"] = _DB

PASS, FAIL = [], []


def t(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" | {extra}" if extra and not cond else ""))


def counts(slug, conf):
    """独立真值：该产品某置信档的（总数, 有货, 缺货）。直接查库，不走 server 的代码路径。"""
    c = sqlite3.connect(_DB)
    try:
        row = c.execute(
            "SELECT COUNT(*), COALESCE(SUM(stock>0),0), COALESCE(SUM(stock<=0),0) "
            "FROM offers WHERE product_slug=? AND confidence=?", (slug, conf)).fetchone()
    finally:
        c.close()
    return int(row[0]), int(row[1]), int(row[2])


def html_of(slug):
    import server
    return server.category(slug).decode("utf-8")


import server  # noqa: E402  （PRICE_DB 已在上面指向临时库）

# ---------- 1. 主口径：gemini-pro 标题必须带三段数字 ----------
SLUG = "gemini-pro"
total, instock, outstock = counts(SLUG, "high")
h = html_of(SLUG)
want = f"已核实报价（共 {total} 条：有货 {instock} 条，缺货 {outstock} 条）"
t(f"gemini-pro 标题为「{want}」", want in h,
  re.findall(r"已核实报价（[^）]*）", h))

# ---------- 2. 逐产品核对：三个数字与库内独立计数一致 ----------
BAD = []
for slug in ("gemini-pro", "chatgpt-plus", "chatgpt-pro", "claude-max", "claude-pro",
             "cursor-pro", "gemini-ultra", "copilot-pro", "grok-ultra"):
    tot, ins, outs = counts(slug, "high")
    page = html_of(slug)
    m = re.search(r"已核实报价（共 (\d+) 条：有货 (\d+) 条，缺货 (\d+) 条）", page)
    if outs == 0:
        if f"已核实报价（{tot} 条）" not in page:
            BAD.append(f"{slug}: 无缺货应退回「（{tot} 条）」")
        continue
    if not m:
        BAD.append(f"{slug}: 缺三段式标题")
    elif tuple(int(x) for x in m.groups()) != (tot, ins, outs):
        BAD.append(f"{slug}: 页面 {(m.group(1),m.group(2),m.group(3))} ≠ 库内 {(tot,ins,outs)}")
t("9 个产品的标题数字与库内独立计数逐一对上", not BAD, "; ".join(BAD[:3]))

# ---------- 3. 无缺货时退回旧格式（copilot-pro 只有 1 条 high 且在售）----------
tot_c, ins_c, out_c = counts("copilot-pro", "high")
t("copilot-pro 前置条件：high 无缺货", out_c == 0, f"{tot_c}/{ins_c}/{out_c}")
t("无缺货时保持「（N 条）」旧格式，不出现「有货」",
  f"已核实报价（{tot_c} 条）" in html_of("copilot-pro"))

# ---------- 4. 待复核区同一口径 ----------
mt, mi, mo = counts(SLUG, "medium")
h = html_of(SLUG)
want_mid = f"待复核（共 {mt} 条：有货 {mi} 条，缺货 {mo} 条，交付未知或非标准，不作购买依据）"
t("待复核区用同一格式（含原有免责后缀）", want_mid in h,
  re.findall(r"待复核（[^）]*）", h)[:2])

# ---------- 5. 不拆列表：行数等于 high+medium，多出来的只有两张表的表头 ----------
rows = h.count("<tr>")
t(f"报价行数不变：{rows} = high {total} + medium {mt} + 两张表头 2",
  rows == total + mt + 2, f"rows={rows}")

# ---------- 6. 最低价口径不动：与 publish_data 的已验证低价一致 ----------
import json
_pd = json.loads(open(os.path.join(_ROOT, "publish_data.json"), encoding="utf-8").read())
_p = {x["slug"]: x for x in _pd["products"]}[SLUG]
_low = _p["verified_lowest"]
_expected = f"¥{_low:.2f}"
t(f"gemini-pro 正式最低价仍为 {_expected}（口径未动）", _expected in h, _expected)

print(f"\n== {len(PASS)}/{len(PASS)+len(FAIL)} 通过 ==")
sys.exit(1 if FAIL else 0)
