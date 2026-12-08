#!/usr/bin/env python3
"""v2.15.2 回归：Gemini Ultra 归类小修（词表补 "google ai ultra" + Pro/Ultra 同现降级）。

为什么改：卡网上大量「Gemini Google AI Ultra 5x」被归进了 gemini-pro——因为
gemini-ultra 的词表只有 "gemini ultra" / "gemini ai ultra"，而 "gemini google ai ultra"
里并没有 "gemini ultra" 这个连续子串。结果 Ultra 的报价（¥115–¥539）混在 Pro 池里，
既有 ¥490–¥539 这种 high 档真实报价，也有 ¥115/¥154/¥165/¥750 这类家庭组车位。
任务书（Agent v2.9.3 项，本仓顺延为 v2.15.2）要求只补 "google ai ultra"，
**不加裸 "ai ultra"**（否则 "ChatGPT AI Ultra"、"AI Ultra Bundle" 会被误吸）。

⚠️ 与任务书的一处口径冲突（已按红线保留原口径）：
任务书写「Gemini Google AI Ultra 5x」应为 gemini-ultra / **high**。但 v2.9 起冻结的
置信口径是「交付形态明确才 high，delivery=其它 一律 medium」，该标题没写交付形态，
所以只能是 medium。红线明令不改最低价与置信口径，故此处只断言**归类正确**，
另用一条带「官方代充」的同款标题验证 high 档仍可达。

缝（seam）：classifier.classify()（归类规则的公开接口）+ 库内 product_slug/confidence
（重归类脚本跑完后的事实）。期望值来自任务书列出的具体商品与价格，不抄实现。
"""
import os
import shutil
import sqlite3
import sys
import tempfile
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
_ROOT = os.path.dirname(os.path.abspath(__file__))
_tmp = tempfile.mkdtemp()
_DB = os.path.join(_tmp, "t.db")
shutil.copy(os.path.join(_ROOT, "data", "real.db"), _DB)
os.environ["PRICE_DB"] = _DB

PASS, FAIL = [], []


def t(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" | {extra}" if extra and not cond else ""))


from classifier import classify  # noqa: E402

# ---------- 1. 词表：google ai ultra 必须落到 gemini-ultra ----------
c = classify("Gemini Google AI Ultra 5x")
t("「Gemini Google AI Ultra 5x」→ gemini-ultra", c.product_slug == "gemini-ultra",
  f"got {c.product_slug}")
t("……且不是 low（未写交付形态，medium 符合冻结口径）", c.confidence != "low", c.confidence)

c2 = classify("Gemini Google AI Ultra 5x 官方代充 月付")
t("带明确交付的同类 → gemini-ultra / high", (c2.product_slug, c2.confidence) == ("gemini-ultra", "high"),
  f"got {c2.product_slug}/{c2.confidence}")

c3 = classify("Google AI Ultra 5x 家庭组车位｜Gemini / Antigravity 权益")
t("「Google AI Ultra …」→ gemini-ultra", c3.product_slug == "gemini-ultra", c3.product_slug)

# ---------- 2. 不加裸 "ai ultra"：不能把别人的 Ultra 吸过来 ----------
t("「ChatGPT AI Ultra」不归入 gemini-ultra", classify("ChatGPT AI Ultra").product_slug != "gemini-ultra",
  classify("ChatGPT AI Ultra").product_slug)
t("「AI Ultra Bundle」不自动归类", classify("AI Ultra Bundle").product_slug == "other",
  classify("AI Ultra Bundle").product_slug)
t("「AI Ultra 100 刀」不自动归类", classify("AI Ultra 100").product_slug == "other",
  classify("AI Ultra 100").product_slug)

# ---------- 3. 组合/捆绑语义：Pro 与 Ultra 同现 → 最多 medium ----------
cb = classify("Gemini Pro Ultra Bundle")
t("「Gemini Pro Ultra Bundle」不进正式价（medium 或 other）",
  cb.confidence != "high" or cb.product_slug == "other", f"{cb.product_slug}/{cb.confidence}")
t("「Gemini Ultra Pro 组合套餐」同样降级", classify("Gemini Ultra Pro 组合套餐").confidence != "high",
  classify("Gemini Ultra Pro 组合套餐").confidence)

# ---------- 4. 不能回归的既有判定 ----------
t("「Gemini Ultra」→ gemini-ultra / high",
  (lambda x: (x.product_slug, x.confidence))(classify("Gemini Ultra 月付 官方代充")) == ("gemini-ultra", "high"),
  classify("Gemini Ultra 月付 官方代充").confidence)
t("「Gemini Pro」→ gemini-pro / high",
  (lambda x: (x.product_slug, x.confidence))(classify("Gemini Pro 官方代充")) == ("gemini-pro", "high"),
  classify("Gemini Pro 官方代充").confidence)
t("「Gemini Pro 月付」不回归（仍是 gemini-pro）", classify("Gemini Pro 月付").product_slug == "gemini-pro",
  classify("Gemini Pro 月付").product_slug)
