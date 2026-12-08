#!/usr/bin/env python3
"""v2.17 回归：UI/UX 重做后的设计不变量。

这一版把前台样式整体重写（theme.py 单一来源 + 全站模板重排），目标是
「像 Linear 官网 / 苹果备忘录那样干净」。设计目标如果没有断言，下一版就会
慢慢长回原样——所以这里把「干净」拆成可测的几条：

1. 样式表契约：单一来源、媒体查询永远在最后、不写会触发发布核对误判的隐藏规则。
2. 结构不变量：每页一个 h1、一层 main、零内联样式、表格都有 thead。
3. 文案预算：首页不许再有标语段，说明文字只在 /about 且一段不超过一屏。
4. 旧闸门不动：publish.check 逐格核对仍全过，规格台账格式仍与期望全等。

红线不变：不改最低价口径、不加返佣、不做站内交易、不动 data/real.db。
"""
import os
import re
import shutil
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
_ROOT = os.path.dirname(os.path.abspath(__file__))
_tmp = tempfile.mkdtemp()
_DB = os.path.join(_tmp, "t.db")
shutil.copy(os.path.join(_ROOT, "data", "real.db"), _DB)
os.environ["PRICE_DB"] = _DB

PASS, FAIL = [], []


def t(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" | {extra}" if extra and not cond else ""))


import server   # noqa: E402
import theme    # noqa: E402
import publish  # noqa: E402

conn = sqlite3.connect(_DB)
CSS = theme.build()
INNER = CSS[len("<style>"):-len("</style>")]

# v2.17：库副本 + 由它现算的快照。理由同 tests_v216——采集器在更新 data/real.db，
# 读仓库里的 publish_data.json 会让断言随快照变旧而随机变红。
import json      # noqa: E402
_SNAP = os.path.join(_tmp, "snap.json")
_stats = publish.build_stats(sqlite3.connect(_DB))
open(_SNAP, "w", encoding="utf-8").write(json.dumps(_stats, ensure_ascii=False))
os.environ["PUBLISH_STATS"] = _SNAP

home_html = server.home({}).decode("utf-8")
about_html = server.about().decode("utf-8")
market_html = server.market({}).decode("utf-8")
cat_slug = conn.execute(
    "SELECT product_slug FROM offers WHERE confidence='high' GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 1"
).fetchone()[0]
cat_html = server.category(cat_slug).decode("utf-8")
shop_id = conn.execute("SELECT id FROM shops LIMIT 1").fetchone()[0]
shop_html = server.shop(shop_id).decode("utf-8")
PAGES = {"首页": home_html, "全部报价": market_html, "产品页": cat_html,
         "店铺页": shop_html, "数据口径": about_html}


# ==================== 1. 样式表契约 ====================
print("\n=== 1. 样式表契约 ===")
t("build() 产出单个 <style> 块", CSS.startswith("<style>") and CSS.endswith("</style>")
  and CSS.count("<style>") == 1)
t("花括号配平", INNER.count("{") == INNER.count("}"),
  f"{{={INNER.count('{')} }}={INNER.count('}')}")
# v2.16 实踩：媒体查询写在基础规则前面，被同特异性的后置规则压掉，线上搜索按钮消失。
t("媒体查询块排在所有基础规则之后",
  INNER.rindex("@media") > INNER.index("footer.ft{"),
  f"@media@{INNER.rindex('@media')} vs footer@{INNER.index('footer.ft{')}")
t("断点只有 640px 一处", INNER.count("@media") == 1 and "max-width:640px" in INNER,
  str(INNER.count("@media")))

# 防作弊闸门：publish 的可见性解析会把「简单选择器 + 隐藏三件套」登记成隐藏，
# 被登记的元素文字在核对里等于不存在。所以不许出现 th{display:none} 这类写法。
HIDE = re.compile(r"(display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?!\.))", re.I)
SIMPLE = re.compile(r"^(\.?[\w-]+|#[\w-]+)$")
# 先剥注释：注释里的「(1,0,0)」按逗号切开会变成 0/1/1 三个假选择器。
INNER_NO_COMMENT = re.sub(r"/\*.*?\*/", "", INNER, flags=re.S)
bad = []
for sel, decl in re.findall(r"([^{}]+)\{([^{}]*)\}", INNER_NO_COMMENT):
    if not HIDE.search(decl):
        continue
    for one in sel.split(","):
        one = one.strip()
        if SIMPLE.match(one) and one not in (".rp-hide",):
            bad.append(one)
t("没有对简单选择器写隐藏规则（弹层 .rp-hide 除外）", not bad, str(bad[:4]))
t("弹层仍靠 #rp-layer.rp-hide 生效（特异性守卫）",
  "#rp-layer.rp-hide{display:none}" in INNER)
# 手机端 e2e 的三个选择器契约，改名等于废掉那条实测
for sel in (".tbl", ".market", "form.s"):
    t(f"选择器契约仍在：{sel}", sel in INNER)
t("颜色只在 :root 定义一次", INNER.count("--ink:") == 1)
t("正文颜色走 token", "color:var(--ink)" in INNER and "color:#222" not in INNER)


