#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通过 GitHub Git Data API 推送本地 git 跟踪的文件。

为什么需要这个脚本：
    本机直连 github.com 超时，系统代理对 github.com:443 拒绝 CONNECT（502），
    所以 git fetch / git push 都走不通。但 api.github.com 经代理是通的，
    因此改用 Git Data API（blob → tree → commit → 更新 ref）完成推送。

用法：
    GH_TOKEN=ghp_xxx python tools/push_via_api.py <owner/repo> [branch] [--include-db]

    # 只推代码（默认排除 data/*.db）
    GH_TOKEN=... python tools/push_via_api.py your-github-user/aiprice-prototype main

    # 连 18MB 的 real.db 一起推（24MB base64，慢，可能超时）
    GH_TOKEN=... python tools/push_via_api.py your-github-user/aiprice-prototype main --include-db

特性：
    - 新建的 commit 以远端当前 head 为 parent → 历史连线保留，是快进推送，不需 force
    - tree 用「全新」而非 base_tree → 远端里路径错误的重复目录（adapters/adapters、
      reviews/reviews）会被自然清掉，不会残留
    - blob 并行上传；单请求失败重试 3 次
    - 幂等：可重复运行，每次都基于最新 head 生成一个新提交
"""

import base64
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

API = "https://api.github.com"
TOKEN = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")


def api(path, method="GET", data=None, timeout=120, retries=3):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    last = None
    for attempt in range(retries):
        req = urllib.request.Request(
            API + path,
            data=body,
            method=method,
            headers={
                "Authorization": "token " + TOKEN,
                "Accept": "application/vnd.github+json",
                "User-Agent": "wb-push-via-api",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:400]
            # 4xx 不重试（除 429），直接抛
            if 400 <= e.code < 500 and e.code != 429:
                raise SystemExit(f"HTTP {e.code} {method} {path}\n{detail}")
            last = f"HTTP {e.code} {detail}"
        except Exception as e:  # 网络中断、超时
            last = repr(e)
        if attempt < retries - 1:
            print(f"    重试 {attempt + 1}/{retries - 1}（{last}）", flush=True)
            time.sleep(1.5 * (attempt + 1))
    raise SystemExit(f"请求失败 {method} {path}\n{last}")


def blob_sha(data):
    """按 git blob 格式算 SHA1：sha1('blob <len>\\0' + content)。

    必须按**实际要上传的字节**算，不能用 git ls-files 给的 sha——
    本机 core.autocrlf=true，索引里存 LF、工作区是 CRLF，两者 sha 不同。
    拿索引 sha 去比对会把没变的文件误判成有变化。
    """
    h = hashlib.sha1()
    h.update(b"blob %d\0" % len(data))
    h.update(data)
    return h.hexdigest()


def local_files(include_db):
    """返回 {相对路径: (git_mode, 绝对路径)}，来自 git 索引（尊重 .gitignore 与已跟踪状态）。"""
    out = subprocess.run(
        ["git", "ls-files", "-s", "-z"], capture_output=True, cwd=ROOT
    )
    if out.returncode != 0:
        raise SystemExit("git ls-files 失败：" + out.stderr.decode("utf-8", "replace"))
    files = {}
    for rec in out.stdout.split(b"\0"):
        if not rec:
            continue
        meta, path = rec.split(b"\t", 1)
        mode, _sha, _stage = meta.decode().split()
        rel = path.decode("utf-8")
        if not include_db and rel.endswith(".db"):
            continue
        abs_path = os.path.join(ROOT, rel)
        if not os.path.isfile(abs_path):
            print(f"  ! 索引有但磁盘缺失，跳过：{rel}")
            continue
        files[rel] = (mode, abs_path)
    return files


def remote_tree_index(tree_sha):
    """拉远端整棵树（recursive），返回 {path: blob_sha}。失败则返回空 dict（退化为全量上传）。"""
    try:
        _, res = api(f"/repos/{REPO}/git/trees/{tree_sha}?recursive=1", timeout=60)
    except SystemExit:
        return {}
    return {it["path"]: it["sha"] for it in res.get("tree", []) if it["type"] == "blob"}


def upload_blob(item):
    rel, mode, sha, data = item
    payload = base64.b64encode(data).decode("ascii")
    _status, res = api(f"/repos/{REPO}/git/blobs", "POST",
                       {"content": payload, "encoding": "base64"}, timeout=300)
    return res["sha"]


def build_tree(mapping):
    """mapping: {path: blob_sha} → 递归建 tree，返回根 tree sha。"""
    root = {}
    for path, sha in mapping.items():
        node = root
        parts = path.split("/")
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = sha

    def create(node):
        entries = []
        for name, val in node.items():
            if isinstance(val, dict):
                entries.append({"path": name, "mode": "040000", "type": "tree",
                                "sha": create(val)})
            else:
                entries.append({"path": name, "mode": val[0], "type": "blob",
                                "sha": val[1]})
        status, res = api(f"/repos/{REPO}/git/trees", "POST", {"tree": entries})
        return res["sha"]

    return create(root)


def main():
    global REPO, ROOT
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    include_db = "--include-db" in sys.argv
    if not args or "/" not in args[0]:
        raise SystemExit("用法：GH_TOKEN=xxx python tools/push_via_api.py owner/repo [branch] [--include-db]")
    REPO = args[0]
    BRANCH = args[1] if len(args) > 1 else "main"
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if not TOKEN:
        raise SystemExit("缺少 GH_TOKEN 环境变量")

    # 1. 远端当前 head（作为 parent，保证快进）
    _, ref = api(f"/repos/{REPO}/git/ref/heads/{BRANCH}")
    parent = ref["object"]["sha"]
    _, pcommit = api(f"/repos/{REPO}/git/commits/{parent}")
    print(f"远端 {BRANCH} 当前 head: {parent[:7]}（{pcommit['message'].splitlines()[0][:40]}）")

    # 2. 本地文件
    files = local_files(include_db)
    total = sum(os.path.getsize(p) for _m, p in files.values())
    print(f"待推文件 {len(files)} 个，合计 {total / 1024:.0f} KB")

    # 3. 比对远端，只上传变化的 blob（按实际字节算 blob sha，见 blob_sha 注释）
    print("比对远端…", flush=True)
    remote_idx = remote_tree_index(pcommit["tree"]["sha"])
    mapping, todo, reused = {}, [], 0
    for rel, (mode, abs_path) in files.items():
        with open(abs_path, "rb") as f:
            data = f.read()
        sha = blob_sha(data)
        if remote_idx.get(rel) == sha:
            mapping[rel] = (mode, sha)
            reused += 1
        else:
            todo.append((rel, mode, sha, data))
    print(f"  未变化复用 {reused} 个，需上传 {len(todo)} 个", flush=True)
    gone = [p for p in remote_idx if p not in files]
    if gone:
        print(f"  远端将删除 {len(gone)} 个本地不存在的文件（例：{gone[0]}）", flush=True)

    if todo:
        print("上传 blob…", flush=True)
        with ThreadPoolExecutor(max_workers=8) as pool:
            for i, (item, new_sha) in enumerate(zip(todo, pool.map(upload_blob, todo)), 1):
                rel, mode, _sha, _data = item
                mapping[rel] = (mode, new_sha)
                if i % 10 == 0 or i == len(todo):
                    print(f"  {i}/{len(todo)}", flush=True)

    exec_suspect = [rel for rel, (mode, _s) in mapping.items() if mode == "100755"]

    # 4. 建 tree、commit、更新 ref
    print("建 tree…", flush=True)
    tree_sha = build_tree(mapping)
    print(f"  tree {tree_sha[:7]}")

    msg = os.environ.get("GH_COMMIT_MSG") or (
        f"v2.14 全量同步：代码 {len(files)} 个文件（Git Data API 推送）\n\n"
        f"本机 git 协议不通（系统代理拒绝 CONNECT github.com:443，返回 502），\n"
        f"改用 Git Data API 完成推送：blob → tree → commit → 更新 ref。\n"
        f"tree 用全新构建：远端 v2.9 快照里 adapters/adapters、reviews/reviews\n"
        f"多套的一层目录已清除，路径归正。parent 指向远端 head，历史连线保留。"
    )
    _, commit = api(f"/repos/{REPO}/git/commits", "POST", {
        "message": msg, "tree": tree_sha, "parents": [parent]})
    print(f"新 commit {commit['sha'][:7]}")

    status, _ = api(f"/repos/{REPO}/git/refs/heads/{BRANCH}", "PATCH",
                    {"sha": commit["sha"], "force": False})
    print(f"更新 ref {BRANCH} -> {status}")

    print()
    print(f"✅ 推送完成：https://github.com/{REPO}/tree/{BRANCH}")
    if exec_suspect:
        print(f"   可执行文件（mode 100755）：{', '.join(exec_suspect)}")


if __name__ == "__main__":
    REPO = ROOT = None
    main()
