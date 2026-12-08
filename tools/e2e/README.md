# 云服务端到端验证脚本（v2.12）

三个脚本用 CDP 直连 headless Chrome，在**真实线上页面上下文**里执行，不是 curl 拼请求。

## 为什么只能在线上跑

云服务数据面做 Origin 精确匹配，`endpoint` 必须等于发布域名。本机 `127.0.0.1`
打开页面时 Origin 对不上，调用必失败——所以本地只能验证「页面渲染对不对」，
**云链路只能在线上验**。这不是缺陷，是设计如此。

## 用法

```bash
NODE=$(ls -d ~/.workbuddy/binaries/node/versions/*/node.exe | head -1)
export CHROME_PATH="C:\\Users\\<你>\\AppData\\Local\\ms-playwright\\chromium-1255\\chrome-win64\\chrome.exe"
export TARGET_URL="https://example-aiprice.app.example.com/?sharecode=<sharecode>"

"$NODE" e2e_cloud_check.js   # 走一遍完整上报：SDK 加载 → 点入口 → 填表 → 提交
"$NODE" e2e_cloud_read.js    # 安全边界：匿名 SELECT 必须读不到任何行
"$NODE" e2e_cloud_fail.js    # 失败路径：断网后提交必须明确报错、按钮复位
```

## 期望输出

| 脚本 | 期望 |
|---|---|
| `check` | `sdk_loaded=true ... dialog_open=true ... msg=已收到，感谢纠错。 msg_cls=rp-msg ok` |
| `read` | `error=none \| rows=0`（表里有数据也读不到，RLS 挡住） |
| `fail` | `msg=网络已断开，请联网后重试 \| btn_reenabled=true` |

## 提交后必须做的两件事

1. 管理侧查库确认真落库（`exec_sql` mode=read），**不能只看前端提示**：
   ```sql
   SELECT id, product_slug, listed_price, actual_price, note, created_at
   FROM price_reports ORDER BY id DESC LIMIT 5
   ```
2. 清理测试数据——`check` 和 `fail` 会各写一条验证记录，验证完删掉，别当真实上报统计：
   ```sql
   DELETE FROM price_reports WHERE note LIKE 'E2E%'
   ```

## 注意

- `read` 脚本从页面内联脚本里正则取 `publishableKey`（`wbpk_` 前缀）。它本来就在
  页面源码里，不构成新增泄露；但**不要**把它写进日志或对外材料。
- Chrome 最小窗口宽约 500px，截图核窄屏时别用 `--window-size=390` 判断是否溢出，
  要看 `scrollWidth`（v2.10 踩过这个坑）。
