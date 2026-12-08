"""
适配器基类：一个平台写一个适配器，就能覆盖该平台下所有店铺。
这是原站能扒 1600+ 家店的关键 —— 店铺虽多，模板只有几种。

每个适配器只需实现 fetch_shop(shop) -> list[dict]，
返回字段统一为：raw_name / price / stock / url
归类、清洗、入库都由上层统一做，适配器只管“把页面变成列表”。
"""
from __future__ import annotations
import re, time, urllib.request, urllib.error

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; PriceComparePrototype/0.1; +respect-robots)",
    "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
}

class BaseAdapter:
    platform = "base"
    # 礼貌限速：同一平台两次请求至少间隔这么多秒。原站是每小时一轮，不要调激进。
    min_interval = 1.5

    def __init__(self):
        self._last_request = 0.0

    def _throttle(self):
        wait = self.min_interval - (time.time() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.time()

    def fetch_text(self, url: str, timeout: int = 15) -> str:
        self._throttle()
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            charset = resp.headers.get_content_charset() or "utf-8"
            return resp.read().decode(charset, errors="replace")

    def fetch_shop(self, shop: dict) -> list[dict]:
        raise NotImplementedError

# 通用价格/库存提取（给 generic 适配器和兜底用）
PRICE_RE = re.compile(r"[¥￥]\s*([0-9]+(?:\.[0-9]{1,2})?)")
STOCK_RE = re.compile(r"(?:库存|stock)[^0-9]{0,6}([0-9]+)", re.I)
