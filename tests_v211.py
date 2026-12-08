#!/usr/bin/env python3
"""v2.11 回归：ldxp 通道改走公开 JSON 接口（2026-11-21 打通）。

覆盖三件事：
1. 契约正确性——参数名/取值写错会静默返回 0 条，所以参数必须被钉死；
2. 失败必须响——403 店铺级拦截、total 矛盾、契约漂移（声明有货却返回 0 条）
   都要抛错让主程序保留旧数据，不能伪装成「抓到 0 条」；
3. 单条转换的验价与链接口径（沿用 v2.2/v2.3/v2.9 的复审结论）。
"""
import os, sys, tempfile, urllib.error
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["PRICE_DB"] = os.path.join(tempfile.mkdtemp(), "t.db")

PASS, FAIL = [], []
def t(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" | {extra}" if extra and not cond else ""))

import adapters.ldxp as ldxp_mod
from adapters.ldxp import LdxpAdapter

SHOP = {"id": "ldxp-S1", "shop_no": "S1", "url": "https://wzyp.cn/shop/S1"}


class Stub:
    """按 path 路由的假 _post，同时记录调用参数，用于钉住接口契约。"""

    def __init__(self, pages=None, info=None, code=1):
        self.pages = pages if pages is not None else []
        self.info = info
        self.code = code
        self.calls = []

    def __call__(self, path, payload):
        self.calls.append((path, dict(payload)))
        if path == "/shopApi/Shop/info":
            return {"code": 1, "msg": "success", "data": self.info or {}}
        cur = int(payload.get("current") or 1)
        page = self.pages[cur - 1] if cur - 1 < len(self.pages) else {"total": 0, "list": []}
        return {"code": self.code, "msg": "success" if self.code == 1 else "店铺链接不存在",
                "data": page}


def mk(stub, page_size=None, max_pages=None):
    ad = LdxpAdapter()
    ad._post = stub
    if page_size: ad.page_size = page_size
    if max_pages: ad.max_pages = max_pages
    return ad


def item(name="商品A", price=1.0, key="abc", link=None, stock=5):
    it = {"name": name, "price": price, "goods_key": key,
          "extend": {"stock_count": stock}}
    if link is not None:
        it["link"] = link
    return it


# --- 店铺码提取 ---
t("token 取 shop_no", LdxpAdapter._token(SHOP) == "S1")
t("token 从 URL 末段取", LdxpAdapter._token({"url": "https://wzyp.cn/shop/XYZ/"}) == "XYZ")

# --- 契约参数必须钉死（写错会静默返回 0 条）---
st = Stub([{"total": 1, "list": [item()]}])
offers = mk(st).fetch_shop(SHOP)
p = st.calls[0][1]
t("契约 goods_type 必须是 card", p.get("goods_type") == "card", str(p))
t("契约 category_id 必须是 0", p.get("category_id") == 0, str(p))
t("契约分页参数是 current/pageSize", "current" in p and "pageSize" in p, str(p))
t("契约不得出现 page/limit", "page" not in p and "limit" not in p, str(p))
t("契约 token 正确", p.get("token") == "S1", str(p))
t("有货时不额外查 info（省一次请求）", len(st.calls) == 1, str(st.calls))

# --- 单条转换：验价过滤 ---
t("空名丢弃", LdxpAdapter._to_offer(item(name="  "), "S1") is None)
t("价格非数字丢弃", LdxpAdapter._to_offer(item(price="abc"), "S1") is None)
t("负价丢弃（负数是 truthy，历史 P1）", LdxpAdapter._to_offer(item(price=-3), "S1") is None)
t("0 元丢弃", LdxpAdapter._to_offer(item(price=0), "S1") is None)
t("inf 丢弃", LdxpAdapter._to_offer(item(price=float("inf")), "S1") is None)
t("NaN 丢弃", LdxpAdapter._to_offer(item(price=float("nan")), "S1") is None)

# --- 单条转换：链接口径 ---
o = LdxpAdapter._to_offer(item(link="https://wzyp.cn/item/zz"), "S1")
t("优先用接口 link", o and o["url"] == "https://wzyp.cn/item/zz", str(o))
o = LdxpAdapter._to_offer(item(key="kk9"), "S1")
t("无 link 用 goods_key 拼商品页", o and o["url"] == "https://wzyp.cn/item/kk9", str(o))
o = LdxpAdapter._to_offer({"name": "x", "price": 2.0, "extend": {}}, "S1")
t("都没有才回退店铺页", o and o["url"] == "https://wzyp.cn/shop/S1", str(o))

