#!/usr/bin/env python3
"""
统一数据发布机制 v2.1（按 ChatGPT/Gemini 源码审核重做，2026-11-20）。

v2 的问题（审核实测）：server.py 没消费统计文件、--check 只是子串包含、
假页面也能误通过。v2.1 的改法：
- server.py 首页真正消费 publish_data.json（本脚本产物），无文件才回退实时查库；
- 种子数与平台分布每次从 shops_full.json 动态计算，不再硬编码；
- --check 做结构化核对：逐产品定位表格行，核对该行内的正式价/参考价/规格/渠道数，
  并核对置信度分布、信誉填充、种子数与未打通平台声明，缺一不可；
- 检查不过：删除 publish_data.json（前台自动回退实时查库）、退出码 1，阻止带病发布。

用法：
  python3 publish.py           # 生成 publish_data.json + publish_data.md
  python3 publish.py --check   # 生成 + 结构化一致性检查，不过则回滚发布文件
"""
from __future__ import annotations
import json, os, re, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from storage import connect

ROOT = Path(__file__).parent

# v2.15.1：版本号收敛成常量。原先 publish_data.json 里的 version 是硬编码字符串，
# 每次发版要记得改、测试里也只能再硬编码一遍（tests_v213 就写死了 v2.14），
# 两处一旦漏改就会「数据自称旧版本但代码是新的」。现在单一来源，测试比对它。
VERSION = "v2.17"

def seed_info() -> dict:
    """v2.2：种子文件读不到时 total 返回 None（未知），不再伪装成 0——
    v2.1 返回 0 会把统计错误包装成正常发布（两方复审同点）；check 见 None 直接判失败。"""
    try:
        shops = json.loads((ROOT / "shops_full.json").read_text(encoding="utf-8"))["shops"]
    except Exception:
        return {"total": None, "by_platform": {}}
    by: dict[str, int] = {}
    for s in shops:
        by[s["platform"]] = by.get(s["platform"], 0) + 1
    return {"total": len(shops), "by_platform": by}

def build_stats(conn) -> dict:
    from storage import lowest_prices
    seeds = seed_info()
    snap = dict(conn.execute(
        "SELECT product_slug, COUNT(*) FROM offer_snapshots GROUP BY product_slug").fetchall())
    products = [{
        "product": r["product_name"], "category": r["category"], "slug": r["product_slug"],
        "verified_lowest": r["lowest"], "review_lowest": r["lowest_ref"],
        "verified_url": r.get("lowest_url"), "review_url": r.get("lowest_ref_url"),
        "lowest_spec": r.get("lowest_spec", ""), "lowest_ref_spec": r.get("lowest_ref_spec", ""),
        "channels": r["channels"], "verified_offers": r["offers"],
        "review_offers": r["offers_ref"], "snapshots": snap.get(r["product_slug"], 0),
        "spec_groups": r.get("spec_groups", []),
    } for r in lowest_prices(conn)]
    conf = dict(conn.execute(
        "SELECT confidence, COUNT(*) FROM offers GROUP BY confidence").fetchall())
    ss = conn.execute("SELECT platform,last_ok,ok_count,fail_count FROM source_status").fetchall()
    return {
        "generated_at": time.strftime("%Y-%m-%d %H:%M CST"),
        "version": VERSION,
        "totals": {
            "shops": conn.execute("SELECT COUNT(*) FROM shops").fetchone()[0],
            "offers": conn.execute("SELECT COUNT(*) FROM offers").fetchone()[0],
            "snapshots": conn.execute("SELECT COUNT(*) FROM offer_snapshots").fetchone()[0],
            "seed_shops": seeds["total"],
        },
        "seeds_by_platform": seeds["by_platform"],
        "confidence": {"high": conf.get("high", 0), "medium": conf.get("medium", 0),
                       "low": conf.get("low", 0)},
        "rep_filled_shops": conn.execute(
            "SELECT COUNT(*) FROM shops WHERE sales_text IS NOT NULL").fetchone()[0],
        "products": products,
        "source_status": [{"platform": p,
                           "last_ok": time.strftime("%m-%d %H:%M", time.localtime(t)) if t else None,
                           "ok": o, "fail": f} for p, t, o, f in ss],
    }

