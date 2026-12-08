# -*- coding: utf-8 -*-
"""v2.17 设计系统：全站样式表的唯一来源。

为什么单独一个模块（DX）：
v2.16 之前 CSS 是 server.py 里几段压缩字符串拼接出来的——改一个间距得在 90 行
压扁的规则里找位置，手机端规则还得手动挪到文件末尾（v2.16 就踩过：媒体查询写在
基础规则前面，同特异性被后面的规则压掉，线上搜索按钮直接消失）。
现在样式表按「token → 基础 → 组件 → 媒体查询」四段顺序组装，顺序由 build() 保证，
媒体查询永远在最后；改一个颜色只改 TOKENS 一处。

三条硬约束（改样式前必读，越界会让发布核对/测试挂掉）：
1. 样式表里不许对可见内容写 display:none / visibility:hidden / opacity:0，
   除非是该元素真的不该被看见。publish.py 的可见性解析器会把命中的简单选择器
   登记成「隐藏」，被登记的 class 上的文字在核对里等于不存在（防作弊闸门）。
   要藏表头就写 `.tbl th{display:none}`（复合选择器不登记），别写 `th{display:none}`。
2. `.tbl`（横向滚动容器）、`.market`（报价表）、`form.s`（页头搜索）三个类名是
   手机端 e2e 脚本的选择器契约，改名等于把那条实测废掉。
3. 媒体查询块永远排在最后，靠 build() 的顺序，不靠人工记得。

设计取向（UX）：Linear 的克制 + 备忘录的直接。一种字体、六档字号、两种字重；
不用卡片、不用阴影、不用药丸标签、不用渐变；分区只用一条 1px 发丝线 + 留白；
价格不靠颜色抢眼，靠字号与字重；解释性句子只允许出现在 /about。
"""
from __future__ import annotations

TOKENS = {
    "ink": "#15181c",        # 正文与主操作（近黑，不用纯黑）
    "ink2": "#59616d",       # 次要文字
    "ink3": "#8b939f",       # 三级文字 / 表头 / 单位
    "line": "#e6e8ec",       # 分区发丝线
    "line2": "#f1f3f5",      # 行分隔（更轻）
    "bg2": "#f7f8fa",        # 悬停 / 次级面
    "ok": "#1f9d55",         # 有货（唯一的状态色）
    "warn": "#b4441f",       # 异常提示（极少用）
    "radius": "9px",
}

FONT = ('-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",'
        '"Hiragino Sans GB","Microsoft YaHei",sans-serif')

BASE = f"""
:root{{
  --ink:{TOKENS['ink']};--ink2:{TOKENS['ink2']};--ink3:{TOKENS['ink3']};
  --line:{TOKENS['line']};--line2:{TOKENS['line2']};--bg2:{TOKENS['bg2']};
  --ok:{TOKENS['ok']};--warn:{TOKENS['warn']};--r:{TOKENS['radius']};
}}
*,*::before,*::after{{box-sizing:border-box}}
html{{-webkit-text-size-adjust:100%}}
body{{margin:0;background:#fff;color:var(--ink);font:400 15px/1.55 {FONT};
  font-variant-numeric:tabular-nums;-webkit-font-smoothing:antialiased}}
a{{color:inherit;text-decoration:none}}
a:hover{{text-decoration:underline;text-underline-offset:2px;text-decoration-thickness:1px}}
.wrap{{max-width:960px;margin:0 auto;padding:0 24px}}
h1{{font-size:30px;line-height:1.15;letter-spacing:-.022em;font-weight:600;margin:44px 0 8px}}
.meta{{font-size:13px;color:var(--ink3);margin:0 0 28px}}
h3{{font-size:14px;line-height:1.4;font-weight:600;letter-spacing:-.005em;margin:40px 0 12px}}
.empty{{font-size:13.5px;color:var(--ink3);margin:28px 0}}
"""