# --- 单条转换：库存 ---
t("库存字符串可解析", LdxpAdapter._to_offer(item(stock="12"), "S1")["stock"] == 12)
t("库存缺失按 0", LdxpAdapter._to_offer({"name": "x", "price": 2.0}, "S1")["stock"] == 0)
t("库存负数归 0", LdxpAdapter._to_offer(item(stock=-5), "S1")["stock"] == 0)

# --- 分页 ---
st = Stub([{"total": 3, "list": [item("a", 1, "k1"), item("b", 2, "k2")]},
           {"total": 3, "list": [item("c", 3, "k3")]}])
offs = mk(st, page_size=2).fetch_shop(SHOP)
t("两页拼接取全", len(offs) == 3, str([x["raw_name"] for x in offs]))
t("第二页 current=2", st.calls[1][1].get("current") == 2, str(st.calls[-1]))

st = Stub([{"total": 3, "list": [item("a", 1, "k1"), item("b", 2, "k2")]},
           {"total": 5, "list": [item("c", 3, "k3")]}])
try:
    mk(st, page_size=2).fetch_shop(SHOP); ok = False
except RuntimeError as e:
    ok = "pagination_inconsistent" in str(e)
t("多页 total 矛盾抛错", ok)

st = Stub([{"total": 5, "list": [item("a", 1, "k1"), item("b", 2, "k2")]}])
try:
    mk(st, page_size=2, max_pages=1).fetch_shop(SHOP); ok = False
except RuntimeError as e:
    ok = "pagination_truncated" in str(e)
t("触页上限且未取全抛错", ok)

st = Stub([{"total": 9, "list": [item("a", 1, "k1")]}])
try:
    mk(st, page_size=2).fetch_shop(SHOP); ok = False
except RuntimeError as e:
    ok = "pagination_incomplete" in str(e)
t("条数与 total 不符抛错", ok)

# --- 空结果：真没货 vs 契约漂移 ---
st = Stub([{"total": 0, "list": []}], info={"card_count": 0})
t("真没货返回空表", mk(st).fetch_shop(SHOP) == [])

st = Stub([{"total": 0, "list": []}], info={"card_count": 74})
try:
    mk(st).fetch_shop(SHOP); ok = False
except RuntimeError as e:
    ok = "contract_changed" in str(e)
t("声明有货却返回 0 条 → 抛错保留旧数据", ok)

st = Stub([{"total": 0, "list": []}], info={"card_count": 3})
try:
    mk(st).fetch_shop(SHOP); ok = False
except RuntimeError as e:
    ok = "ldxp_contract_changed" in str(e)
t("契约漂移不改写 error 语义", ok)

# --- code 非 1 ---
st = Stub([{"total": 0, "list": []}], code=0)
try:
    mk(st).fetch_shop(SHOP); ok = False
except RuntimeError as e:
    ok = "api_error" in str(e)
t("code≠1 抛 api_error", ok)

# --- 403 店铺级拦截：不重试、直接抛 ---
_real_open = ldxp_mod.urllib.request.urlopen
_attempts = {"n": 0}


def fake_403(req, timeout=None):
    _attempts["n"] += 1
    raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, None)


ldxp_mod.urllib.request.urlopen = fake_403
try:
    ad = LdxpAdapter()
    try:
        ad._post("/shopApi/Shop/goodsList", {"token": "S1"}); ok = False
    except RuntimeError as e:
        ok = "ldxp_blocked" in str(e)
    t("403 抛 ldxp_blocked", ok)
    t("403 不重试（只请求 1 次）", _attempts["n"] == 1, f"attempts={_attempts['n']}")
finally:
    ldxp_mod.urllib.request.urlopen = _real_open

# --- 信誉字段映射 ---
st = Stub([{"total": 1, "list": [item()]}], info={
    "nickname": "52XUEAI", "sell_count": 1148, "deposit_money": 300,
    "create_time": 1780886366, "auth_status": 2, "card_count": 74})
meta = mk(st).fetch_shop_meta(SHOP)
t("信誉-店名", meta.get("name") == "52XUEAI", str(meta))
t("信誉-销量", meta.get("sales_count") == 1148, str(meta))
t("信誉-保证金", meta.get("deposit") == 300.0, str(meta))
t("信誉-认证状态", meta.get("auth_type") == 2, str(meta))
t("信誉-商品数", meta.get("goods_count") == 74, str(meta))
t("信誉-入驻月数为非负整数", isinstance(meta.get("joined_months"), int)
  and meta["joined_months"] >= 0, str(meta))


class Boom:
    def __call__(self, path, payload):
        raise RuntimeError("network down")


ad = LdxpAdapter(); ad._post = Boom()
t("info 失败时信誉返回空 dict（不阻断抓取）", ad.fetch_shop_meta(SHOP) == {})

print(f"\n== {len(PASS)}/{len(PASS)+len(FAIL)} 通过 ==")
sys.exit(1 if FAIL else 0)