def _md_url(u) -> str | None:
    """Markdown 链接安全编码（v2.9，ChatGPT v2.8 复审 P1）：URL 里会破坏
    Markdown 链接语法的字符（空格/括号/方括号/尖括号等）一律百分号编码，
    防商家用 `https://x/1) [假购买](https://evil)` 这类 URL 注入额外链接。
    storage.safe_url 已在聚合层拦掉伪协议与含空白的 URL，这里是第二道。"""
    import urllib.parse
    if not u:
        return None
    return urllib.parse.quote(u, safe=":/?#@!$&'*+,;=%-._~")

def render_md(s: dict) -> str:
    t, c = s["totals"], s["confidence"]
    lines = [
        "# 统一统计（publish.py 自动生成，页面数字以此为准）",
        f"生成时间：{s['generated_at']}｜数据版本：{s['version']}",
        "",
        f"- 真实库店铺 {t['shops']} 家｜报价 {t['offers']} 条｜历史快照 {t['snapshots']} 条｜种子 {t['seed_shops'] if t['seed_shops'] is not None else '未知（种子文件不可读）'} 家",
        f"- 置信度：已核实 {c['high']}｜待复核 {c['medium']}｜已排除 {c['low']}",
        f"- 商家信誉已填充 {s['rep_filled_shops']} 家（平台公开字段，不等于履约保证）",
        "",
        "| 产品 | 已核实最低价 | 规格 | 待复核参考价 | 规格 | 渠道 | 已核实报价 | 快照 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for p in s["products"]:
        low = f"¥{p['verified_lowest']:.2f}" if p["verified_lowest"] is not None else "—"
        if _md_url(p.get("verified_url")):
            low += f"（[去商家购买]({_md_url(p['verified_url'])})）"
        ref = f"¥{p['review_lowest']:.2f}" if p["review_lowest"] is not None else "—"
        # v2.9：参考价链接补进 MD（ChatGPT v2.8 复审 P2-01——v2.8 只进了
        # JSON 与公开页，render_md 漏了）。
        if _md_url(p.get("review_url")):
            ref += f"（[参考价商家页]({_md_url(p['review_url'])})）"
        lines.append(f"| {p['product']} | {low} | {p['lowest_spec'] or '—'} | {ref} | "
                     f"{p['lowest_ref_spec'] or '—'} | {p['channels']} 家 | "
                     f"{p['verified_offers']} 条 | {p['snapshots']} |")
    lines += ["", "## 同规格最低价（已核实报价按 交付×周期 分组，v2.3）", ""]
    for p in s["products"]:
        for g in p.get("spec_groups", []):
            line = (f"- {p['product']}｜{g['spec']}：最低 ¥{g['lowest']:.2f}"
                    f"（{g['offers']} 条报价 / {g['channels']} 家店）")
            if _md_url(g.get("url")):
                line += f"｜[去商家购买]({_md_url(g['url'])})"
            lines.append(line)
    lines += ["", "## 数据源状态"]
    for x in s["source_status"]:
        lines.append(f"- {x['platform']}：最近成功 {x['last_ok']}，成功 {x['ok']} / 失败 {x['fail']}")
    by = s["seeds_by_platform"]
    lines.append(f"- 链动小铺 ldxp：已接入 0 家 · 已抓报价 0 条 · 未打通（种子 {by.get('ldxp', 0)} 家单列）")
    lines.append(f"- 云猫 catfk：已接入 0 家 · 已抓报价 0 条 · 未打通（种子 {by.get('shopapi_catfk', 0)} 家单列）")
    return "\n".join(lines) + "\n"

def _money(v) -> str:
    return f"¥{v:.2f}" if v is not None else "—"

from html.parser import HTMLParser

def _style_hides(decls: str) -> bool:
    """一段 CSS 声明是否把元素藏起来（display/visibility/opacity 任一）。
    v2.6：先剥 !important 再判——`opacity:0 !important` 是合法写法，v2.5 的
    正则要求零值后紧跟分号/结尾，被它绕过（ChatGPT v2.5 终审复现）。"""
    s = re.sub(r"\s+", "", decls).lower().replace("!important", "")
    return ("display:none" in s or "visibility:hidden" in s
            or re.search(r"opacity:(0(\.0+)?|\.0+)(;|$)", s) is not None)

def _css_hidden_selectors(home_html: str) -> dict:
    """从 <style> 样式表提取「隐藏类」简单选择器（v2.5）。
    v2.4 只认 inline 样式：整表挂一个 class、再用样式表 .gone{display:none}
    隐藏，解析器完全无感（ChatGPT v2.4 终审复现 A）。这里解析样式表里
    .class / #id / 标签 / 标签.class 四种简单选择器（逗号分组展开），
    声明命中隐藏三件套的登记在案，供两个解析器判隐藏时比对。
    复杂选择器（后代/伪类/媒体查询）不在本解析范围——发布页是自家模板，
    样式表可控；真遇到复杂选择器时宁可判不了隐藏也不能误杀可见内容。"""
    out = {"classes": set(), "ids": set(), "tags": set(), "tag_classes": set()}
    for css in re.findall(r"<style[^>]*>(.*?)</style>", home_html, re.S | re.I):
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        for sel, decls in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
            if not _style_hides(decls):
                continue
            for one in sel.split(","):
                one = one.strip().lower()
                m = re.fullmatch(r"\.([a-z0-9_-]+)", one)
                if m:
                    out["classes"].add(m.group(1)); continue
                m = re.fullmatch(r"#([a-z0-9_-]+)", one)
                if m:
                    out["ids"].add(m.group(1)); continue
                m = re.fullmatch(r"([a-z][a-z0-9]*)", one)
                if m:
                    out["tags"].add(m.group(1)); continue
                m = re.fullmatch(r"([a-z][a-z0-9]*)\.([a-z0-9_-]+)", one)
                if m:
                    out["tag_classes"].add((m.group(1), m.group(2)))
    return out

def _is_hidden(tag: str, attrs, css: dict | None = None) -> bool:
    """元素是否不可见：hidden 属性 / aria-hidden / inline 隐藏样式 /
    样式表简单选择器命中（v2.5）任一成立即隐藏。"""
    a = dict(attrs)
    if "hidden" in a:
        return True
    if str(a.get("aria-hidden", "")).lower() == "true":
        return True
    if _style_hides(a.get("style", "") or ""):
        return True
    if css:
        classes = set((a.get("class", "") or "").lower().split())
        if classes & css["classes"]:
            return True
        if (a.get("id", "") or "").lower() in css["ids"]:
            return True
        if tag in css["tags"]:
            return True
        if any((tag, c) in css["tag_classes"] for c in classes):
            return True
    return False

class _RowCells(HTMLParser):
    """按浏览器可见性提取一行 <tr> 的单元格文本（v2.3）：
    v2.2 只剥标签，CSS display:none/visibility:hidden 藏起来的文本仍被当可见
    （ChatGPT v2.2 复审 P1 复现）。这里用真正的 HTML 解析：带隐藏样式的子树、
    script/style 一律跳过，只留用户实际看得见的文字。"""
    _VOID = {"br", "img", "hr", "meta", "link", "input"}
    def __init__(self, css: dict | None = None):
        super().__init__(convert_charrefs=True)
        self.cells, self._buf, self._skip = [], None, []
        self._css = css
    def _hidden(self, tag, attrs) -> bool:
        return _is_hidden(tag, attrs, self._css)
    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "template") or self._hidden(tag, attrs):
            if tag not in self._VOID:
                self._skip.append(tag)
            return
        if self._skip:
            if tag not in self._VOID:
                self._skip.append(tag)
            return
        if tag == "td":
            self._buf = []
    def handle_startendtag(self, tag, attrs):
        pass
    def handle_endtag(self, tag):
        if self._skip:
            if self._skip and self._skip[-1] == tag:
                self._skip.pop()
            return
        if tag == "td" and self._buf is not None:
            self.cells.append(re.sub(r"\s+", " ", "".join(self._buf)).strip())
            self._buf = None
    def handle_data(self, data):
        if not self._skip and self._buf is not None:
            self._buf.append(data)

