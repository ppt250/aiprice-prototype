# AI 价网同款比价站 · 爬虫原型

复刻 aiprice.club 的核心链路：**种子店铺 → 平台适配器定时抓取 → 归类清洗 → SQLite 入库 → 服务端直出比价页**。
纯 Python 标准库，零依赖，单机可跑。

## 先跑通（不碰网络，30 秒验证全链路）

```bash
cd aiprice-prototype
python3 crawler.py --demo     # 3 家模拟店、20 条报价入库，并打印最低价表
python3 server.py 8080        # 打开 http://127.0.0.1:8080/ 看比价页
```

可点的页面，和原站同款路由：
- `/` 首页比价表，`/?g=gemini` 按大类筛选
- `/market/category/gemini-pro` 单个产品的全部渠道（按价格排序）
- `/market/shop/demo-a` 店铺页

demo 数据是故意埋了坑的，用来验证清洗逻辑：
- 缺货的卡密（库存 0）不计最低价
- “学生认证一次卡” ¥6.25、“拼车车位”、“日租试用”被标非标准，不计最低价
- 引流价 ¥0.50 被异常低价规则剔除（同产品样本 ≥5 时，低于中位数 30% 判引流，见 classifier.is_abnormal_low）
  → 所以 Gemini Pro 最低价显示的是 ¥7.00，和原站那个 ¥6.25 vs ¥7 的现象一模一样

## 换成真实店铺

1. 编辑 `shops.json`，往 `shops` 里加店铺：`id`（平台-店铺码）、`name`、`platform`、`url`
2. 单店试跑，先验证适配器对这家店的模板是否对路：
   ```bash
   python3 crawler.py --once --limit 1
   ```
3. 没问题后整轮跑 / 常驻：
   ```bash
   python3 crawler.py --once            # 抓一轮
   python3 crawler.py --interval 3600   # 每小时一轮常驻（原站同节奏）
   ```

已带适配器：
- `adapters/ldxp.py` 链动小铺（wzyp.cn）：内嵌 JSON → /item/ 链接逐个进商品页 → 正则兜底，三级策略
- `adapters/generic.py` 通用：自建站/小平台，抓带价格的商品链接

加新平台（比如 16688、云猫寄售）：在 `adapters/` 新建一个文件，继承 `BaseAdapter` 实现 `fetch_shop(shop) -> [{raw_name, price, stock, url}]`，再在 `crawler.py` 的 `ADAPTERS` 里注册一行即可。归类/清洗/入库/展示全不用动。

## 文件说明

| 文件 | 作用 |
|---|---|
| `crawler.py` | 主程序：分发适配器、归类、入库、打印最低价摘要；`--demo/--once/--interval` |
| `classifier.py` | 归类字典（产品/交付方式）、非标准标记、异常低价判定 ← **调优主要改这里** |
| `storage.py` | SQLite 建表、整店刷新、最低价聚合（有货+标准+非异常） |
| `adapters/base.py` | 适配器基类：统一请求头、限速（同平台 ≥1.5 秒/次） |
| `adapters/ldxp.py` | 链动小铺适配器 |
| `adapters/generic.py` | 通用适配器 |
| `server.py` | 前台：服务端直出 HTML，三种路由 |
| `shops.json` | 种子店铺名单 |
| `data/prices.db` | 运行时生成，删掉即清空重来 |

## 扩大版（2026-11-20 实测扩容）

种子名单已从 1 家扩到 **1,313 家**，靠 `discover.py` 从公开 sitemap 发现：
`python3 discover.py` → `shops_full.json`（ldxp 926 / 16688 167 / catfk 99 / 自建站 121）。
只用 sitemap 做发现、不复制同行价格，价格全部回原店现抓。

新增 `adapters/shopapi.py`（鲸商城PRO 系统，16688/catfk 共用）：
`POST /shopApi/goods/list {"shop_no": 店铺码}` 一次拿全店商品名/价/库存，云端直连已跑通。
实测：16688 前 30 家试抓成功 20 家、真实报价 505 条（gzip+重试修复了大响应截断问题）；
全量 167 家正在跑，结果在 `data/real.db`（用 `PRICE_DB` 环境变量与 demo 库分开）。

真实数据的两个硬骨头（这才是“全网”难的地方）：
- ~~**ldxp 链动小铺 926 家从云端机房 IP 抓会撞阿里云 WAF 滑块验证**，直连拿不到数据；
  要覆盖这块，必须走用户设备浏览器/住宅 IP 或平台正规接口，云端硬撞验证码不做。~~
  **2026-11-21 更正：ldxp 已打通。** 该站是鲸商城PRO 体系，公开 JSON 接口
  `POST /shopApi/Shop/goodsList`（`goods_type:"card"`、`category_id:0`、
  分页 `current`/`pageSize`）一条接口拿全店商品，含商品页直链与库存。
  云端机房 IP 确实会撞滑块，但**住宅网络直连不触发任何验证**（样本 25 家 24 家直通）。
  详见 `RESTORE.md` 第 4 节。教训：这条旧结论是在机房 IP 上得的，换网络环境后必须复验。
- 真实商品名很乱：505 条里只有约 46% 能归进现有 AI 品类字典，其余是长尾商品和各种简称，
  `classifier.py` 的字典要按真实语料持续扩，这是长期运营活，不是写一次就完。

## 和原站的差距（原型有意不做的）

- 官方价线：原站还单独扒 App Store 各地区内购价（12 小时一轮）+ 汇率折算，原型未含，需要时按同样套路加一个 `official` 适配器即可
- 商家/商品评分：原站有一套浮点评分用于排序，原型未做
- 价格变动历史：原型是整店快照刷新；要做“价格变动”页，把 `storage.replace_offers` 的整表删改成按商品 URL 做 diff 留历史
- Markdown 镜像 / llms.txt / sitemap：原站为 SEO 和大模型收录做的，原型未做
- 真实站点验证：ldxp 适配器未对真实店铺大规模实测，不同主题模板可能要按单店试跑结果微调选择器

## 合规提醒

只抓公开商品页、遵守目标站 robots、低频轮询（默认小时级 + 请求限速）、不登录不绕验证码。加店前先看对方平台规则；对方明确禁止抓取的，不要加进名单。
