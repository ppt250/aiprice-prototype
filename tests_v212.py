#!/usr/bin/env python3
"""v2.12 回归：云服务（Database 模块）接入——价格纠错上报。

覆盖三件事：
1. 接入点存在且上下文完整——按钮必须有 data-p/data-s，单品页还要带店铺，
   否则前端上报的数据缺列，后台拿到一堆无法归因的记录；
2. 不能污染防作弊闸门——注入的 DOM 不得含 tr/td（publish.check 用
   re.findall("<tr>") 抓行，多一个带 td 的 tr 会被判「页面多出未知产品行」），
   弹层必须默认不可见（可见文本核对只认看得见的内容）；
3. 安全——publishableKey 可公开但 endpoint 必须是 https 线上域名（服务端
   做 Origin 精确匹配，写 127.0.0.1 会让线上调用全挂），产品名要转义防 XSS。
"""
import os, sys, tempfile, re, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# 用临时库副本，绝不碰发布库（v2.10 踩过：测试夹具写进 real.db 污染 133 家）
import shutil
_tmp = tempfile.mkdtemp()
shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "real.db"),
            os.path.join(_tmp, "t.db"))
os.environ["PRICE_DB"] = os.path.join(_tmp, "t.db")

PASS, FAIL = [], []
def t(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" | {extra}" if extra and not cond else ""))

import server

# v2.14：产品数已随 Grok 分档变化（Grok / Grok Ultra），不再硬编码 7。
# 断言改为「与发布统计里的产品数一致」，这样以后加减产品不用改测试。
_PD = json.loads(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "publish_data.json"), encoding="utf-8").read())
NPROD = len(_PD["products"])
TOT = _PD["totals"]

home = server.home({}).decode("utf-8")
cat = server.category("gemini-pro").decode("utf-8")

# ---------- 1. 配置与注入 ----------
t("CLOUD_CFG 含 endpoint 与 publishableKey",
  bool(server.CLOUD_CFG.get("endpoint")) and bool(server.CLOUD_CFG.get("publishableKey")))
ep = server.CLOUD_CFG.get("endpoint", "")
t("endpoint 为 https 线上域名（非 127.0.0.1/localhost）",
  ep.startswith("https://") and "127.0.0.1" not in ep and "localhost" not in ep, ep)
t("publishableKey 形如 wbpk_（标识应用，非长期密钥）",
  server.CLOUD_CFG.get("publishableKey", "").startswith("wbpk_"))
t("首页不再加载 CDN SDK（v2.14 改服务端代理，去掉外部依赖）",
  "workbuddy-cloud-sdk" not in home)
t("页面不再输出 endpoint 与 publishableKey（key 不上前端，无法被拿去无限刷）",
  ep not in home and "wbpk_" not in home)
t("首页改为提交本站 /api/report", "/api/report" in home)
t("单品页同样走服务端代理", "/api/report" in cat and "workbuddy-cloud-sdk" not in cat)

# ---------- 2. 不能污染防作弊闸门 ----------
t("弹层 DOM 不含 <tr>（否则被 check 当成未知产品行）",
  "<tr" not in server.CLOUD_JS.split("<script")[0])
t("弹层 DOM 不含 <td>", "<td" not in server.CLOUD_JS.split("<script")[0])
t("弹层默认隐藏（class 含 rp-hide）", 'id="rp-layer" class="rp-hide"' in server.CLOUD_JS)
t("样式表把 .rp-hide 声明为 display:none",
  re.search(r"\.rp-hide\s*\{[^}]*display\s*:\s*none", server.CSS) is not None)
# 弹层里的文案不得攀附全局统计块口径（check 按「已核实 N/待复核 N/已排除 N」锚定）
layer = server.CLOUD_JS.split("<script")[0]
t("弹层文案不出现统计块口径词",
  not any(k in layer for k in ("已核实", "待复核", "已排除", "历史快照")))
# 页面级：首页必须仍然恰好 7 个产品行（按钮塞在操作列，不改行数与列文本）
rows = [r for r in re.findall(r"<tr>(.*?)</tr>", home, re.S) if "<td" in r]
t("首页数据行数与产品数一致（加按钮不改行集合）", len(rows) == NPROD, f"{len(rows)} vs {NPROD}")

