#!/usr/bin/env bash
# 把本地 21 个提交（v2.12 → v2.14 完整历史）推到 GitHub 已有仓库。
#
# 用法（在项目根目录或任意位置都行）：
#   bash tools/push-to-github.sh                      # 交互式，会让你输仓库地址
#   bash tools/push-to-github.sh your-github-user/bijia         # 简写
#   bash tools/push-to-github.sh https://github.com/your-github-user/bijia.git
#   bash tools/push-to-github.sh git@github.com:your-github-user/bijia.git
#
# 推送时会弹出 GitHub 登录窗口（Git Credential Manager），登录一次即可，不用手输令牌。

set -u

cd "$(dirname "$0")/.." || { echo "找不到项目目录"; exit 1; }

ARG="${1:-}"
if [ -z "$ARG" ]; then
  printf '仓库地址（如 your-github-user/bijia 或完整 https 地址）：'
  read -r ARG
fi
[ -z "$ARG" ] && { echo "没给仓库地址，退出。"; exit 1; }

case "$ARG" in
  http*|git@*) URL="$ARG" ;;
  */*)         URL="https://github.com/$ARG.git" ;;
  *)           echo "看不懂的地址：$ARG（应为 your-github-user/bijia 这种形式）"; exit 1 ;;
esac

BRANCH="$(git branch --show-current)"
COUNT="$(git rev-list --count HEAD)"
SIZE="$(du -sm .git 2>/dev/null | cut -f1)"

echo "目标仓库：$URL"
echo "本地提交：$COUNT 个（分支 $BRANCH，.git 约 ${SIZE}MB）"

if [ -n "$(git status --porcelain)" ]; then
  echo "⚠  工作区有未提交改动，这些不会被推送（只推已提交的内容）："
  git status --short | sed 's/^/    /'
  printf '继续？[y/N] '
  read -r ans
  case "$ans" in y|Y) ;; *) echo "已取消。"; exit 1 ;; esac
fi

if git remote get-url origin >/dev/null 2>&1; then
  OLD="$(git remote get-url origin)"
  [ "$OLD" = "$URL" ] || { echo "origin 原为 $OLD，改为 $URL"; git remote set-url origin "$URL"; }
else
  git remote add origin "$URL"
fi

echo "--- 推送中（首次会弹 GitHub 登录窗）---"
if git push -u origin "$BRANCH"; then
  echo
  echo "✅ 推送成功：$COUNT 个提交已上到 $URL"
  git log --oneline -3 | sed 's/^/    /'
  exit 0
fi

echo
echo "直推被拒。常见两种原因："
echo "  A) 远端仓库非空（有 README 等），需要先合并历史"
echo "  B) 没有写权限（仓库名错 / 不是你的账号 / 被保护）"
printf '先尝试合并远端历史再推？会保留双方内容 [y/N] '
read -r ans
case "$ans" in y|Y) ;; *) echo "已停止，未做任何改动。"; exit 1 ;; esac

if git pull --rebase --allow-unrelated-histories origin "$BRANCH"; then
  if git push -u origin "$BRANCH"; then
    echo "✅ 合并后推送成功"
    exit 0
  fi
else
  git rebase --abort 2>/dev/null
  echo "❌ 合并出现冲突，已回退到推送前状态。有两种走法："
  echo "   1) 远端那个仓是空的/可覆盖 → 用覆盖方式：git push -f origin $BRANCH"
  echo "   2) 想保留远端内容 → 把上面的冲突提示发我，我给具体解冲突步骤"
  exit 1
fi

echo "❌ 合并成功但推送仍失败，请把上面的报错发我。"
exit 1