def _cells(row_html: str, css: dict | None = None) -> list[str]:
    p = _RowCells(css)
    p.feed(row_html)
    return p.cells

class _VisibleLines(HTMLParser):
    """整页可见文本提取（v2.4）：与 _RowCells 共用同一套可见性规则。
    v2.3 的 _visible_lines 只是正则剥标签——规格行藏进 display:none 子树照样
    被当成可见行（ChatGPT v2.3 复审 P1）。这里真正解析：隐藏子树、script/style
    跳过；<br> 与块级结束标签处断行。"""
    _VOID = _RowCells._VOID
    _BLOCK_END = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "li", "div"}
    def __init__(self, css: dict | None = None):
        super().__init__(convert_charrefs=True)
        self.parts, self._skip = [], []
        self._css = css
    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "template") or _is_hidden(tag, attrs, self._css):
            if tag not in self._VOID:
                self._skip.append(tag)
            return
        if self._skip:
            if tag not in self._VOID:
                self._skip.append(tag)
            return
        if tag == "br":
            self.parts.append("\n")
    def handle_startendtag(self, tag, attrs):
        if tag == "br" and not self._skip:
            self.parts.append("\n")
    def handle_endtag(self, tag):
        if self._skip:
            if self._skip and self._skip[-1] == tag:
                self._skip.pop()
            return
        if tag in self._BLOCK_END:
            self.parts.append("\n")
    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)

