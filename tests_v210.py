#!/usr/bin/env python3
"""v2.10 回归：部署验收项（首页「去商家购买」直达 / 环境变量启动 / 默认库）。
- 验收第 2 条：首页每个产品最低价同行必须有「去商家购买」，且 href 等于该产品的
  verified_url（与分类页同一条商家商品页）。
- 防回归：按钮不得挤进价格格——价格格可见文本必须仍是「¥价+规格」，否则
  publish.py --check 的逐格核对会失守（v2.10 首次实现就踩过这个坑）。
- 链接安全：verified_url 为伪协议时按钮不渲染（不绕过 v2.9 safe_url）。
- 部署契约：PORT 环境变量决定端口、BIND 决定绑定地址、未设 PRICE_DB 时默认包内 real.db。
"""
import json
import os, sys, tempfile, re, shutil
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

PASS, FAIL = [], []
def t(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" | {extra}" if extra and not cond else ""))

ROOT = os.path.dirname(os.path.abspath(__file__))
# 本文件测真实数据页，但**绝不**直接打开发布库：先复制一份到临时目录再跑。
# v2.10 踩过的坑——直接用 PRICE_DB 指向 data/real.db 跑其它测试，测试夹具
# （smeta / fakeplat）会被写进真实库，133 家变 136 家、快照多出 62 条。
_TMPDB = os.path.join(tempfile.mkdtemp(), "real.db")
shutil.copy2(os.path.join(ROOT, "data", "real.db"), _TMPDB)
os.environ["PRICE_DB"] = _TMPDB

import server, json

# --- 1. 真实发布页：每个产品都有直达按钮，且链接与统计层一致 ---
stats = json.load(open(os.path.join(ROOT, "publish_data.json"), encoding="utf-8"))
home = server.home({}).decode("utf-8")
prods = stats["products"]
n_btn = home.count("去商家购买")
n_url = len([p for p in prods if p.get("verified_url")])
t("首页按钮数 = 有链接产品数", n_btn == n_url, f"按钮 {n_btn} vs 产品 {n_url}")

rows = [r for r in re.findall(r"<tr>(.*?)</tr>", home, re.S) if "<td>" in r]
def cells(r):
    return re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)
row_map = {re.sub(r"<[^>]+>", "", cells(r)[0]).strip(): cells(r) for r in rows if cells(r)}

for p in prods:
    got = row_map.get(p["product"])
    if got is None:
        t(f"{p['product']}：首页有该行", False)
        continue
    hrefs = re.findall(r"href='([^']+)'", got[6]) if len(got) > 6 else []
    # v2.14：产品可能没有正式最低价（如普通 Grok 只剩待复核），此时 verified_url
    # 为空、页面渲染占位 '#'，不该判失败；有值的必须原样出现在操作列。
    if p.get("verified_url"):
        t(f"{p['product']}：直达链接 = verified_url",
          p["verified_url"] in hrefs, f"{hrefs} vs {p['verified_url']}")
    else:
        t(f"{p['product']}：无正式最低价时不给直达按钮（不伪造链接）",
          all(not h.startswith("http") for h in hrefs), str(hrefs))
    # 价格格不得被按钮污染（--check 逐格核对的前提）
    price_txt = re.sub(r"<[^>]+>", "", got[1]).strip()
    t(f"{p['product']}：价格格文本纯净",
      "去商家购买" not in price_txt
      and (price_txt.startswith("¥") or price_txt.startswith("—")), price_txt)

# 抽查（交接文档指定的两个产品）：v2.14 起不再硬编码商品 ID——数据重抓后最低价
# 商品会变，硬编码 ID 只会制造假失败。改为核对「链接与发布统计里的 verified_url 一致」。
_pd = json.loads(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "publish_data.json"), encoding="utf-8").read())
for _slug in ("gemini-pro", "chatgpt-plus"):
    _p = next((x for x in _pd["products"] if x["slug"] == _slug), None)
    _url = (_p or {}).get("verified_url")
    t(f"抽查 {_slug} 直达链接与统计一致",
      bool(_url) and _url in home, f"{_url}")

# --- 2. 链接安全：非法 URL 不出按钮 ---
t("safe_url 口径未被绕过（javascript: 不渲染）",
  server._buy_link("javascript:alert(1)") == "" and server._buy_link(None) == "")
t("合法链接带 target=_blank 与 noopener",
  "target='_blank'" in server._buy_link("https://a.example/g/1")
  and "noopener" in server._buy_link("https://a.example/g/1"))

# --- 3. 部署契约：默认库 / 端口与绑定 ---
src = open(os.path.join(ROOT, "server.py"), encoding="utf-8").read()
t("未设 PRICE_DB 时默认 data/real.db", 'data", "real.db' in src.replace("'", '"'))
t("端口读 PORT 环境变量", 'os.environ.get("PORT")' in src)
t("默认绑定 0.0.0.0，可 BIND 覆盖", 'os.environ.get("BIND", "0.0.0.0")' in src)

print(f"\n== {len(PASS)}/{len(PASS)+len(FAIL)} 通过 ==")
sys.exit(1 if FAIL else 0)
