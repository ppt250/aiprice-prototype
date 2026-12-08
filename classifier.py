"""
归类 + 清洗 —— v2（三方讨论共识修订，2026-11-20）

按三方讨论共识改的四件事：
1. 负向排除前置：接码/教程/激活链接等非订阅服务先排除，不许再被产品关键词误收
   （审计基线：已归类中混入 114 条这类污染，最低价因此不可信）。
2. 置信度分级（T11）：high=已归类+交付已知+标准品，进正式比价；
   medium=已归类但交付未知或非标准品，只展示待复核；low=负向命中/未归类，不参与排名。
3. 规格只死磕两个决定价格量级的维度（T2 瘦身版）：交付形态 + 周期（月付/年付/...），
   其余维度（地区/绑卡/质保）留待二期，抽不到就留空、禁止猜。
4. 归类指标口径：不再追求全店归类率，看目标产品的召回与入库准确（见审计/任务书 v1.1）。
"""
from __future__ import annotations
import re
from dataclasses import dataclass

# 标准产品字典：slug -> (展示名, 大类, 关键词列表)
# 顺序很重要：先匹配更具体的（Ultra 先于 Pro，AI Pro 先于 Pro）
PRODUCTS = [
    # v2.15.2：补 "google ai ultra"。卡网上「Gemini Google AI Ultra 5x」这类写法里
    # 并不存在 "gemini ultra" 连续子串，旧词表匹配不到，59 条 Ultra 报价因此掉进
    # gemini-pro（含 ¥490–¥539 的 high 档）。只补这一条，**不加裸 "ai ultra"**——
    # 否则「ChatGPT AI Ultra」「AI Ultra Bundle」会被一起吸进来。
    ("gemini-ultra",    "Gemini Ultra",    "Gemini", ["gemini ultra", "gemini ai ultra", "google ai ultra"]),
    ("gemini-ai-pro",   "Gemini AI Pro",   "Gemini", ["gemini ai pro"]),
    ("gemini-pro",      "Gemini Pro",      "Gemini", ["gemini pro", "gemini advanced", "gemini"]),
    ("chatgpt-pro",     "ChatGPT Pro",     "ChatGPT", ["chatgpt pro", "gpt pro", "chatgpt-pro", "g pro 5x", "g pro 20x"]),
    ("chatgpt-plus",    "ChatGPT Plus",    "ChatGPT", ["chatgpt plus", "gpt plus", "gpt4 plus", "openai plus", "chatgpt", "g plus", "gpt会员", "gpt"]),
    ("claude-max",      "Claude Max",      "Claude", ["claude max"]),
    ("claude-pro",      "Claude Pro",      "Claude", ["claude pro", "claude"]),
    # v2.14：Grok 分档。此前只有一档 "grok"，把「GroK ultra 200刀」（$200/月档）
    # 并进普通 Grok，导致 Grok 正式最低价显示 ¥798（那是 Ultra 的价，普通档 ¥79）。
    # 顺序敏感：先匹配更具体的 ultra，再落到通用 grok。
    ("grok-ultra",      "Grok Ultra",      "Grok",   ["grok ultra", "grokultra", "grok heavy"]),
    ("grok",            "Grok",            "Grok",   ["grok", "super grok"]),
    ("cursor-pro",      "Cursor Pro",      "Cursor", ["cursor"]),
    ("copilot-pro",     "Copilot Pro",     "Copilot", ["copilot"]),
]

# 负向排除：命中任一 = 非订阅服务，强制不归类（v2 新增，三方共识 T1 的核心）
# v2.1 扩词（源码审核两方同指变体绕过）：补「短信验证/激活网址/图文教学」等同义变体，
# 以及 API 额度/镜像站这类非订阅商品（混入订阅比价池会拉低均价，审核实测点名）。
NEGATIVE_KEYWORDS = [
    "接码", "接马", "接嗎", "验证码", "短信接", "短信验证", "sms接收", "激活链接", "激活网址", "激活服务",
    "教程", "图文教学", "课程", "代注册",
    "注册机", "安装包", "软件下载", "破解版", "机场订阅", "节点", "梯子",
    "plus账号购买教程", "开通教程", "充值教程",
    "镜像站", "api额度", "api key", "apikey", "api充值",
    # v2.16：API 额度的另外两种写法。实测「AI 平台直充 200美元额度 -Claude Opus /
    # Sonnet / Max / 官API」被判成 high 落进 claude-pro，把已核实最低价从 ¥140
    # 压到 ¥97——卖的是 API 额度，不是 Pro 订阅。裸「额度」不拦（会误伤真订阅）。
    "美元额度", "官api", "官 api",
]

DELIVERY_RULES = [
    ("邀请码", ["邀请码", "邀请链接", "invite"]),
    ("车位",   ["车位", "拼车位", "家庭组", "family"]),
    ("卡密",   ["卡密", "兑换码", "激活码", "cdk", "充值卡"]),
    ("代充",   ["代充", "直充", "帮充", "官方代充", "官充"]),
    ("成品号", ["成品号", "成品账号", "现号", "账号出售", "邮箱号", "独享号", "独享"]),
]

# v2.13：非订阅本体的交付形态。
# 之前 confidence = high if (delivery != "其它" and is_standard)，把「交付形态已知」
# 当成质量信号，于是「claude 200刀兑换码 ¥11.70」「Gemini 成品号 ¥24」被判成 high
# 进了正式比价，把首页最低价拉到明显不合理的水平。这类商品本身不是订阅服务本体，
# 只能作为待复核参考，不能进主口径。
NON_SUBSCRIPTION_DELIVERY = {"卡密", "成品号", "邀请码", "车位"}