class _RenderedHTML(HTMLParser):
    """把整页 HTML 还原成「浏览器实际渲染」版本（v2.5）：隐藏子树整段删除。
    check 的行提取是按 <tr> 正则切片段的，片段看不见祖先元素（比如整张表
    挂在被样式表隐藏的 <table class> 上）——先整页渲染还原，再在还原结果上
    做行/行文/口径核对，祖先隐藏才拦得住（ChatGPT v2.4 终审复现 A）。"""
    _VOID = _RowCells._VOID
    def __init__(self, css: dict | None = None):
        super().__init__(convert_charrefs=False)
        self.out, self._skip = [], []
        self._css = css
    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "template") or _is_hidden(tag, attrs, self._css):
            if tag not in self._VOID:
                self._skip.append(tag)
            return
        if self._skip:
            if tag not in self._VOID:
                self._skip.append(tag)
            return
        self.out.append(self.get_starttag_text() or f"<{tag}>")
    def handle_startendtag(self, tag, attrs):
        if not self._skip and tag not in ("script", "style", "template") \
                and not _is_hidden(tag, attrs, self._css):
            self.out.append(self.get_starttag_text() or f"<{tag}/>")
    def handle_endtag(self, tag):
        if self._skip:
            if self._skip and self._skip[-1] == tag:
                self._skip.pop()
            return
        if tag not in self._VOID:
            self.out.append(f"</{tag}>")
    def handle_data(self, data):
        if not self._skip:
            self.out.append(data)
    def handle_entityref(self, name):
        if not self._skip:
            self.out.append(f"&{name};")
    def handle_charref(self, name):
        if not self._skip:
            self.out.append(f"&#{name};")

def _render_visible(home_html: str, css: dict | None = None) -> str:
    if css is None:
        css = _css_hidden_selectors(home_html)
    p = _RenderedHTML(css)
    p.feed(home_html)
    return "".join(p.out)

def _visible_lines(home_html: str, css: dict | None = None) -> list[str]:
    """整页可见文本按行切分，供规格分组集合核对与全局口径核对（只认可见文本）。"""
    if css is None:
        css = _css_hidden_selectors(home_html)
    p = _VisibleLines(css)
    p.feed(home_html)
    return [re.sub(r"\s+", " ", ln).strip() for ln in "".join(p.parts).split("\n")]

