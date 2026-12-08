"""
鲸商城PRO 系统适配器 —— 16688 / catfk 等平台共用同一套系统。

2026-11-20 实测（云端直连，无需登录、无验证码）：
前端是 Vue SPA，数据走公开 JSON 接口：
  POST {base}/shopApi/shop/detail  {"shop_no": "LABIXIAOXIN"}  -> 店名、销量、入驻时长
  POST {base}/shopApi/goods/list   {"shop_no": "...", "page":1, "page_size":50}
    -> list[]: name / price / stock_available_quantity(-1=不限量) / goods_no / delivery_method
一个接口拿全店商品，不用逐个进商品页，这是三个平台里最好抓的一个。

平台状态：
- 16688.com.cn：已实测跑通（蜡笔小新店 35 条商品）
- catfk.com：同系统，但 goods 接口在懒加载 chunk 里，路径未核实；
  本适配器先按同路径试，失败会抛错由主程序跳过并保留旧数据，不会拖垮整轮。
"""
from __future__ import annotations
import json, urllib.request
from .base import BaseAdapter

class ShopApiAdapter(BaseAdapter):
    platform = "shopapi"
    base = ""          # 子类填域名
    min_interval = 1.0

    def _post(self, path: str, payload: dict) -> dict:
        # gzip 压缩传输（65KB -> 13KB）+ 最多重试 3 次：
        # 实测不压缩时大店铺响应经常 IncompleteRead 截断，重试+gzip 后稳定。
        import gzip, http.client
        last_err = None
        for attempt in range(3):
            self._throttle()
            req = urllib.request.Request(
                self.base + path,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "Accept-Encoding": "gzip",
                         "User-Agent": "Mozilla/5.0 (compatible; PriceComparePrototype/0.2)"},
                method="POST")
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    raw = resp.read()
                    if resp.headers.get("Content-Encoding") == "gzip":
                        raw = gzip.decompress(raw)
                    return json.loads(raw.decode("utf-8", errors="replace"))
            except (http.client.IncompleteRead, json.JSONDecodeError, OSError) as e:
                last_err = e
                continue
        raise last_err

    def fetch_shop(self, shop: dict) -> list[dict]:
        shop_no = shop.get("shop_no") or shop["url"].rstrip("/").rsplit("/", 1)[-1]
        # v2.1：循环翻页直到取全（旧实现只取第一页 100 条，大店静默丢商品，审核 P1）；
        # 库存兼容字符串 "-1"（旧实现 int("-1")=-1 会被误判缺货，审核复现）。
        offers, page, total, last_full = [], 1, None, False
        while page <= 30:
            data = self._post("/shopApi/goods/list",
                              {"shop_no": shop_no, "page": page, "page_size": 100})
            d = data.get("data") or {}
            items = d.get("list") or []
            for it in items:
                try:
                    stock = int(float(it.get("stock_available_quantity", 1)))
                except (TypeError, ValueError):
                    stock = 0
                offers.append({
                    "raw_name": str(it.get("name", "")).strip(),
                    "price": float(it.get("price", 0) or 0),
                    # -1 表示不限量库存，按有货处理，记一个大数
                    "stock": 9999 if stock == -1 else max(stock, 0),
                    "url": f"{self.base}/goods/{it.get('goods_no','')}"})
            # v2.4：total 固化——只认第一个非空值。v2.3 每页覆盖，后续页缺 total
            # 就把已知的 350 冲成 None、完整性检查整体失效（ChatGPT v2.3 复审 P1）；
            # 多页 total 互相矛盾同样不可信，直接抛错保留旧数据。
            t = d.get("total")
            if t is not None:
                if total is None:
                    total = t
                elif int(t) != int(total):
                    raise RuntimeError(
                        f"pagination_inconsistent: total 前后不一致 {total} vs {t}")
            last_full = len(items) >= 100
            if not items or len(items) < 100 or (total is not None and len(offers) >= int(total)):
                break
            page += 1
        # v2.2：触及 30 页上限且明显没取全（total 未达或末页仍满页）= 静默截断，
        # 必须抛错让主程序保留旧数据，绝不把残缺结果当完整刷新（复审 P1）。
        if page > 30 and ((total is not None and len(offers) < int(total)) or last_full):
            raise RuntimeError(
                f"pagination_truncated: 已取 {len(offers)} 条，total={total}，触及 30 页上限")
        # v2.3：接口给了 total 就必须核对累计数——短页提前 break 不等于抓全
        # （v2.2 复审 P1 实测：total=350、第 2 页短页 50 条，150 条被当完整结果）。
        # v2.4：双向核对——多于 total 同样是数据不可信（页间重叠/口径漂移）。
        if total is not None and len(offers) != int(total):
            raise RuntimeError(
                f"pagination_incomplete: 已取 {len(offers)} 条，接口声明 total={total}，数量不符")
        return [o for o in offers if o["raw_name"] and o["price"] > 0]

    def fetch_shop_name(self, shop: dict) -> str | None:
        try:
            shop_no = shop.get("shop_no") or shop["url"].rstrip("/").rsplit("/", 1)[-1]
            data = self._post("/shopApi/shop/detail", {"shop_no": shop_no})
            return (data.get("data") or {}).get("name")
        except Exception:
            return None

    def fetch_shop_meta(self, shop: dict) -> dict:
        """T6 信誉字段：detail 接口的 merchant 段本来就返回销量/入驻月数/保证金/认证，
        之前一个都没采。2026-11-20 实测字段：merchant.sales_count_text（如"706人付款"）、
        joined_months、deposit_money、auth_type。采不到就返回空 dict，不阻断抓取。"""
        import re
        try:
            shop_no = shop.get("shop_no") or shop["url"].rstrip("/").rsplit("/", 1)[-1]
            data = self._post("/shopApi/shop/detail", {"shop_no": shop_no})
            d = data.get("data") or {}
            m = d.get("merchant") or {}
            sales_text = m.get("sales_count_text") or ""
            # v2.1：销量解析支持小数与「万」（旧正则把「1.2万人付款」误读成 1，两方审核同判）；
            # 信誉数值字段统一类型规范化，字符串保证金会让前台 :g 格式化崩溃（审核点名）。
            mm = re.search(r"([\d,]+(?:\.\d+)?)\s*(万)?", sales_text)
            sales_count = None
            if mm:
                v = float(mm.group(1).replace(",", ""))
                sales_count = int(v * 10000) if mm.group(2) else int(v)
            def _num(x, cast):
                try:
                    return cast(float(x))
                except (TypeError, ValueError):
                    return None
            return {
                # v2.2：接口没返回真实店名时给 None（由 upsert 保留旧值），
                # 不再回退成种子占位名——占位名会盖掉已采到的真实店名（复审 P2）。
                "name": d.get("name") or None,
                "sales_text": sales_text or None,
                "sales_count": sales_count,
                "joined_months": _num(m.get("joined_months"), int),
                "deposit": _num(m.get("deposit_money"), float),
                "auth_type": _num(m.get("auth_type"), int),
            }
        except Exception:
            return {}

class ShopApi16688Adapter(ShopApiAdapter):
    platform = "shopapi_16688"
    base = "https://www.16688.com.cn"

class ShopApiCatfkAdapter(ShopApiAdapter):
    platform = "shopapi_catfk"
    base = "https://catfk.com"