# ---------- 3. 上报入口与上下文 ----------
btns = re.findall(r"<a href='#' class='rp-open'([^>]*)>价格不对？</a>", home)
t("首页每个产品行都有「价格不对？」入口", len(btns) == NPROD, f"{len(btns)} vs {NPROD}")
t("首页入口带 data-p（产品名）", all("data-p='" in b for b in btns))
t("首页入口带 data-s（slug）", all("data-s='" in b for b in btns))
# v2.14：Grok 拆档后普通 Grok 暂无正式最低价（只有待复核），该行没有展示价可带，
# 所以不能要求每个入口都有 data-price——只有「有正式最低价的产品」才该有。
_N_WITH_PRICE = sum(1 for p in _PD["products"] if p.get("verified_lowest"))
t("有正式最低价的产品其入口都带 data-price",
  sum(1 for b in btns if re.search(r"data-price='\d", b)) == _N_WITH_PRICE,
  f"{sum(1 for b in btns if re.search(r'data-price=.\d', b))} vs {_N_WITH_PRICE}")
t("首页入口无店铺字段（产品级聚合，不伪造店铺）",
  all("data-shop=''" in b for b in btns))
slug_of = {re.search(r"data-p='([^']*)'", b).group(1): re.search(r"data-s='([^']*)'", b).group(1)
           for b in btns}
t("ChatGPT Plus 的 slug 正确", slug_of.get("ChatGPT Plus") == "chatgpt-plus",
  str(slug_of.get("ChatGPT Plus")))

cat_btns = re.findall(r"<a href='#' class='rp-open'([^>]*)>价格不对？</a>", cat)
t("单品页有上报入口", len(cat_btns) > 0, f"{len(cat_btns)} 个")
t("单品页入口全部带店铺（可归因到具体店）",
  all("data-shop='" in b and "data-shop=''" not in b for b in cat_btns))
t("单品页入口的 slug 均为 gemini-pro", all("data-s='gemini-pro'" in b for b in cat_btns))

# ---------- 4. 转义与边界 ----------
evil = server._report_link("A'b\"<script>x</script>", "s-1", 1.5, "店'名")
t("产品名中的引号被转义", "A&#x27;b" in evil or "A'b" not in evil.split("data-s")[0])
t("产品名中的 <script> 被转义", "<script>" not in evil.split(">价格不对")[0])
t("价格以两位小数写入 data-price", "data-price='1.50'" in evil)
t("价格为 None 时 data-price 为空串",
  "data-price=''" in server._report_link("X", "s", None))
t("店铺为 None 时 data-shop 为空串",
  "data-shop=''" in server._report_link("X", "s", 1.0, None))

# ---------- 5. 提交字段与表结构对齐（v2.14：字段改由服务端 clean_report 收敛） ----------
for col in ("product_slug", "product_name", "shop_name", "listed_price",
            "actual_price", "note", "page_url"):
    t(f"前端提交体含字段 {col}", col in server.CLOUD_JS)
# v2.14：issue_type 由服务端补为固定值，前端不再传（少一个可被篡改的字段）
t("issue_type 由服务端补为 price_mismatch",
  server.clean_report({"product_slug": "s", "product_name": "n", "actual_price": 1})[0]["issue_type"]
  == "price_mismatch")
t("前端不再直连云库（无 .insert( / .select() 调用）",
  ".insert(" not in server.CLOUD_JS and ".select()" not in server.CLOUD_JS)
# v2.14：错误分支改为 HTTP 状态码（429 限流 / 502 上游失败）
t("前端有 429 限流提示分支", "429" in server.CLOUD_JS)
t("前端区分断网提示", 'navigator.onLine' in server.CLOUD_JS)
t("提交失败会重新启用按钮（不卡死）", "btn.disabled = false" in server.CLOUD_JS)

# ---------- 6. 数据未受影响 ----------
t("首页总量与发布统计一致",
  f"{TOT['shops']} 家店铺" in home and f"{TOT['offers']} 条报价" in home,
  f"期望 {TOT['shops']}/{TOT['offers']}")
# v2.14：没有正式最低价就没有 verified_url，也就没有「去商家购买」按钮
_N_WITH_URL = sum(1 for p in _PD["products"] if p.get("verified_url"))
t("去商家购买按钮数 == 有直达链接的产品数（v2.10 行为未被破坏）",
  home.count("去商家购买") == _N_WITH_URL, f"{home.count('去商家购买')} vs {_N_WITH_URL}")

print(f"\n== {len(PASS)}/{len(PASS)+len(FAIL)} 通过 ==")
sys.exit(1 if FAIL else 0)