HEADER = """
header.top{position:sticky;top:0;z-index:20;background:#fff;border-bottom:1px solid var(--line)}
header.top .wrap{display:flex;align-items:center;gap:22px;height:56px}
.brand{font-size:16px;font-weight:600;letter-spacing:-.01em;white-space:nowrap}
nav.g{display:flex;gap:20px;margin-right:auto}
nav.g a{font-size:13.5px;color:var(--ink2);padding:3px 0;border-bottom:1.5px solid transparent}
nav.g a:hover{color:var(--ink);text-decoration:none}
nav.g a.on{color:var(--ink);font-weight:600}
form.s{display:flex;align-items:center;border:1px solid var(--line);border-radius:var(--r);background:#fff;overflow:hidden}
form.s:focus-within{border-color:var(--ink3)}
form.s input{border:0;outline:0;background:transparent;font:inherit;font-size:13px;color:var(--ink);
  padding:7px 10px;width:196px;min-width:0}
form.s input::placeholder{color:var(--ink3)}
form.s button{border:0;border-left:1px solid var(--line);background:var(--bg2);font:inherit;
  font-size:12.5px;color:var(--ink2);padding:7px 12px;cursor:pointer;white-space:nowrap}
form.s button:hover{color:var(--ink);background:#eef0f3}
"""

TABLES = """
table{width:100%;border-collapse:collapse}
thead th{font-size:11.5px;font-weight:500;color:var(--ink3);text-align:left;padding:0 0 9px;
  border-bottom:1px solid var(--line);white-space:nowrap}
thead th.r{text-align:right}
tbody td{padding:13px 0;border-bottom:1px solid var(--line2);vertical-align:top}
td.r{text-align:right}
tbody tr:hover{background:var(--bg2)}
tbody tr:hover a{text-decoration:underline;text-underline-offset:2px}
.tbl{overflow-x:auto;-webkit-overflow-scrolling:touch}
/* 列间距靠左内边距，不用 border —— 单元格贴死会读成一句话（v2.17 首版实况） */
tbody td+td,thead th+th{padding-left:20px}
.p{font-size:19px;font-weight:600;letter-spacing:-.012em;line-height:1.25;white-space:nowrap}
/* 参考价（未核实）与正式价同形不同权重：不在颜色上区分，只在字号与字重上退后一级 */
.p.ref{font-size:16px;font-weight:500;color:var(--ink2)}
/* 报价表列宽：不定宽就会由「最长的商品名」抢走宽度，把店铺名压成三行、
   「有货」压成「有/货」（v2.17 首轮实况）。这些宽度是排版，不是信息。
   v2.17 修：定宽后商品名被挤到 263px、整行从 2 行变 3 行，分类页因此从
   114,770px 涨到 170,825px（67px/行 → 97px/行）。改用 fixed 布局 + 商品名
   单行省略：行高只由「店铺」两行决定，长标题不再撑高整张表。
   省略只切显示，商品名全文仍在 DOM 里（智能体读到的仍是完整标题）。 */
table.market{table-layout:fixed;width:100%}
/* 报价表一行一条，行高直接决定页面长度（分类页 1700 行）：收紧行距，2 行也只要 68px */
table.market td{line-height:1.45}
table.market th:nth-child(1),table.market td:nth-child(1){width:56px;white-space:nowrap}
table.market th:nth-child(2),table.market td:nth-child(2){width:184px}
table.market th:nth-child(3),table.market td:nth-child(3){width:auto;overflow:hidden;
  text-overflow:ellipsis;white-space:nowrap}
table.market th:nth-child(4),table.market td:nth-child(4){width:76px;white-space:nowrap}
table.market th:nth-child(5),table.market td:nth-child(5){width:86px;white-space:nowrap}
table.market th:nth-child(6),table.market td:nth-child(6){width:72px;white-space:nowrap}
table.market th:nth-child(7),table.market td:nth-child(7){width:86px;white-space:nowrap}
/* 店铺页的价格/库存两列靠 nth-child 对齐——那两个 <th> 的文本是回归契约
   （tests_v2153 要求字面量 <th>价格</th>），不能加 class */
table.shop th:nth-child(3),table.shop th:nth-child(4),
table.shop td:nth-child(3),table.shop td:nth-child(4){text-align:right;white-space:nowrap}
table.shop th:last-child{text-align:right}
.u{font-size:11.5px;font-weight:400;color:var(--ink3);margin-left:2px}
.sp{font-size:11.5px;font-weight:400;color:var(--ink3);white-space:nowrap}
.act{font-size:12px;color:var(--ink2);white-space:nowrap;text-align:right;padding-left:24px}
.act a+a{margin-left:12px}
.buy{font-weight:500;color:var(--ink)}
.dim{font-size:11.5px;color:var(--ink3)}
.dot{display:inline-block;width:5px;height:5px;border-radius:50%;background:var(--ok);
  vertical-align:1px;margin-right:6px}
.dot.off{background:#c8ccd2}
.name{font-weight:500}
/* 页签：不再用带边框的药丸，改用下划线，紧邻数据 */
.tabs{display:flex;flex-wrap:wrap;gap:20px;font-size:13.5px;margin:0 0 16px}
.tabs a{color:var(--ink3);padding:7px 0;border-bottom:1.5px solid transparent;margin-bottom:-1px}
.tabs a:hover{color:var(--ink);text-decoration:none}
.tabs a.on{color:var(--ink);font-weight:600;border-bottom-color:var(--ink)}
"""

