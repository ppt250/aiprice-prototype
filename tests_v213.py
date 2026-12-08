#!/usr/bin/env python3
"""v2.13 回归：价格纠错弹层的「可见性」四个状态。

为什么单独建这个文件：v2.12 的 tests_v212.py 第 49-51 行只断言了
「class 里有 rp-hide」和「样式表里有 .rp-hide{display:none}」——
**验证的是代码的意图，不是浏览器的结果**。结果 CSS 特异性冲突
（#rp-layer 的 display:flex 压过 .rp-hide 的 display:none）让隐藏态
完全不可达，弹层一进页面就盖住首页、点取消关不掉，直接阻塞线上使用。

本文件补上两类断言：
A. 特异性守卫——把「隐藏规则必须压过显示规则」写成可计算的断言，
   而不是再写一遍「字符串存在吗」；
B. 可见性模型——用一个最小 CSS 特异性求解器，对 #rp-layer 的最终
   display 值算出 none/flex，覆盖初始 / 打开 / 取消 / 遮罩 四种状态。
"""
import os, sys, tempfile, re, shutil, json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# 临时库副本，绝不碰发布库
_tmp = tempfile.mkdtemp()
shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "real.db"),
            os.path.join(_tmp, "t.db"))
os.environ["PRICE_DB"] = os.path.join(_tmp, "t.db")

PASS, FAIL = [], []
def t(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" | {extra}" if extra and not cond else ""))

import server

# v2.14：产品数随 Grok 分档变化，改为与发布统计对齐，不再硬编码 7。
_PD = json.loads(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "publish_data.json"), encoding="utf-8").read())
NPROD = len(_PD["products"])
TOT = _PD["totals"]
_N_URL = sum(1 for x in _PD["products"] if x.get("verified_url"))

CSS = server.CSS

# ---------- 0. 抽出 #rp-layer 的候选规则 ----------
def _rules(css):
    """返回 [(selector, body), ...]，忽略 @media 嵌套（本项目弹层样式不在媒体查询里）。
    先剥掉注释：注释里常带空格和选择器名，不剥离会被当成选择器的一部分。"""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out = []
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        sel, body = m.group(1).strip(), m.group(2)
        if sel.startswith("@") or not sel:
            continue
        out.append((sel, body))
    return out

RULES = _rules(CSS)

def _spec(sel):
    """CSS 特异性 (a,b,c)：a=ID 数, b=类/属性/伪类数, c=元素数。只处理本项目用到的选择器形态。"""
    a = len(re.findall(r"#[\w-]+", sel))
    b = len(re.findall(r"\.[\w-]+", sel)) + len(re.findall(r"\[[^\]]+\]", sel))
    b += len(re.findall(r":(?!:)[\w-]+", sel))
    stripped = re.sub(r"#[\w-]+|\.[\w-]+|\[[^\]]+\]|::?[\w-]+(\([^)]*\))?", " ", sel)
    c = len([x for x in stripped.split() if re.match(r"^[a-zA-Z][\w-]*$", x)])
    return (a, b, c)

def _matches(sel, classes):
    """判断单个选择器是否命中「元素 id=rp-layer、class 集合=classes」。
    只支持 #id / .class / #id.class 形式，够本项目用。"""
    s = sel.strip()
    if " " in s or ">" in s or "," in s:
        return False
    ids = re.findall(r"#([\w-]+)", s)
    cls = re.findall(r"\.([\w-]+)", s)
    if ids and ids != ["rp-layer"]:
        return False
    return all(c in classes for c in cls)

def final_display(classes):
    """按特异性 + 出现顺序求 #rp-layer 的最终 display 值。"""
    best = None  # (spec, order, value)
    for order, (sel, body) in enumerate(RULES):
        if not _matches(sel, classes):
            continue
        m = re.search(r"(?:^|;)\s*display\s*:\s*([^;]+)", body)
        if not m:
            continue
        cand = (_spec(sel), order, m.group(1).strip().lower())
        if best is None or cand[:2] > best[:2]:
            best = cand
    return best[2] if best else None

# ---------- 1. 四种可见性状态（核心） ----------
t("状态①：初始（class=rp-hide）弹层不可见",
  final_display({"rp-hide"}) == "none", f"实际 display={final_display({'rp-hide'})}")
t("状态②：打开（class 被清空）弹层可见",
  final_display(set()) == "flex", f"实际 display={final_display(set())}")
# close() 做的事就是 l.className = "rp-hide"，与状态①等价
t("状态③：点取消后（class 回到 rp-hide）弹层不可见",
  final_display({"rp-hide"}) == "none", f"实际 display={final_display({'rp-hide'})}")
# 点遮罩关闭同样走 close()
t("状态④：点遮罩后（class 回到 rp-hide）弹层不可见",
  final_display({"rp-hide"}) == "none")
# 提交成功后 setTimeout(close,1200) 也是同一个 close()
t("状态⑤：提交成功后自动关闭（同 close 路径）不可见",
  final_display({"rp-hide"}) == "none")

