"""SQLite 存储 v2（三方讨论共识修订，2026-11-20）。

按共识提前落地的 T4/T6/T7 基础件：
- offer_snapshots：每次刷新追加快照，不再只有覆盖式当前表（历史价格的地基）
- shops 信誉字段（T6）：销量/入驻月数/保证金/认证类型，接口本来就返回，顺手入库
- crawl_logs + source_status（T7）：每轮抓取留痕，数据源健康可查、页面可降级展示
- offers 增加 period（周期）与 confidence（置信度分级，T11）
旧库自动迁移（ALTER TABLE 补列），已有数据不丢。
"""
from __future__ import annotations
import sqlite3, time, urllib.parse
from pathlib import Path

import os
DB_PATH = Path(os.environ.get("PRICE_DB", Path(__file__).parent / "data" / "prices.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS shops(
  id TEXT PRIMARY KEY, name TEXT, platform TEXT, url TEXT,
  first_seen INTEGER, last_refresh INTEGER,
  sales_text TEXT, sales_count INTEGER, joined_months INTEGER,
  deposit REAL, auth_type INTEGER
);
CREATE TABLE IF NOT EXISTS offers(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  shop_id TEXT, raw_name TEXT, product_slug TEXT, product_name TEXT,
  category TEXT, delivery TEXT, is_standard INTEGER,
  price REAL, stock INTEGER, url TEXT, updated_at INTEGER,
  period TEXT, confidence TEXT, exclude_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_offers_product ON offers(product_slug, price);
CREATE TABLE IF NOT EXISTS offer_snapshots(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  shop_id TEXT, url TEXT, raw_name TEXT, product_slug TEXT,
  price REAL, stock INTEGER, ts INTEGER,
  delivery TEXT, period TEXT, is_standard INTEGER, confidence TEXT
);
CREATE INDEX IF NOT EXISTS idx_snap_slug ON offer_snapshots(product_slug, ts);
CREATE TABLE IF NOT EXISTS crawl_logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  shop_id TEXT, platform TEXT, ts INTEGER, ok INTEGER, offer_count INTEGER, error TEXT
);
CREATE TABLE IF NOT EXISTS source_status(
  platform TEXT PRIMARY KEY, last_try INTEGER, last_ok INTEGER,
  ok_count INTEGER DEFAULT 0, fail_count INTEGER DEFAULT 0
);
"""

_MIGRATE_COLS = [
    ("shops", "sales_text", "TEXT"), ("shops", "sales_count", "INTEGER"),
    ("shops", "joined_months", "INTEGER"), ("shops", "deposit", "REAL"),
    ("shops", "auth_type", "INTEGER"),
    ("offers", "period", "TEXT"), ("offers", "confidence", "TEXT"),
    ("offers", "exclude_reason", "TEXT"),
    ("offer_snapshots", "delivery", "TEXT"), ("offer_snapshots", "period", "TEXT"),
    ("offer_snapshots", "is_standard", "INTEGER"), ("offer_snapshots", "confidence", "TEXT"),
]

def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    # v2.1：WAL + 长 busy_timeout，爬虫写库与前台读并发时不再轻易 database is locked（审核点名）
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.executescript(SCHEMA)
    for table, col, typ in _MIGRATE_COLS:
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
        if col not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
    conn.commit()
    return conn

def upsert_shop(conn, shop: dict):
    """v2.2：改为先读旧行再合并——任一字段传入 None 或空字符串都保留旧值。
    v2.1 只给 name/sales_text 加了 NULLIF，数值字段（joined_months/deposit/auth_type）
    传空字符串仍会覆盖旧值（ChatGPT 复审动态复现）；且种子占位店名可能盖掉已采到的真实店名，
    合并策略统一在这里收口，适配器传什么都不怕。"""
    now = int(time.time())
    old = conn.execute(
        "SELECT name,platform,url,sales_text,sales_count,joined_months,deposit,auth_type "
        "FROM shops WHERE id=?", (shop["id"],)).fetchone()
    keys = ["name", "platform", "url", "sales_text", "sales_count",
            "joined_months", "deposit", "auth_type"]
    merged = {}
    for i, k in enumerate(keys):
        v = shop.get(k)
        if (v is None or v == "") and old is not None:
            v = old[i]
        merged[k] = v
    conn.execute(
        "INSERT INTO shops(id,name,platform,url,first_seen,last_refresh,sales_text,sales_count,"
        "joined_months,deposit,auth_type) VALUES(?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET name=excluded.name,platform=excluded.platform,"
        "url=excluded.url,last_refresh=excluded.last_refresh,sales_text=excluded.sales_text,"
        "sales_count=excluded.sales_count,joined_months=excluded.joined_months,"
        "deposit=excluded.deposit,auth_type=excluded.auth_type",
        (shop["id"], merged["name"], merged["platform"], merged["url"], now, now,
         merged["sales_text"], merged["sales_count"], merged["joined_months"],
         merged["deposit"], merged["auth_type"]))

def safe_url(u) -> str | None:
    """购买直达链接安全校验（v2.9，ChatGPT v2.8 复审 P1 + Gemini 同向备注）：
    只允许 http/https、带主机名、无空白/控制字符的绝对链接；不合法返回
    None——报价的价格照常参与统计，只是不带购买链接。防的是商家把
    `javascript:` 伪协议或含 `)`+空格的串塞进 URL、在公开页注入额外链接。"""
    if not isinstance(u, str):
        return None
    u = u.strip()
    if not u or any(c.isspace() or ord(c) < 32 for c in u):
        return None
    try:
        parts = urllib.parse.urlsplit(u)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return u

def sanitize_offers(offers: list[dict]) -> list[dict]:
    """入库前清洗（v2.2）：同批按 (url, raw_name) 去重 + 丢弃价格非法（<=0/非数值）的报价。
    v2.1 的教训（复审 P1）：去重只在 replace_offers 里做、熔断在去重前计数，
    100 条重复报价能绕过熔断把整店替换成 1 条；ldxp 解析不验价、聚合层也不拦，
    负数价格实测能成为正式最低价。清洗收口到一处，crawler 熔断与入库共用同一份结果。"""
    import math
    seen, out = set(), []
    for o in offers:
        try:
            price = float(o.get("price"))
        except (TypeError, ValueError):
            continue
        # v2.3：非有限价格一并拦——只判 <=0 时 float('inf')/NaN 能混进来，
        # inf 曾实测成为正式最低价「¥inf」（ChatGPT v2.2 复审 P1）。
        # v2.4：合理价格上限下沉到入库清洗——1e20 是有限数，v2.3 只在聚合层排除，
        # 仍会进当前表/快照/详情页（ChatGPT v2.3 复审 P2）。全站统一口径：
        # 0 < price < 1,000,000 才算一条报价（本站商品量级最高千元级，留足余量）。
        if not math.isfinite(price) or price <= 0 or price >= 1_000_000:
            continue
        key = (o.get("url"), o.get("raw_name"))
        if key in seen:
            continue
        seen.add(key)
        # v2.9：URL 入库即归一——不合法（伪协议/含空白等）的置 None，
        # 价格数据保留、只是不产生购买链接（ChatGPT v2.8 复审 P1）。
        o = dict(o)
        o["url"] = safe_url(o.get("url"))
        out.append(o)
    return out

def replace_offers(conn, shop_id: str, offers: list[dict]):
    """整店刷新当前表 + 追加一份快照（v2：历史不再被覆盖吃掉）。
    v2.2：去重与价格合法性统一走 sanitize_offers（与 crawler 熔断同一份清洗结果，
    不再各算各的）；快照补存 delivery/period/is_standard/confidence，历史口径可还原。"""
    offers = sanitize_offers(offers)
    conn.execute("DELETE FROM offers WHERE shop_id=?", (shop_id,))
    now = int(time.time())
    conn.executemany(
        "INSERT INTO offers(shop_id,raw_name,product_slug,product_name,category,delivery,"
        "is_standard,price,stock,url,updated_at,period,confidence,exclude_reason) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [(shop_id, o["raw_name"], o["product_slug"], o["product_name"], o["category"],
          o["delivery"], 1 if o["is_standard"] else 0, o["price"], o["stock"], o["url"], now,
          o.get("period", ""), o.get("confidence", "low"), o.get("exclude_reason", "")) for o in offers])
    conn.executemany(
        "INSERT INTO offer_snapshots(shop_id,url,raw_name,product_slug,price,stock,ts,"
        "delivery,period,is_standard,confidence) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        [(shop_id, o["url"], o["raw_name"], o["product_slug"], o["price"], o["stock"], now,
          o["delivery"], o.get("period", ""), 1 if o["is_standard"] else 0,
          o.get("confidence", "low")) for o in offers])

def log_crawl(conn, shop_id: str, platform: str, ok: bool, offer_count: int = 0, error: str = ""):
    now = int(time.time())
    conn.execute("INSERT INTO crawl_logs(shop_id,platform,ts,ok,offer_count,error) VALUES(?,?,?,?,?,?)",
                 (shop_id, platform, now, 1 if ok else 0, offer_count, error[:200]))
    conn.execute(
        "INSERT INTO source_status(platform,last_try,last_ok,ok_count,fail_count) VALUES(?,?,?,?,?) "
        "ON CONFLICT(platform) DO UPDATE SET last_try=excluded.last_try,"
        "last_ok=COALESCE(excluded.last_ok,source_status.last_ok),"
        "ok_count=source_status.ok_count+excluded.ok_count,"
        "fail_count=source_status.fail_count+excluded.fail_count",
        (platform, now, now if ok else None, 1 if ok else 0, 0 if ok else 1))

def _spec(delivery: str, period: str) -> str:
    return "·".join(x for x in (delivery, period) if x and x != "其它")

def lowest_prices(conn):
    """正式最低价只认 high 置信（已归类+交付已知+标准品+有货+非异常价）；
    参考最低价认全部 medium（含非标准品——v2.1 修复：旧实现先用 is_standard=1
    把非标 medium 过滤掉，首页参考价与单品页口径不一致，源码审核已复现）。
    异常低价的中位数样本池只用标准品价格（非标低价不拉低阈值）；
    参考价同样过异常过滤（同一中位数规则）——v2.1 实跑教训：完全不过滤时
    ¥0.01 级引流价会直接顶掉参考价，比遗漏更糟；非标品只是不再被 is_standard 预过滤，
    统计陷阱价仍要拦。每个最低价都带回胜出报价的规格（交付·周期），不再裸价混比。"""
    from classifier import is_abnormal_low
    # v2.2：聚合层再加 price>0 硬过滤（双层拦截）——就算某条非法价格绕过入库清洗，
    # 也绝不进最低价计算（复审 P1：负数价曾实测成为正式最低价）。
    # v2.3：上限一并卡住非有限/天文数字（inf 在 SQLite 里 price>0 为真，必须显式设界）；
    # v2.4：上限与 sanitize 的 1,000,000 对齐，全站一个口径。
    rows = conn.execute(
        "SELECT product_slug,product_name,category,price,confidence,is_standard,delivery,period,shop_id,url "
        "FROM offers WHERE stock>0 AND price>0 AND price<1000000 "
        # v2.9：同价时空 URL 排最后（ChatGPT v2.8 复审 P2-03——旧排序 NULL
        # 在前 + 严格小于更新，空链接报价会抢占胜出、把有效购买链接挤掉）。
        "AND product_slug!='other' ORDER BY product_slug, price, "
        "(url IS NULL OR url=''), url").fetchall()
    # v2.3 异常价样本池按置信度分口径（化解 v2.2 复审两方对立，真实数据校准过）：
    # - high（正式价）：同规格组池（slug×交付×周期），组内样本 <5 回退产品级池。
    #   理由（ChatGPT 实测）：产品级混合中位数会把 ¥9 的卡密·季付组被 ¥1,000
    #   成品号组整组误杀；正式价按规格比价，跨规格中位数没有意义。
    # - medium（参考价）：维持产品级池从严。真实数据里存在整簇 coherent 的
    #   引流价（Cursor「其它」组 9 条 ¥1.8–2.2、Gemini「其它」组 ¥3.8 起）——
    #   组内中位数对整簇垃圾无防御，产品级池能拦；参考价本就未核实，从严不误伤正式价。
    pool_prod: dict[str, list[float]] = {}
    pool_group: dict[tuple, list[float]] = {}
    for r in rows:
        if r[5]:  # is_standard
            pool_prod.setdefault(r[0], []).append(r[3])
            pool_group.setdefault((r[0], r[6], r[7]), []).append(r[3])
    def pool_for(slug, dlv, per, conf):
        if conf == "high":
            g = pool_group.get((slug, dlv, per), [])
            if len(g) >= 5:
                return g
        return pool_prod.get(slug, [])
    by_product: dict[str, dict] = {}
    shops_seen: dict[str, set] = {}
    groups: dict[str, dict[str, dict]] = {}
    group_shops: dict[str, dict[str, set]] = {}
    for slug, pname, cat, price, conf, std, dlv, per, shop_id, url in rows:
        entry = by_product.setdefault(slug, {
            "product_slug": slug, "product_name": pname, "category": cat,
            "lowest": None, "lowest_ref": None, "lowest_spec": "", "lowest_ref_spec": "",
            "lowest_url": None, "lowest_ref_url": None,
            "channels": 0, "offers": 0, "offers_ref": 0, "spec_groups": []})
        shops_seen.setdefault(slug, set()).add(shop_id)
        if conf == "high":
            if is_abnormal_low(price, pool_for(slug, dlv, per, conf)):
                continue
            if entry["lowest"] is None or price < entry["lowest"]:
                entry["lowest"] = price
                entry["lowest_spec"] = _spec(dlv, per)
                entry["lowest_url"] = safe_url(url)  # v2.8：胜出报价的原商品页
            elif price == entry["lowest"] and not entry["lowest_url"]:
                # v2.9：同价补链——胜出价不变，后到同价报价带合法链接时补上。
                entry["lowest_url"] = safe_url(url)
            entry["offers"] += 1
            # v2.2 规格分组（T2 第一步）：按（交付×周期）分别算最低价，
            # 产品级最低价仍保留为跨规格总览，但页面同时给出同规格可比口径。
            gkey = _spec(dlv, per) or "未标注规格"
            g = groups.setdefault(slug, {}).setdefault(gkey, {
                "spec": gkey, "delivery": dlv or "", "period": per or "",
                "lowest": None, "offers": 0, "channels": 0, "url": None})
            group_shops.setdefault(slug, {}).setdefault(gkey, set()).add(shop_id)
            if g["lowest"] is None or price < g["lowest"]:
                g["lowest"] = price
                g["url"] = safe_url(url)  # v2.8：组内胜出报价的原商品页
            elif price == g["lowest"] and not g["url"]:
                g["url"] = safe_url(url)  # v2.9：同价补链
            g["offers"] += 1
        elif conf == "medium":
            if is_abnormal_low(price, pool_for(slug, dlv, per, conf)):
                continue
            if entry["lowest_ref"] is None or price < entry["lowest_ref"]:
                entry["lowest_ref"] = price
                entry["lowest_ref_spec"] = _spec(dlv, per)
                entry["lowest_ref_url"] = safe_url(url)
            elif price == entry["lowest_ref"] and not entry["lowest_ref_url"]:
                entry["lowest_ref_url"] = safe_url(url)  # v2.8：参考价胜出报价的原商品页
            entry["offers_ref"] += 1
    for slug, entry in by_product.items():
        entry["channels"] = len(shops_seen.get(slug, set()))
        gs = groups.get(slug, {})
        for gkey, g in gs.items():
            g["channels"] = len(group_shops[slug][gkey])
        entry["spec_groups"] = sorted(gs.values(),
                                      key=lambda g: (g["lowest"] is None, g["lowest"]))
    return sorted(by_product.values(), key=lambda x: x["category"])
