"""
链动小铺（ldxp / wzyp.cn）适配器 —— 原站收录量最大的平台。

## 2026-11-21 打通：走公开 JSON 接口，不再扒 HTML

v2.9 及以前这里是三级 HTML 策略（内嵌 JSON → /item/ 链接 → 正则兜底），
当时的结论是「云端机房 IP 撞阿里云 WAF 滑块，直连拿不到数据」。2026-11-21 复测推翻：

- 该站也是**鲸商城PRO 体系**（同 16688），前端是 Vue SPA，数据走公开 JSON 接口；
- 从**住宅网络**直连（裸 urllib、无指纹伪装、无代理）**不触发任何验证挑战**，
  只有极少数店铺（样本 25 家里的 1 家）返回 ESA「网站防火墙」403，属店铺级拦截；
- 之前的失败是**接口契约没摸对**，不是防护打不过。

契约（从前端 chunk `assets/index.32beeed8.js` 反解 + 实测验证）：

    POST https://wzyp.cn/shopApi/Shop/goodsList
    {"token": 店铺码, "keywords": "", "category_id": 0, "goods_type": "card",
     "current": 页码(从1起), "pageSize": 每页条数(100 可用)}

    返回 data.total（全店商品数）+ data.list[]，每条含：
      goods_key / link（商品页 URL）/ name / price / market_price
      category{id,name} / extend.stock_count（库存）/ user{token,nickname}

    另有 POST /shopApi/Shop/info {"token": 店铺码}
      返回 nickname / sell_count / deposit_money / create_time / auth_status /
      card_count / goods_count / custom_status（信誉字段与商品数核对都靠它）

三个必须记住的坑（第一次接的人一定会踩）：
1. **`goods_type` 必须是 `"card"`**。站点自己的页面 bundle 里硬编码的是 `"article"`，
   照抄过来全站返回 total=0；合法值是 card / article / resource / equity。
2. **`category_id` 必须是 `0`（全部）**，传 `-1` 同样静默返回 0 条（不报错）。
3. **分页参数是 `current` / `pageSize`**，不是 `page` / `limit`；写错会被忽略，
   于是永远只拿到第一页且 total 正常——静默截断。

## 抓取纪律
只抓公开商品页、每小时一轮、限速 1.5s（基类默认）。不要调激进。
"""
from __future__ import annotations
import gzip, http.client, json, math, time, urllib.error, urllib.request
from .base import BaseAdapter

API_BASE = "https://wzyp.cn"