FORMS = """
.fbar{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin:20px 0 14px;font-size:13px;color:var(--ink2)}
.fbar input{font:inherit;font-size:13px;color:var(--ink);padding:7px 10px;border:1px solid var(--line);
  border-radius:var(--r);background:#fff;outline:0}
.fbar input:focus{border-color:var(--ink3)}
.fbar input[type=search]{min-width:220px}
.fbar input[type=number]{width:86px}
.fbar label{display:inline-flex;align-items:center;gap:6px}
.fbar select{font:inherit;font-size:13px;color:var(--ink);padding:7px 8px;border:1px solid var(--line);
  border-radius:var(--r);background:#fff;outline:0;cursor:pointer}
.fbar select:focus{border-color:var(--ink3)}
.fbar button{font:inherit;font-size:13px;padding:7px 15px;border:1px solid var(--ink);
  border-radius:var(--r);background:var(--ink);color:#fff;cursor:pointer}
.fbar button:hover{background:#000}
.fbar .reset{color:var(--ink3);font-size:12.5px}
.pg{display:flex;flex-wrap:wrap;align-items:center;gap:4px;margin:26px 0 64px;font-size:13px}
.pg a,.pg b{min-width:32px;height:32px;display:inline-flex;align-items:center;justify-content:center;
  padding:0 10px;border-radius:7px;color:var(--ink2)}
.pg a:hover{background:var(--bg2);text-decoration:none;color:var(--ink)}
.pg b{background:var(--ink);color:#fff;font-weight:500}
"""

# 商品页同规格台账：一行一条，用 grid 对齐但文字必须保持连续——
# publish.check 按「产品｜规格：最低 ¥xx（N 条报价 / M 家店）」整行全等核对，
# 插任何一个字符都会判不一致，所以 span 之间不能有空白符。
SPECS = """
.specs{list-style:none;margin:0;padding:0;border-top:1px solid var(--line2);
  columns:2;column-gap:44px}
.specs li{break-inside:avoid}
.specs li{display:grid;grid-template-columns:1fr auto 118px;align-items:baseline;gap:0 12px;
  padding:7px 0;border-bottom:1px solid var(--line2);font-size:12.5px}
.specs li:hover{background:var(--bg2)}
.specs .t{min-width:0}
.specs .k{color:var(--ink3)}
.specs .k.first{color:var(--ink);font-weight:600}
.specs .q{color:var(--ink2)}
.specs .pr{text-align:right}
.specs b{font-size:14px;font-weight:600;letter-spacing:-.01em;white-space:nowrap}
.specs .c{font-size:11px;color:var(--ink3);text-align:right;white-space:nowrap}
"""