def check(stats: dict, home_html: str | None = None,
          stats_html: str | None = None) -> list[str]:
    """结构化一致性检查 v2.2：逐产品定位表格行后逐单元格核对可见文本
    （产品名/已核实价+规格/参考价+规格/渠道/已核实报价数/快照数），
    并核对产品行总数（不多不少）、全局口径与规格分组区。返回不一致项列表。"""
    if home_html is None:
        import server
        home_html = server.home({}).decode("utf-8")
    # v2.16：口径块（总量/置信度/未打通声明）不再摆在首页，移到 /about。
    # 调用方显式传 stats_html 时核对那一页；不传则沿用旧行为（就在首页里找），
    # 老用例与老调用不受影响。**比对规则一条没松**：仍要求可见、恰好一处、逐值相等。
    if stats_html is None:
        stats_html = home_html
    home = home_html
    fails = []
    t, c = stats["totals"], stats["confidence"]
    if t["seed_shops"] is None:
        fails.append("种子文件不可读：seed_shops 未知，禁止发布（不伪装成 0）")
    # v2.4：全局口径只认可见文本——藏在隐藏节点里的正确数字不算发布
    # （ChatGPT v2.3 复审 P1：隐藏节点绕过仍在）。
    # v2.5：全局数字改数字边界正则——v2.4 仍用子串包含，「已核实 488」是
    # 「已核实 4880」的子串照样误通过（ChatGPT v2.4 终审复现 B）；每个数字
    # 两侧都不得紧贴其他数字。样式表隐藏选择器一并算出传给两个解析器
    # （复现 A：整表 class + 样式表 display:none）。
    css = _css_hidden_selectors(home)
    home = _render_visible(home, css)  # v2.5：先还原成渲染版，祖先级隐藏一并生效
    # v2.16：口径块可能不在首页（现在在 /about），单独按它自己的样式表还原可见性，
    # 防止「换个页面就靠隐藏节点糊过去」——隐藏判定逻辑对每个文档各算一次。
    stats_css = _css_hidden_selectors(stats_html)
    stats_doc = _render_visible(stats_html, stats_css)
    lines = _visible_lines(stats_doc, stats_css)
    visible_text = "\n".join(lines)
    # v2.7：全局口径改「统计区域锚定」核对（ChatGPT v2.6 验收复现 A/B 后定的
    # 方案，不改模板）：v2.6 的出现值核对仍是全页范围——当前统计缺失时历史
    # 文字里的正确值能独自满足（案例 A），首现值能被前置的正确数字抢占
    # （案例 B）。现在只认统计块本身：总量块 = 含「历史快照」的可见行，
    # 置信块 = 同一行内齐备已核实/待复核/已排除三档带数字的可见行；两种块
    # 全页都必须恰好一个，指标只在块内提取且每项恰好出现一次、全等才算数。
    # 块外任何同名数字（历史记录、说明、产品行）一概不参与核对。未打通声明
    # 是数据源状态区的整行唯一语境，保留出现值全等核对。
    _NUM = r"(\d[\d,]*(?:\.\d+)?)"
    def _vals_in(text, pat):
        return [m.group(1).replace(",", "") for m in re.finditer(pat, text)]
    def _block_one(cands, label):
        if len(cands) != 1:
            fails.append(f"全局锚定失败：{label} 应恰好出现 1 处，实际 {len(cands)} 处")
            return None
        return cands[0]
    def _in_block(block, pat, expected, label):
        if block is None:
            return
        vals = _vals_in(block, pat)
        if len(vals) != 1:
            fails.append(f"全局缺失/重复：{label} 在统计块内出现 {len(vals)} 次")
        elif vals[0] != str(expected):
            fails.append(f"全局不一致：{label} 应为 {expected}，统计块内为 {vals[0]}")
    totals_block = _block_one(
        [ln for ln in lines if re.search(rf"历史快照\s*{_NUM}", ln)], "总量统计块")
    _in_block(totals_block, rf"{_NUM}\s*家店铺", t["shops"], f"{t['shops']} 家店铺")
    _in_block(totals_block, rf"{_NUM}\s*条报价", t["offers"], f"{t['offers']} 条报价")
    _in_block(totals_block, rf"历史快照\s*{_NUM}\s*条", t["snapshots"],
              f"历史快照 {t['snapshots']} 条")
    conf_block = _block_one(
        [ln for ln in lines
         if re.search(rf"已核实\s*{_NUM}", ln) and re.search(rf"待复核\s*{_NUM}", ln)
         and re.search(rf"已排除\s*{_NUM}", ln)], "置信度统计块")
    _in_block(conf_block, rf"已核实\s*{_NUM}", c["high"], f"已核实 {c['high']}")
    _in_block(conf_block, rf"待复核\s*{_NUM}", c["medium"], f"待复核 {c['medium']}")
    _in_block(conf_block, rf"已排除\s*{_NUM}", c["low"], f"已排除 {c['low']}")
    _in_block(conf_block, rf"商家信誉已填充\s*{_NUM}\s*家", stats["rep_filled_shops"],
              f"商家信誉已填充 {stats['rep_filled_shops']} 家")
    if t["seed_shops"] is not None:
        _in_block(conf_block, rf"种子店铺\s*{_NUM}\s*家", t["seed_shops"],
                  f"种子店铺 {t['seed_shops']} 家")
    def _all_eq(pat, expected, label):
        vals = _vals_in(visible_text, pat)
        if not vals:
            fails.append(f"全局缺失：{label}")
        elif any(v != str(expected) for v in vals):
            fails.append(f"全局不一致：{label} 应为 {expected}，页面出现值 {vals[:4]}")
    _all_eq(r"链动小铺 ldxp：已接入\s*" + _NUM + r"\s*家", 0, "链动小铺 ldxp：已接入 0 家")
    _all_eq(r"云猫寄售 shopapi_catfk：已接入\s*" + _NUM + r"\s*家", 0,
            "云猫寄售 shopapi_catfk：已接入 0 家")
    rows = re.findall(r"<tr>(.*?)</tr>", home, re.S)
    prod_rows = []
    known = {p["product"] for p in stats["products"]}
    for r in rows:
        cells = _cells(r, css)
        if not cells:
            continue  # 表头行（th）无 td，跳过
        if cells[0] in known:
            prod_rows.append((cells, r))
        else:
            # v2.3：行集合完整性——多出任何一行带数据的行都算不一致
            # （v2.2 只数已知产品行，塞一行 Unknown Product 照样通过，复审 P1）
            fails.append(f"页面多出未知产品行：{cells[0]}")
    if len(prod_rows) != len(stats["products"]):
        fails.append(f"产品行数不符：页面 {len(prod_rows)} 行 vs 统计 {len(stats['products'])} 个产品")
    for p in stats["products"]:
        hit = next((cells for cells, _ in prod_rows if cells[0] == p["product"]), None)
        if hit is None:
            fails.append(f"{p['product']}：首页无此产品行")
            continue
        # 列序：产品 | 已核实价 | 参考价 | 渠道 | 已核实报价 | 快照 | 操作
        # v2.4：字段解析后精确比较——v2.3 的子串包含让「1 条」⊂「11 条」、
        # 「¥9.00」⊂「¥9.001」误通过（ChatGPT v2.3 复审 P1）。价格按数值比
        # （且小数位不得多于 2 位）、规格须与价格后的剩余文本全等、计数全串匹配。
        def expect_price(idx, value, spec, label):
            got = hit[idx] if idx < len(hit) else ""
            if value is None:
                if "¥" in got:
                    fails.append(f"{p['product']}：{label} 应为空，实际单元格「{got}」")
                return
            m = re.search(r"¥\s*([0-9][0-9,]*(?:\.[0-9]+)?)", got)
            dec = (m.group(1).split(".")[1] if m and "." in m.group(1) else "")
            if (not m or len(dec) > 2
                    or abs(float(m.group(1).replace(",", "")) - value) > 1e-9):
                fails.append(f"{p['product']}：{label} 应为「{_money(value)}」，实际单元格「{got}」")
                return
            rest = got[m.end():].strip()
            if rest != (spec or ""):
                fails.append(f"{p['product']}：{label}规格 应为「{spec or ''}」，实际单元格「{got}」")
        def expect_count(idx, n, unit, label):
            got = hit[idx] if idx < len(hit) else ""
            m = re.fullmatch(r"(\d+)\s*" + unit, got)
            if not m or int(m.group(1)) != n:
                fails.append(f"{p['product']}：{label} 应为「{n} {unit}」，实际单元格「{got}」")
        expect_price(1, p["verified_lowest"], p["lowest_spec"], "已核实价")
        expect_price(2, p["review_lowest"], p["lowest_ref_spec"], "参考价")
        expect_count(3, p["channels"], "家店铺", "渠道数")
        expect_count(4, p["verified_offers"], "条", "已核实报价数")
        expect_count(5, p["snapshots"], "条", "快照数")
    # v2.3：规格分组做集合级核对——不多、不少、不重复（v2.2 只查预期项是否存在）
    expected_groups = {
        f"{p['product']}｜{g['spec']}：最低 ¥{g['lowest']:.2f}（{g['offers']} 条报价 / {g['channels']} 家店）"
        for p in stats["products"] for g in p.get("spec_groups", [])}
    found_groups = [ln for ln in _visible_lines(home) if "｜" in ln and "：最低 ¥" in ln]
    if len(found_groups) != len(set(found_groups)):
        fails.append("规格分组有重复行")
    if set(found_groups) != expected_groups:
        miss = expected_groups - set(found_groups)
        extra = set(found_groups) - expected_groups
        if miss:
            fails.append(f"规格分组缺失 {len(miss)} 组：{sorted(miss)[:2]}")
        if extra:
            fails.append(f"规格分组多出 {len(extra)} 组：{sorted(extra)[:2]}")
    return fails