class LdxpAdapter(BaseAdapter):
    platform = "ldxp"
    base = API_BASE
    min_interval = 1.5
    page_size = 100
    max_pages = 30          # 单店上限，与 shopapi 适配器口径一致
    # 人工逃生阀：接口彻底不可用时才手动置 True，退回 v2.9 的 HTML 三级策略。
    # 默认关——静默降级会把「契约变了」伪装成「抓到了」，是最难查的一类事故。
    use_html_fallback = False

    # ---------- 基础设施 ----------

    @staticmethod
    def _token(shop: dict) -> str:
        no = shop.get("shop_no") or shop["url"].rstrip("/").rsplit("/", 1)[-1]
        return str(no).strip()

    def _post(self, path: str, payload: dict) -> dict:
        """POST JSON。与 shopapi 适配器同款：gzip 传输 + 3 次重试。

        403/404 不重试——实测那是 ESA 防火墙给的店铺级拦截页（内容为「网站防火墙」
        HTML），重试只会加重对方负担，直接抛错让主程序保留该店旧数据。
        """
        last_err = None
        for attempt in range(3):
            self._throttle()
            req = urllib.request.Request(
                self.base + path,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "Accept-Encoding": "gzip",
                         "Accept": "application/json, text/plain, */*",
                         "Origin": self.base,
                         "Referer": f"{self.base}/shop/{payload.get('token', '')}",
                         "User-Agent": "Mozilla/5.0 (compatible; PriceComparePrototype/0.3)"},
                method="POST")
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    raw = resp.read()
                    if resp.headers.get("Content-Encoding") == "gzip":
                        raw = gzip.decompress(raw)
                    return json.loads(raw.decode("utf-8", errors="replace"))
            except urllib.error.HTTPError as e:
                if e.code in (403, 404):
                    raise RuntimeError(
                        f"ldxp_blocked: {payload.get('token')} HTTP {e.code}"
                        "（ESA 防火墙 / 店铺不可访问，保留旧数据）") from e
                last_err = e
            except (http.client.IncompleteRead, json.JSONDecodeError, OSError) as e:
                last_err = e
        raise last_err if last_err else RuntimeError("ldxp_post_failed")

    # ---------- 主流程 ----------

    def fetch_shop(self, shop: dict) -> list[dict]:
        token = self._token(shop)
        try:
            offers, raw_count, total = self._from_api(token)
        except RuntimeError:
            # 不做静默降级：契约变了就该炸，让主程序保留旧数据。
            # 只有在人工显式打开 use_html_fallback 时，才退回 v2.9 的 HTML 三级策略。
            if not self.use_html_fallback:
                raise
            html = self.fetch_text(shop["url"])
            return (self._from_embedded_json(html, shop)
                    or self._from_item_links(html, shop)
                    or self._from_regex(html, shop))

        # 空结果必须分清「真没货」和「契约又变了」：
        # 后者若当成功返回 []，会让 replace_offers 把整店旧数据刷成空表。
        if raw_count == 0:
            card_count = self._probe_goods_count(token)
            if card_count:
                raise RuntimeError(
                    f"ldxp_contract_changed: 接口声明 {card_count} 件商品，"
                    "实际返回 0 条——参数口径可能变了，保留旧数据")
        if total is not None and raw_count != total:
            raise RuntimeError(
                f"ldxp_pagination_incomplete: 已取 {raw_count} 条，接口声明 total={total}")
        return offers

    def _from_api(self, token: str):
        offers, page, total = [], 1, None
        raw_count = 0
        while page <= self.max_pages:
            data = self._post("/shopApi/Shop/goodsList", {
                "token": token, "keywords": "", "category_id": 0,
                "goods_type": "card", "current": page, "pageSize": self.page_size})
            if data.get("code") not in (1, "1"):
                raise RuntimeError(f"ldxp_api_error: {data.get('msg')!r}")
            d = data.get("data") or {}
            items = d.get("list") or []
            raw_count += len(items)

            for it in items:
                offer = self._to_offer(it, token)
                if offer:
                    offers.append(offer)

            t = d.get("total")
            if t is not None:
                if total is None:
                    total = int(t)
                elif int(t) != total:
                    # 多页 total 互相矛盾 → 数据不可信，保留旧数据（同 shopapi v2.4 口径）
                    raise RuntimeError(
                        f"ldxp_pagination_inconsistent: total 前后不一致 {total} vs {t}")
            if not items or len(items) < self.page_size:
                break
            if total is not None and raw_count >= total:
                break
            page += 1
        if page > self.max_pages:
            raise RuntimeError(
                f"ldxp_pagination_truncated: 已取 {raw_count} 条，total={total}，"
                f"触及 {self.max_pages} 页上限")
        return offers, raw_count, total

    @staticmethod
    def _to_offer(it: dict, token: str) -> dict | None:
        name = str(it.get("name") or "").strip()
        if not name:
            return None
        try:
            price = float(it.get("price"))
        except (TypeError, ValueError):
            return None
        # 验价在适配器层就做（v2.2/v2.3 口径）：非有限数、非正数一律不进
        if not math.isfinite(price) or price <= 0:
            return None
        ext = it.get("extend") or {}
        try:
            stock = int(float(ext.get("stock_count", 0) or 0))
        except (TypeError, ValueError):
            stock = 0
        # 商品页直链优先用接口给的 link（实测形如 https://wzyp.cn/item/yarzbv），
        # 缺省再用 goods_key 拼——不能回退成店铺页，购买直达会落错地方（v2.9 口径）
        key = str(it.get("goods_key") or "").strip()
        url = str(it.get("link") or "").strip()
        if not url and key:
            url = f"{API_BASE}/item/{key}"
        return {"raw_name": name, "price": price,
                "stock": max(stock, 0), "url": url or f"{API_BASE}/shop/{token}"}

    # ---------- 历史 HTML 策略（保留作逃生阀与回归基线，v2.9 原样） ----------

    def _from_embedded_json(self, html: str, shop: dict) -> list[dict]:
        import re
        m = re.search(r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
        if not m:
            return []
        try:
            data = json.loads(m.group(1))
        except Exception:
            return []
        offers = []

        def item_url(node):
            for k in ("goods_url", "item_url", "detail_url", "url", "link"):
                v = node.get(k)
                if isinstance(v, str) and "/item/" in v:
                    return v if v.startswith("http") else API_BASE + (
                        v if v.startswith("/") else "/" + v)
            for k in ("goods_key", "item_code", "goods_code", "key", "code"):
                v = node.get(k)
                if isinstance(v, (str, int)) and str(v) and not str(v).isdigit() \
                        and re.fullmatch(r"[A-Za-z0-9_-]{2,64}", str(v)):
                    return f"{API_BASE}/item/{v}"
            return shop["url"]

        def walk(node):
            if isinstance(node, dict):
                name = node.get("name") or node.get("title") or node.get("goods_name")
                price = node.get("price") or node.get("sell_price")
                if name and price is not None:
                    try:
                        p = float(price)
                        if math.isfinite(p) and p > 0:
                            offers.append({
                                "raw_name": str(name), "price": p,
                                "stock": int(node.get("stock", node.get("inventory", 1)) or 0),
                                "url": item_url(node)})
                    except Exception:
                        pass
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)
        walk(data)
        return offers

    def _from_item_links(self, html: str, shop: dict) -> list[dict]:
        import re
        from .base import PRICE_RE, STOCK_RE
        item_codes = sorted(set(re.findall(r"/item/([A-Za-z0-9_-]+)", html)))
        offers = []
        for code in item_codes[:100]:  # 单店上限，防失控
            url = f"{API_BASE}/item/{code}"
            try:
                page = self.fetch_text(url)
            except Exception:
                continue
            title_m = re.search(r"<title>(.*?)</title>", page, re.S)
            price_m = PRICE_RE.search(page)
            if not (title_m and price_m):
                continue
            stock_m = STOCK_RE.search(page)
            offers.append({
                "raw_name": re.sub(r"\s+", " ", title_m.group(1)).strip(),
                "price": float(price_m.group(1)),
                "stock": int(stock_m.group(1)) if stock_m else 1,
                "url": url})
        return offers

    def _from_regex(self, html: str, shop: dict) -> list[dict]:
        import re
        offers = []
        for name, price in re.findall(
                r'(Gemini|ChatGPT|Claude|Grok|Cursor)[^<]{0,60}?[¥￥]\s*([0-9.]+)', html, re.I):
            offers.append({"raw_name": name, "price": float(price), "stock": 1, "url": shop["url"]})
        return offers

    # ---------- 信誉字段 ----------

    def _info(self, token: str) -> dict:
        data = self._post("/shopApi/Shop/info", {"token": token})
        return data.get("data") or {}

    def _probe_goods_count(self, token: str) -> int:
        try:
            info = self._info(token)
            return int(info.get("card_count") or 0)
        except Exception:
            return 0

    def fetch_shop_meta(self, shop: dict) -> dict:
        """信誉字段。字段口径对齐 shopapi.fetch_shop_meta，供 upsert 复用。

        ldxp 的 info 接口给的是真数字（sell_count=3680、deposit_money=100），
        没有「706人付款」那种文案，所以直接取整；create_time 换算成入驻月数。
        """
        try:
            token = self._token(shop)
            d = self._info(token)

            def _num(x, cast):
                try:
                    return cast(float(x))
                except (TypeError, ValueError):
                    return None

            joined = None
            ct = _num(d.get("create_time"), int)
            if ct:
                joined = max(int((time.time() - ct) / 86400 / 30), 0)
            return {
                "name": d.get("nickname") or None,
                # 该接口没有「人付款」文案，销量是纯数字；文案留空由展示层决定
                "sales_text": (f"{int(d['sell_count'])}单" if d.get("sell_count") else None),
                "sales_count": _num(d.get("sell_count"), int),
                "joined_months": joined,
                "deposit": _num(d.get("deposit_money"), float),
                "auth_type": _num(d.get("auth_status"), int),
                "goods_count": _num(d.get("card_count"), int),
            }
        except Exception:
            return {}