FOOTER = """
footer.ft{border-top:1px solid var(--line);margin-top:56px}
footer.ft .wrap{padding:20px 24px 48px;font-size:12.5px;color:var(--ink3);display:flex;
  flex-wrap:wrap;gap:6px 14px}
footer.ft a{color:var(--ink2)}
"""

MODAL = """
#rp-layer{position:fixed;inset:0;background:rgba(21,24,28,.42);z-index:99;display:flex;
  align-items:center;justify-content:center;padding:16px}
#rp-card{background:#fff;border-radius:14px;max-width:420px;width:100%;padding:22px;
  box-shadow:0 18px 48px rgba(0,0,0,.22)}
.rp-h{font-weight:600;font-size:15px;margin-bottom:12px}
.rp-ctx{color:var(--ink2);font-size:12.5px;line-height:1.5;margin-bottom:14px;word-break:break-all}
.rp-f{display:block;font-size:12.5px;color:var(--ink2);margin-bottom:12px}
.rp-f input,.rp-f textarea{display:block;width:100%;margin-top:6px;padding:8px 10px;
  border:1px solid var(--line);border-radius:var(--r);font:inherit;font-size:14px;color:var(--ink);outline:0}
.rp-f input:focus,.rp-f textarea:focus{border-color:var(--ink3)}
.rp-btns{display:flex;gap:10px;justify-content:flex-end;margin-top:4px}
.rp-btns button{padding:7px 18px;border-radius:var(--r);border:1px solid var(--ink);
  background:var(--ink);color:#fff;font:inherit;font-size:13.5px;cursor:pointer}
#rp-cancel{background:#fff;color:var(--ink)}
.rp-btns button:disabled{opacity:.6;cursor:default}
.rp-msg{font-size:12.5px;margin:10px 0 0;min-height:18px;color:var(--ink2)}
.rp-msg.bad{color:var(--warn)}
.rp-msg.ok{color:var(--ok)}
.rp-hide{display:none}
/* 特异性修复（v2.13 实踩）：#rp-layer 的 display:flex (1,0,0) 压过 .rp-hide (0,1,0)，
   隐藏类失效 → 弹层一进页面就盖住首页、取消也关不掉。下面这条 (1,1,0) 才压得住。 */
#rp-layer.rp-hide{display:none}
a.rp-open{font-size:11.5px;color:var(--ink3);white-space:nowrap}
a.rp-open:hover{color:var(--warn);text-decoration:none}
"""