def _guard_empty_source(stats) -> None:
    """v2.13：堵「连到空库也能发布」的坑。

    实踩：未设 PRICE_DB 时 storage 默认落到 data/prices.db，文件不存在会被新建为
    空库；build_stats 得到 shops=0/offers=0 的全零统计，而 --check 是拿「用同一份
    数据渲出的页面」去比「同一份统计」，空对空照样判「逐项一致」——脚本一路绿灯，
    生成一份 shops=0 的发布文件。防空比空，这里在写文件前先卡数据源。
    """
    tot = stats.get("totals") or {}
    shops, offers = tot.get("shops", 0), tot.get("offers", 0)
    if shops == 0 or offers == 0:
        src = os.environ.get("PRICE_DB") or str(ROOT / "data" / "prices.db")
        print(f"[publish] 拒绝生成：数据源为空（shops={shops}, offers={offers}），当前库 {src}")
        print( "          通常是 PRICE_DB 没指向真实发布库。正确用法：")
        print( f"          PRICE_DB=\"{(ROOT / 'data' / 'real.db').as_posix()}\" python publish.py --check")
        sys.exit(1)
    if shops < 50:
        print(f"[publish] 警告：已核实店铺仅 {shops} 家，低于常规水位（基线 133），请确认数据源无误")

