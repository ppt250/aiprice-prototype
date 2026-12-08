"""
通用适配器：自建站 / 其它小平台用。
思路：找页面里所有商品链接（a 标签文本带价格的），提名称+价格+链接。
精度不如专用适配器，但能先把长尾店铺收进来，后续再逐个升级成专用适配器。
"""
from __future__ import annotations
import re
from .base import BaseAdapter, PRICE_RE, STOCK_RE

class GenericAdapter(BaseAdapter):
    platform = "generic"

    def fetch_shop(self, shop: dict) -> list[dict]:
        html = self.fetch_text(shop["url"])
        offers, seen = [], set()
        for href, text in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html, re.S | re.I):
            clean = re.sub(r"<[^>]+>", " ", text)
            clean = re.sub(r"\s+", " ", clean).strip()
            pm = PRICE_RE.search(clean)
            if not pm or len(clean) < 4 or clean in seen:
                continue
            seen.add(clean)
            sm = STOCK_RE.search(clean)
            offers.append({
                "raw_name": PRICE_RE.sub("", clean).strip(" -·|"),
                "price": float(pm.group(1)),
                "stock": int(sm.group(1)) if sm else 1,
                "url": href if href.startswith("http") else shop["url"].rstrip("/") + "/" + href.lstrip("/")})
        return offers