# 手机端：必须整块排在最后（见模块文档第 3 条）。
# 表格改堆叠卡片，字段名用 ::before 前缀——只在 414px 宽度下才需要标签，
# 这是「窄屏无法用列对齐」的补偿，不是给桌面端加的提示文字。
MOBILE = """
@media(max-width:640px){
.wrap{padding:0 16px}
header.top .wrap{height:auto;flex-wrap:wrap;gap:10px 14px;padding:12px 16px}
nav.g{order:3;width:100%;gap:16px;margin-right:0}
form.s{order:2;margin-left:auto;flex:1 1 auto;max-width:230px}
form.s input{width:100%}
h1{font-size:24px;margin:30px 0 6px}
.meta{margin-bottom:22px}
/* 表格在 414px 下无法用列对齐，改成一条一卡。字段名用 ::before 补——
   这是「窄屏换布局」的代价，不是给桌面端加提示文字。::before 的内容不进入
   DOM 文本，publish.check 读到的仍是单元格原文，闸门强度不变。 */
.tbl table,.tbl tbody,.tbl tr,.tbl td{display:block;width:auto}
.tbl th{display:none}
/* thead 单独藏：th 藏了但 thead 仍是 table-header-group，会留一条 33px 的空白，
   把第一张卡片往下推（v2.17 手机端实测：页签底 295 → 卡顶 360，中间全是空）。 */
.tbl thead{display:none}
.tbl tr{padding:16px 0;border-bottom:1px solid var(--line)}
.tbl td{border:0;padding:0;text-align:left;max-width:100%;overflow-wrap:anywhere}
.tbl td::before{font-size:11px;color:var(--ink3);font-weight:400;margin-right:3px}
.tbl .p{white-space:normal}
/* 首页：产品名 → 已核实价 → 待复核价 → 一行计数 → 操作 */
table.home td:nth-child(1){font-size:16px;font-weight:600;margin-bottom:8px}
table.home td:nth-child(2)::before{content:"已核实 "}
table.home td:nth-child(3)::before{content:"待复核 "}
table.home td:nth-child(4)::before{content:"渠道 "}
table.home td:nth-child(5)::before{content:"报价 "}
table.home td:nth-child(6)::before{content:"快照 "}
table.home td:nth-child(3){display:block;margin-top:7px}
/* 规格（代充/月付）在桌面靠 <br> 掉到价格行下方；窄屏卡片里那个 <br> 会把它变成
   一行孤零零的小字，上下都隔着空隙。窄屏取消换行，规格回到价格同行。 */
table.home br{display:none}
table.home .sp{margin-left:6px}
/* 4/5/6 三个计数挤一行：它们是同一层的附属数字，占三行只会把卡片拉长 */
table.home td:nth-child(4),table.home td:nth-child(5),table.home td:nth-child(6){
  display:inline-block;font-size:12.5px;color:var(--ink2);margin:3px 14px 0 0;white-space:nowrap}
table.home td:nth-child(7){margin-top:11px;padding-left:0;text-align:left}
/* 报价卡：状态 → 店铺 → 商品 → 交付 → 价格 → 更新/链接 */
table.market td:nth-child(1){font-size:12.5px;color:var(--ink2);margin-bottom:4px}
table.market td:nth-child(2){font-size:14.5px;font-weight:500}
table.market td:nth-child(3){margin:3px 0 6px;color:var(--ink2)}
table.market td:nth-child(4){font-size:12px;color:var(--ink3);margin-bottom:3px}
table.market td:nth-child(5){margin:2px 0 5px}
table.market td:nth-child(6),table.market td:nth-child(7){
  display:inline-block;font-size:12px;color:var(--ink3);margin-right:14px;
  text-align:left;padding-left:0;white-space:nowrap}
/* 店铺页：五列在窄屏也走堆叠，价格别右对齐到屏幕外 */
table.shop td:nth-child(3),table.shop td:nth-child(4){text-align:left}
table.shop td:nth-child(2)::before{content:"归类 "}
table.shop td:nth-child(3)::before{content:"价格 "}
table.shop td:nth-child(4)::before{content:"库存 "}
table.shop td:nth-child(5)::before{content:"置信度 "}
table.shop td:nth-child(6){display:inline-block;text-align:left;padding-left:0}
.fbar{gap:8px}
/* 页签不换行。7 个品类在 414px 下换行后第二行只剩「Grok」，凭空多出 50px 空白
   把第一张卡片顶到屏外（v2.17 手机端实测：页签底 → 卡顶 93px，其中 50px 是空行）。
   改成单行横向滑动，与原生 App 的分类条一致。 */
.tabs{flex-wrap:nowrap;overflow-x:auto;gap:18px;margin-bottom:14px;scrollbar-width:none}
.tabs::-webkit-scrollbar{display:none}
.tabs a{flex:0 0 auto;white-space:nowrap}
.fbar input[type=search]{flex:1 1 100%;min-width:0}
.fbar input[type=number]{flex:1 1 38%;width:auto}
.fbar select{flex:1 1 45%}
.fbar button{flex:1 1 100%}
.fbar .reset{flex:1 1 100%;text-align:center;padding:6px 0}
.specs{columns:1}
.specs li{display:block;padding:8px 0}
.specs .pr{margin-left:4px;display:inline}
.specs .c{display:inline;text-align:left;font-size:11.5px}
footer.ft .wrap{padding:18px 16px 40px}
}
"""


def build() -> str:
    """组装完整 <style> 块。顺序即优先级，别在这里调换段落。"""
    return "<style>" + BASE + HEADER + TABLES + FORMS + SPECS + FOOTER + MODAL + MOBILE + "</style>"