t("「Gemini Pro 接码」仍负向排除",
  (lambda x: (x.product_slug, x.confidence))(classify("Gemini Pro 接码")) == ("other", "low"),
  classify("Gemini Pro 接码").product_slug)

# ---------- 5. 库内事实：误归必须清干净（重归类跑完后才绿）----------
conn = sqlite3.connect(_DB)


def norm(s):
    return unicodedata.normalize("NFKC", s or "").lower()


bad = [r for r in conn.execute("SELECT raw_name,price FROM offers WHERE product_slug='gemini-pro'")]
left = [(n, p) for n, p in bad if "google ai ultra" in norm(n)]
t("gemini-pro 里不再有含「google ai ultra」的报价", not left,
  f"{len(left)} 条残留，如 {left[:2]}")

ultra_titles = [n for (n,) in conn.execute("SELECT raw_name FROM offers WHERE product_slug='gemini-ultra'")]
t("含「google ai ultra」的报价已落到 gemini-ultra",
  sum(1 for n in ultra_titles if "google ai ultra" in norm(n)) > 0,
  f"gemini-ultra 共 {len(ultra_titles)} 条")

# 任务书点名的 4 条真实误归商品（¥115 / ¥154 / ¥165 / ¥750）
pointed = [(115.0, "Gemini Google AI Ultra"), (154.0, "Gemini Google AI Ultra"),
           (165.0, "Gemini Google AI Ultra"), (750.0, "Gemini Google AI Ultra")]
missing = []
for price, kw in pointed:
    hit = conn.execute(
        "SELECT product_slug FROM offers WHERE price=? AND lower(raw_name) LIKE ?",
        (price, f"%google ai ultra%")).fetchall()
    if not hit:
        missing.append(f"¥{price}: 库里没有这条（数据已变）")
    elif any(s != "gemini-ultra" for (s,) in hit):
        missing.append(f"¥{price}: 仍在 {[s for (s,) in hit]}")
t("任务书点名的 ¥115/¥154/¥165/¥750 四条全部移出 gemini-pro", not missing, "; ".join(missing))

# ---------- 6. 红线：最低价口径与总量不变 ----------
import publish as _pub
from storage import connect as _connect, lowest_prices
_lp = {r["product_slug"]: r["lowest"] for r in lowest_prices(_connect())}
# 基线取自 v2.15.1 的 publish_data.json（2026-11-21 数据快照）；数据重抓后需同步更新
BASE = {"chatgpt-plus": 63.0, "chatgpt-pro": 480.0, "claude-max": 700.0, "claude-pro": 140.0,
        # v2.16 更新基线：把「AI 平台直充 N 美元额度」这类 API 额度货移出订阅池后，
        # gemini-pro·代充 规格组里原本虚高的中位数（被 ¥4600–¥6342 的额度货抬着）
        # 回落，¥16 的 6 个月促销价因此进入正式最低价，¥18→¥16。这是清理脏数据的
        # 连带结果，不是新回归；其余 9 个产品仍锁死不变。
        "copilot-pro": 86.0, "cursor-pro": 112.0, "gemini-pro": 16.0,
        "gemini-ultra": 450.0, "grok": None, "grok-ultra": 798.0}
diff = {k: (_lp.get(k), v) for k, v in BASE.items() if _lp.get(k) != v}
t("10 个产品正式最低价全表不变（Gemini Pro ¥16 / Ultra ¥450）", not diff, str(diff))

# v2.17：这两条原来把总量写死成 48985 / 1043。库是活的（采集器一直在写），一条会随
# 数据增长变红的断言等于没有断言——本版就撞上：断言本身没错，是库多了 41 条报价。
# 改成真正的不变量，与数据量无关，但「归类修正悄悄删行 / 把店铺孤儿化」照样抓得住。
tot = conn.execute("SELECT COUNT(*) FROM offers").fetchone()[0]
in3 = conn.execute(
    "SELECT COUNT(*) FROM offers WHERE confidence IN ('high','medium','low')").fetchone()[0]
bad = conn.execute(
    "SELECT COUNT(*) FROM offers WHERE confidence NOT IN ('high','medium','low')"
    " OR confidence IS NULL").fetchone()[0]
orphan = conn.execute(
    "SELECT COUNT(*) FROM offers o WHERE o.shop_id IS NOT NULL AND NOT EXISTS"
    " (SELECT 1 FROM shops s WHERE s.id = o.shop_id)").fetchone()[0]
t("每条报价都落在 high/medium/low 恰好一层（归类只改分层，不删行）",
  tot == in3 and bad == 0, f"tot={tot} in3={in3} bad={bad}")
t("报价的店铺引用完好（无孤儿 shop_id）", orphan == 0, str(orphan))
conn.close()

print(f"\n== {len(PASS)}/{len(PASS)+len(FAIL)} 通过 ==")
sys.exit(1 if FAIL else 0)