# v2.15.2：Pro 标识（判「Pro + Ultra 组合/捆绑」用）。
# 不用 \b——中文和字母之间没有词边界，「超pro版」这种写法 \bpro\b 匹配不到；
# 改用「前后都不是小写字母」判定，同时把 product / professional 这类词排除在外。
PRO_MARK = re.compile(r"(?:^|[^a-z])pro(?:[^a-z]|$)")

# 命中任一 = 非标准商品，只展示、不计入最低价（和原站规则一致）
NON_STANDARD_KEYWORDS = [
    "拼车", "日租", "周租", "试用", "体验", "学生", "共享",
    "短期", "小时", "天卡", "周卡", "功能受限", "仅聊天",
    # v2.13：灰色账号形态（白号/免费号）此前无任何标记，被当成标准订阅品；
    # 实测「Cursor Free 高质量长效白号 ¥3.78」被判成 Cursor Pro。
    "白号", "免费号", "free号", "新号", "免费版",
    # v2.16：招募/招商类文案不是商品。实测「【源头代充】招收Plus Gorok Claude代充代理！」
    # 被判成 high 进了 claude-pro 的已核实池，¥0.10 直接把最低价打成假价。
    # 放这里而不是 NEGATIVE_KEYWORDS：这类标题后面往往还挂着真商品，只是标题在招商，
    # 一棍子打成 low（彻底不参与比价）会误伤；降到 medium 只展示、不算最低价即可。
    # 只用「招收」这一个最小词：实测全库 442 条含「招代理」、93 条含「诚招」，
    # 但其中判成 high 的一条都没有——把它们一并打成非标准，反而把 gemini-pro 的
    # 规格组样本从 8 条压到 3 条，跌破异常价过滤的 ≥5 门槛，让 ¥16 的异常价漏进
    # 正式最低价（¥18→¥16）。等于用小 bug 换大 bug。这里只拦真正招商的那一行。
    "招收",
]

# 周期抽取（T2 核心维度之二）：按具体程度排序，抽不到留空
PERIOD_RULES = [
    ("年付", ["年付", "12个月", "十二个月", "一年", "annual", "yearly"]),
    ("季付", ["季付", "3个月", "三个月", "季度"]),
    ("月付", ["月付", "1个月", "一个月", "月卡", "monthly"]),
    ("永久", ["永久", "终身", "lifetime"]),
]

@dataclass
class Classified:
    product_slug: str
    product_name: str
    category: str
    delivery: str
    is_standard: bool
    period: str = ""
    confidence: str = "low"       # high / medium / low（T11）
    exclude_reason: str = ""      # low 时的原因：negative / other

def classify(raw_name: str) -> Classified:
    # v2.2：先做 NFKC 规范化——全角符号（接－码/接．码/接，码）统一成半角再匹配，
    # v2.1 只清洗半角分隔符，全角变体仍能绕过负向排除（ChatGPT 复审实测复现）。
    import unicodedata
    name = unicodedata.normalize("NFKC", raw_name or "").lower()
    # 1) 负向排除前置：命中直接出局，不再走产品匹配。
    # v2.1：同时对去分隔符版本匹配，堵「接-码」「接 码」这类夹符号绕过（审核点名）。
    name_ns = re.sub(r"[\s\-_·•/.,，。、;；:：]+", "", name)
    if any(k in name or k in name_ns for k in NEGATIVE_KEYWORDS):
        return Classified("other", "其它", "其它", "其它", False,
                          confidence="low", exclude_reason="negative")
    # 2) 产品匹配
    slug, pname, cat = "other", "其它", "其它"
    for s, p, c, kws in PRODUCTS:
        if any(k in name for k in kws):
            slug, pname, cat = s, p, c
            break
    if slug == "other":
        return Classified(slug, pname, cat, "其它", False,
                          confidence="low", exclude_reason="other")
    # 3) 交付形态 + 周期（只抽这两个核心维度）
    delivery = "其它"
    for d, kws in DELIVERY_RULES:
        if any(k in name for k in kws):
            delivery = d
            break
    period = ""
    for per, kws in PERIOD_RULES:
        if any(k in name for k in kws):
            period = per
            break
    is_standard = not any(k in name for k in NON_STANDARD_KEYWORDS)
    # 4) 置信度：归类 + 交付是订阅本体（代充/其它未定）+ 标准品 = high；
    #    卡密/成品号/邀请码/车位 这类非订阅交付最多 medium（v2.13 修，见上方注释）。
    confidence = "high" if (delivery != "其它" and delivery not in NON_SUBSCRIPTION_DELIVERY
                            and is_standard) else "medium"
    # v2.15.2：Ultra 与 Pro 同时出现（「Gemini Pro Ultra Bundle」「Gemini Ultra Pro 组合」）
    # 说明是组合/捆绑套餐，价格对应哪一档说不清，降为待复核，不进正式比价。
    # 只降置信度、不改 slug：它确实和 Ultra 相关，只是不能当单一档的成交价。
    if slug == "gemini-ultra" and PRO_MARK.search(name):
        confidence = "medium"
    return Classified(slug, pname, cat, delivery, is_standard,
                      period=period, confidence=confidence)

def is_abnormal_low(price: float, peer_prices: list[float]) -> bool:
    """异常低价判定：低于同产品中位数 30% 且样本 >=5 时，视为引流价。
    v2.1：中位数改用 statistics.median（偶数样本取中间两数均值；
    旧实现取上中位数会误杀正常低价，源码审核已复现）。"""
    import statistics
    if len(peer_prices) < 5 or price <= 0:
        return False
    return price < statistics.median(peer_prices) * 0.3