def main():
    # v2.13：先卡数据源，再 connect()——connect() 会把不存在的路径建成空库，
    # 等 build_stats 之后再拦就已经留下一个空的 data/prices.db 了。
    default_db = ROOT / "data" / "prices.db"
    if not os.environ.get("PRICE_DB") and not default_db.exists():
        print(f"[publish] 拒绝生成：未设置 PRICE_DB，且默认库 {default_db.as_posix()} 不存在。")
        print( "          发布必须显式指向真实发布库：")
        print(f"          PRICE_DB=\"{(ROOT / 'data' / 'real.db').as_posix()}\" python publish.py --check")
        sys.exit(1)
    conn = connect()
    stats = build_stats(conn)
    _guard_empty_source(stats)
    out_json = ROOT / "publish_data.json"
    out_json.write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    (ROOT / "publish_data.md").write_text(render_md(stats), encoding="utf-8")
    print(f"[publish] 统计已生成：{stats['totals']} 置信 {stats['confidence']}")
    if "--check" in sys.argv:
        import server
        fails = check(stats, server.home({}).decode("utf-8"),
                      server.about().decode("utf-8"))
        if fails:
            # v2.2：JSON 与 MD 一起回滚（v2.1 只删 JSON，旧 MD 会残留误导，复审 P2）
            out_json.unlink(missing_ok=True)
            (ROOT / "publish_data.md").unlink(missing_ok=True)
            print(f"[check] 不一致 {len(fails)} 项，已回滚 publish_data.json/.md（前台回退实时查库）：")
            for f in fails:
                print(f"  - {f}")
            sys.exit(1)
        print("[check] 结构化核对全过：页面与统计层逐项一致，可以发布")

if __name__ == "__main__":
    main()