# ==================== 2. 结构不变量 ====================
print("\n=== 2. 结构不变量 ===")
for name, h in PAGES.items():
    t(f"{name}：恰好一个 <h1>", len(re.findall(r"<h1[^>]*>", h)) == 1,
      str(re.findall(r"<h1[^>]*>", h)))
    t(f"{name}：有 main.wrap 且只有一层",
      h.count('<main class="wrap">') == 1 and h.count("<main") == 1)
    t(f"{name}：有 header.top 与 footer.ft",
      "<header class='top'>" in h and '<footer class="ft">' in h)
    t(f"{name}：没有内联 style 属性", " style='" not in h and ' style="' not in h,
      str(re.findall(r"style=['\"][^'\"]*['\"]", h)[:2]))
    # 每个 <table> 都要有 thead：没有 thead 的表在窄屏堆叠后读不出列义
    tables = re.findall(r"<table[^>]*>", h)
    t(f"{name}：所有表都有 thead", len(re.findall(r"<thead>", h)) == len(tables),
      f"table={len(tables)} thead={len(re.findall('<thead>', h))}")

# 「砍掉标语」的可测形式：首页正文里不允许出现 .meta 之外的段落
home_body = home_html.split('<main class="wrap">')[1].split("</main>")[0]
ps = re.findall(r"<p[^>]*>", home_body)
t("首页正文只有 meta 行一种段落",
  all("class='meta'" in x for x in ps), str(ps))
t("首页没有 lead / chips / muted 等旧类名",
  not re.search(r"class=['\"](lead|chips|muted|tag|low|h1)['\"]", home_body))
t("全站没有旧类名 lead/chips/mbar/pg 之外的遗留",
  all(k not in INNER for k in (".lead", ".chips", ".mbar", ".tag{", ".tag.", ".low{")))


# ==================== 3. 文案预算 ====================
print("\n=== 3. 文案预算 ===")
def visible(h):
    return [x for x in publish._visible_lines(h) if x]

home_lines = visible(home_html)
home_chars = sum(len(x) for x in home_lines)
# 4.9 万条数据压成 10 行产品 + 19 行规格台账，正文总量必须有上限，
# 否则「提示文字」会以别的名义长回来。
t("首页可见文本 ≤ 2200 字", home_chars <= 2200, f"{home_chars} 字")
about_prose = re.findall(r"<p class='prose'>(.*?)</p>", about_html, re.S)
t("数据口径页段落都是 .prose", len(about_prose) >= 4, str(len(about_prose)))
longest = max((len(re.sub(r"<[^>]+>", "", p)) for p in about_prose), default=0)
t("每段说明 ≤ 140 字（一屏能读完）", longest <= 140, f"最长 {longest} 字")
t("没有营销感叹句", not any(x.endswith("！") for x in visible(home_html)))


# ==================== 4. 旧闸门与旧契约 ====================
print("\n=== 4. 闸门与契约 ===")
# _stats 已在文件头由库副本现算（页面与核对期望同源），这里不再读仓库里的快照文件
fails = publish.check(_stats, home_html, about_html)
t("publish.check(home, about) 无不一致", fails == [], str(fails[:3]))

# 规格台账：文本必须与 check 的期望串全等（span 拆得再细，拼起来不能多一个空格）
want = {f"{p['product']}｜{g['spec']}：最低 ¥{g['lowest']:.2f}"
        f"（{g['offers']} 条报价 / {g['channels']} 家店）"
        for p in _stats["products"] for g in p.get("spec_groups", [])}
got = [ln for ln in home_lines if "｜" in ln and "：最低 ¥" in ln]
t(f"规格台账 {len(got)} 行，与统计全等", set(got) == want and len(got) == len(want),
  f"got={len(got)} want={len(want)}")
# 每行价格都是可点的外链（有合法 url 时）——台账不只是读，还要能去
t("规格台账的价格带原商品页链接", home_html.count("<a href='https://") >= len(want))

# 首页产品行 7 个单元格：6 个数字位 + 1 个操作位
rows = [r for r in re.findall(r"<tr>(.*?)</tr>", home_html, re.S) if "<td" in r]
t("首页产品行数 = 统计产品数", len(rows) == len(_stats["products"]), str(len(rows)))
t("每行 7 个 td", all(len(re.findall(r"<td", r)) == 7 for r in rows))

# 产品名即入口（旧版另有「查看」链接，同一行两个入口）
t("产品名是站内链接", all(re.search(r"<td><a href='/market/category/", r) for r in rows))
t("操作列不再重复「查看」", ">查看<" not in home_html)
# 待复核参考价与正式价同形不同权重：不靠颜色区分
t("参考价退后一级（.p.ref）", "class='p ref'" in home_html and ".p.ref{" in INNER)
# 缺货不改文字，只换点色（配 .dot.off）。产品页必然同时有有货与缺货两种行。
t("报价表状态用点 + 词",
  "class='dot'></span>有货" in market_html
  and "class='dot off'></span>缺货" in cat_html,
  f"market 有货={'class=\'dot\'></span>有货' in market_html}")


# ==================== 5. Python 3.11 兼容 ====================
print("\n=== 5. 沙箱兼容 ===")
import ast  # noqa: E402
for _f in ("server.py", "theme.py", "classifier.py", "publish.py", "storage.py", "main.py"):
    _p = os.path.join(_ROOT, _f)
    try:
        ast.parse(open(_p, encoding="utf-8").read(), feature_version=(3, 11))
        t(f"{_f} 通过 Python 3.11 语法解析", True)
    except SyntaxError as _e:
        t(f"{_f} 通过 Python 3.11 语法解析", False, f"第 {_e.lineno} 行：{_e.msg}")

print(f"\n===== {len(PASS)}/{len(PASS) + len(FAIL)} 通过 =====")
if FAIL:
    print("失败项：")
    for f in FAIL:
        print("  - " + f)
sys.exit(1 if FAIL else 0)
