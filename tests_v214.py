#!/usr/bin/env python3
"""v2.14 回归：价格纠错提交改服务端代理后的限流与校验。

为什么要有这个文件：v2.12/v2.13 的提交是浏览器直连云库，而 publishableKey
本来就写在页面源码里——任何人打开页面就能拿到，然后无限量往 price_reports
灌数据。云服务刻意不提供匿名登录，所以不能用身份做限流。v2.14 改成：
前端 → 本站 /api/report → 服务端 IP+时间窗限流 → 转发云库。

本文件测四层：
1. clean_report 的输入收敛（越界值、超长、非数字）；
2. report_rate_check 的记账式限流（单 IP、全站、窗口过期）；
3. client_ip 取 X-Forwarded-For 末段（首段可被请求方伪造）；
4. 真起 HTTP 服务走一遍端点：坏 JSON / 缺字段 / 限流 / 上游失败 / 成功。
   上游用 monkeypatch 顶掉，绝不真写云库。
"""
import json
import os
import sys
import tempfile
import shutil
import threading
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
_tmp = tempfile.mkdtemp()
shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "real.db"),
            os.path.join(_tmp, "t.db"))
os.environ["PRICE_DB"] = os.path.join(_tmp, "t.db")

PASS, FAIL = [], []
def t(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" | {extra}" if extra and not cond else ""))

import server

# ---------- 1. clean_report：输入收敛 ----------
row, err = server.clean_report({"product_slug": "chatgpt-plus", "product_name": "ChatGPT Plus",
                                "actual_price": "46.5", "listed_price": "42", "note": "x"})
t("合法提交被接受", row is not None and err == "")
t("价格字符串被转成 float", row and row["actual_price"] == 46.5, str(row and row["actual_price"]))
t("展示价转成 float", row and row["listed_price"] == 42.0)
t("issue_type 由服务端固定", row and row["issue_type"] == "price_mismatch")

t("缺 product_slug 被拒", server.clean_report({"product_name": "n", "actual_price": 1})[1] == "missing_product")
t("缺 product_name 被拒", server.clean_report({"product_slug": "s", "actual_price": 1})[1] == "missing_product")
t("非数字价格被拒", server.clean_report({"product_slug": "s", "product_name": "n",
                                        "actual_price": "abc"})[1] == "bad_price")
t("负价格被拒", server.clean_report({"product_slug": "s", "product_name": "n",
                                    "actual_price": -1})[1] == "bad_price")
t("超大价格被拒", server.clean_report({"product_slug": "s", "product_name": "n",
                                     "actual_price": 10**7})[1] == "bad_price")
t("非 dict 被拒", server.clean_report([1, 2])[1] == "bad_payload")

long_note = "x" * 500
r2, _ = server.clean_report({"product_slug": "s", "product_name": "n", "actual_price": 1,
                             "note": long_note})
t("超长 note 被截到 200", r2 and len(r2["note"]) == 200, str(len(r2["note"]) if r2 else None))
r3, _ = server.clean_report({"product_slug": "s", "product_name": "n", "actual_price": 1,
                             "listed_price": "bad"})
t("展示价非数字时置空而不是报错", r3 and r3["listed_price"] is None)

# ---------- 2. report_rate_check：记账式限流 ----------
server.reset_rate_limit()
n = server.REPORT_RL["per_ip"]
now = time.time()
results = [server.report_rate_check("1.1.1.1", now + i) for i in range(n)]
t(f"同一 IP 前 {n} 次放行", all(ok for ok, _ in results), str(results))
blocked, scope = server.report_rate_check("1.1.1.1", now + n)
t(f"第 {n+1} 次被限流", blocked is False and scope == "ip", f"{blocked}/{scope}")
t("另一个 IP 不受影响", server.report_rate_check("2.2.2.2", now + n)[0] is True)
# 窗口过期后恢复（1 小时窗口，推进 3601 秒）
t("窗口过期后配额恢复", server.report_rate_check("1.1.1.1", now + n + 3601)[0] is True)

server.reset_rate_limit()
server.REPORT_RL["total"] = 2
ok1 = server.report_rate_check("3.3.3.3")
ok2 = server.report_rate_check("4.4.4.4")
blocked2, scope2 = server.report_rate_check("5.5.5.5")
t("全站上限生效（换 IP 也拦）", ok1[0] and ok2[0] and blocked2 is False and scope2 == "global",
  f"{ok1}{ok2}{blocked2}{scope2}")