# ---------- 2. 特异性守卫（防止改回 .rp-hide 又静默复发） ----------
hide_rules = [(s, b) for s, b in RULES if re.search(r"display\s*:\s*none", b) and _matches(s, {"rp-hide"})]
show_rules = [(s, b) for s, b in RULES if re.search(r"display\s*:\s*flex", b) and _matches(s, {"rp-hide"})]
t("存在命中隐藏态的 display:none 规则", len(hide_rules) > 0)
max_hide = max((_spec(s) for s, _ in hide_rules), default=(0, 0, 0))
max_show = max((_spec(s) for s, _ in show_rules), default=(0, 0, 0))
t("隐藏规则的 CSS 特异性严格高于显示规则",
  max_hide > max_show, f"hide={max_hide} show={max_show}")
t("存在 ID+类 形式的隐藏规则 #rp-layer.rp-hide",
  any("rp-layer" in s and "rp-hide" in s for s, _ in hide_rules),
  str([s for s, _ in hide_rules]))
# 反向护栏：只写 .rp-hide 而不写 #rp-layer.rp-hide 必须报错
t("样式表里不存在「只有 .rp-hide 而 #rp-layer 带 display」的失效组合",
  max_hide > max_show)

# ---------- 3. 结构未变（不改动 v2.12 已有能力） ----------
t("弹层 DOM 仍不含 <tr>（不污染 check 逐格核对）",
  "<tr" not in server.CLOUD_JS.split("<script")[0])
t("弹层 DOM 仍不含 <td>", "<td" not in server.CLOUD_JS.split("<script")[0])
t("弹层初始标签仍带 class=\"rp-hide\"",
  'id="rp-layer" class="rp-hide"' in server.CLOUD_JS)
t("close() 仍通过设置 rp-hide 关闭（未被改成其它机制）",
  'className = "rp-hide"' in server.CLOUD_JS)
t("open() 仍通过清空 className 显示",
  'q("rp-layer").className = ""' in server.CLOUD_JS)
t("取消按钮仍绑定 close", 'cb.addEventListener("click", close)' in server.CLOUD_JS)
t("点遮罩仍绑定 close", "ev.target === l" in server.CLOUD_JS)
t("提交成功仍会自动关闭", "setTimeout(close, 1200)" in server.CLOUD_JS)

# ---------- 4. 页面与数据未受影响 ----------
home = server.home({}).decode("utf-8")
t("首页数据行数与产品数一致", len([r for r in re.findall(r"<tr>(.*?)</tr>", home, re.S) if "<td" in r]) == NPROD)
t("去商家购买按钮数 == 有直达链接的产品数", home.count("去商家购买") == _N_URL, f"{home.count('去商家购买')} vs {_N_URL}")
t("价格不对？入口数与产品数一致", home.count("价格不对？") == NPROD)
t("首页总量与发布统计一致",
  f"{TOT['shops']} 家店铺" in home and f"{TOT['offers']} 条报价" in home,
  f"期望 {TOT['shops']}/{TOT['offers']}")

# ---------- 5. CDN 不阻塞交互（同批发现的第三个坑） ----------
# 实踩：CDN script 放在 inline 脚本之前且无 async，浏览器阻塞解析等它下载；
# 国内访问 jsdelivr 慢 → inline 脚本迟迟不执行 → 点击监听器没注册 → 「点了没反应」。
# v2.14：CDN 依赖已彻底删除（提交改走本站 /api/report），
# 所以这里反过来断言"页面不含任何外链脚本"，比原来更强。
t("页面不含任何外部脚本（零 CDN 依赖）",
  "cdn.jsdelivr" not in server.CLOUD_JS and "<script src=" not in server.CLOUD_JS)
t("提交走同源 /api/report", 'fetch("/api/report"' in server.CLOUD_JS)
t("暴露交互就绪哨兵 window.__rpReady（供自动化等待）",
  "window.__rpReady = 1" in server.CLOUD_JS)

# ---------- 6. 空库守卫（同批发现的第二个坑） ----------
# 实踩：未设 PRICE_DB 时 storage 默认新建空 data/prices.db，build_stats 得到全零，
# 而 --check 是"用同一份数据渲的页面"比"同一份统计"，空对空照样判一致。
import publish

def _expect_exit(fn, *a):
    try:
        fn(*a)
        return None
    except SystemExit as e:
        return e.code

t("空库守卫：shops=0 时拒绝生成（退出码 1）",
  _expect_exit(publish._guard_empty_source, {"totals": {"shops": 0, "offers": 0}}) == 1)
t("空库守卫：offers=0 时拒绝生成",
  _expect_exit(publish._guard_empty_source, {"totals": {"shops": 133, "offers": 0}}) == 1)
t("空库守卫：正常数据放行",
  _expect_exit(publish._guard_empty_source, {"totals": {"shops": 133, "offers": 5363}}) is None)

md_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "publish_data.json")
if os.path.exists(md_path):
    _pd = json.loads(open(md_path, encoding="utf-8").read())
    # v2.15.1：版本号改成比对 publish.VERSION（单一来源），不再每版改这行硬编码
    import publish as _pub
    t(f"publish_data 数据版本为 {_pub.VERSION}", _pd.get("version") == _pub.VERSION,
      str(_pd.get("version")))
    t("publish_data 总量非零（防空对空假通过）",
      _pd["totals"]["shops"] > 0 and _pd["totals"]["offers"] > 0, str(_pd["totals"]))

print(f"\n== {len(PASS)}/{len(PASS)+len(FAIL)} 通过 ==")
sys.exit(1 if FAIL else 0)