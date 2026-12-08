#!/usr/bin/env python3
"""
店铺发现 —— 把种子名单从 1 家扩到上千家的关键模块。

原理（2026-11-20 实测验证）：
比价站 aiprice.club 的公开 sitemap-shops.xml（给搜索引擎用的）列了它收录的
全部店铺页，共 1,313 家。slug 格式是 平台-店铺码，如 ldxp-bop1wkbd，
店铺码大写后就是原平台店铺地址，已逐个抽验：
  ldxp-<code>  -> https://wzyp.cn/shop/<CODE>            （链动小铺，926 家）
  16688-<code> -> https://www.16688.com.cn/shop/<CODE>   （167 家）
  catfk-<code> -> https://catfk.com/shop/<CODE>          （云猫寄售/鲸商城，99 家）
  其余长尾     -> 自建站，保留 aiprice 店铺页作索引，逐个适配（约 121 家）

注意边界：这里只用公开 sitemap 做“发现”，不复制 aiprice 的价格数据；
所有价格都由本爬虫回原店铺现抓。这和原站用商家提交做发现是等价的冷启动办法，
名单跑起来后应逐步换成自己积累/商家提交的名单，不长期依赖同行 sitemap。

用法：python3 discover.py  -> 生成 shops_full.json
"""
from __future__ import annotations
import json, re, urllib.request
from pathlib import Path
from collections import Counter

SITEMAP = "https://aiprice.club/sitemap-shops.xml"
ROOT = Path(__file__).parent

PLATFORM_MAP = {
    "ldxp":  ("ldxp",  "https://wzyp.cn/shop/{CODE}"),
    "16688": ("shopapi_16688", "https://www.16688.com.cn/shop/{CODE}"),
    "catfk": ("shopapi_catfk", "https://catfk.com/shop/{CODE}"),
}

def main():
    req = urllib.request.Request(SITEMAP, headers={"User-Agent": "Mozilla/5.0 (PriceComparePrototype discover)"})
    xml = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", errors="replace")
    locs = re.findall(r"<loc>([^<]+)</loc>", xml)
    shops, skipped = [], Counter()
    for loc in locs:
        if "/market/shop/" not in loc:
            continue
        slug = loc.rsplit("/", 1)[-1]
        prefix, _, code = slug.partition("-")
        if prefix in PLATFORM_MAP and code:
            platform, tpl = PLATFORM_MAP[prefix]
            shops.append({"id": slug, "name": slug, "platform": platform,
                          "shop_no": code.upper(), "url": tpl.format(CODE=code.upper())})
        else:
            skipped[prefix] += 1
            shops.append({"id": slug, "name": slug, "platform": "selfhosted",
                          "shop_no": "", "url": loc})
    out = {"_说明": "discover.py 从公开 sitemap 生成的全量种子名单。name 暂用 slug，首次抓到店铺详情后回填真实店名。",
           "_counts": dict(Counter(s["platform"] for s in shops)), "shops": shops}
    (ROOT / "shops_full.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"sitemap 共 {len(locs)} 条，店铺 {len(shops)} 家")
    print("平台分布：", dict(Counter(s["platform"] for s in shops)))
    print("长尾自建站前缀（未映射）：", skipped.most_common(10))
    print("已写 shops_full.json")

if __name__ == "__main__":
    main()