server.REPORT_RL["total"] = 200
server.reset_rate_limit()

# ---------- 3. client_ip：取 XFF 末段 ----------
class H:
    """最小假 handler：只需要 .headers.get 与 .client_address。"""
    def __init__(self, xff, addr):
        self.headers = {"X-Forwarded-For": xff} if xff else {}
        self.client_address = addr

t("XFF 单值时取它", server.client_ip(H("8.8.8.8", ("127.0.0.1", 1))) == "8.8.8.8")
t("XFF 多段时取末段（首段可伪造）",
  server.client_ip(H("1.2.3.4, 10.0.0.1, 203.0.113.9", ("127.0.0.1", 1))) == "203.0.113.9")
t("无 XFF 时退回 socket 地址", server.client_ip(H(None, ("172.16.0.5", 9))) == "172.16.0.5")

# ---------- 4. HTTP 端点端到端（上游 monkeypatch，不写云库） ----------
real_push = server.push_report
captured = []
server.push_report = lambda row, timeout=8: (captured.append(row) or (True, ""))

srv = server.HTTPServer(("127.0.0.1", 0), server.Handler)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{port}"

def post(body, ctype="application/json", raw=None):
    data = raw if raw is not None else json.dumps(body).encode()
    req = urllib.request.Request(base + "/api/report", data=data, method="POST",
                                 headers={"Content-Type": ctype})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except Exception:
            return e.code, {}

server.reset_rate_limit()
code, body = post(None, raw=b"{not json")
t("坏 JSON → 400", code == 400 and body.get("error") == "bad_json", f"{code} {body}")

code, body = post({"product_name": "n", "actual_price": 1})
t("缺字段 → 400", code == 400 and body.get("error") == "missing_product", f"{code} {body}")

code, body = post({"product_slug": "chatgpt-plus", "product_name": "ChatGPT Plus",
                   "actual_price": 47.5, "note": "端到端"})
t("合法提交 → 200 ok", code == 200 and body.get("ok") is True, f"{code} {body}")
t("服务端确实调用了上游转发", len(captured) == 1, str(len(captured)))
t("转发体字段齐全（含服务端补的 issue_type）",
  captured and all(k in captured[0] for k in
                   ("product_slug", "product_name", "actual_price", "issue_type", "page_url")),
  str(captured[:1]))

# 限流：把单 IP 配额压到已用满
server.reset_rate_limit()
for _ in range(server.REPORT_RL["per_ip"]):
    post({"product_slug": "s", "product_name": "n", "actual_price": 1})
before = len(captured)
code, body = post({"product_slug": "s", "product_name": "n", "actual_price": 1})
t("超配额 → 429 且带 retry_after",
  code == 429 and body.get("error") == "rate_limited" and body.get("retry_after"),
  f"{code} {body}")
t("被限流的请求没有再转发上游", len(captured) == before, f"{len(captured)} vs {before}")

# 上游失败 → 502
server.reset_rate_limit()
server.push_report = lambda row, timeout=8: (False, "upstream_500")
code, body = post({"product_slug": "s", "product_name": "n", "actual_price": 1})
t("上游失败 → 502 且透出错误码",
  code == 502 and body.get("error") == "upstream_500", f"{code} {body}")

# 未知路径 → 404
req = urllib.request.Request(base + "/api/nope", data=b"{}", method="POST",
                             headers={"Content-Type": "application/json"})
try:
    urllib.request.urlopen(req, timeout=10)
    code = 200
except urllib.error.HTTPError as e:
    code = e.code
t("未知 POST 路径 → 404", code == 404, str(code))

# 超长 body → 413
req = urllib.request.Request(base + "/api/report", data=b"x" * 5000, method="POST",
                             headers={"Content-Type": "application/json"})
try:
    urllib.request.urlopen(req, timeout=10)
    code = 200
except urllib.error.HTTPError as e:
    code = e.code
t("超大 body → 413", code == 413, str(code))

server.push_report = real_push
srv.shutdown()

# ---------- 5. 页面不再暴露凭据 ----------
home = server.home({}).decode("utf-8")
t("页面不含 publishableKey", "wbpk_" not in home)
t("页面不含 CDN SDK", "workbuddy-cloud-sdk" not in home)
t("页面提交到 /api/report", 'fetch("/api/report"' in home or "fetch('/api/report'" in home)

print(f"\n== {len(PASS)}/{len(PASS)+len(FAIL)} 通过 ==")
sys.exit(1 if FAIL else 0)
