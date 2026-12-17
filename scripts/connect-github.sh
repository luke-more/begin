#!/usr/bin/env bash
# 一键关联 GitHub 远程仓库并推送 main 分支（自动触发 pre-push 全量门禁）。
#
# 用法：
#   bash scripts/connect-github.sh <github-repo-url>
# 示例：
#   bash scripts/connect-github.sh https://github.com/yourname/project-001.git
#   bash scripts/connect-github.sh git@github.com:yourname/project-001.git
set -euo pipefail

if [ "$#" -lt 1 ]; then
  echo "用法：bash scripts/connect-github.sh <github-repo-url>" >&2
  echo "示例：bash scripts/connect-github.sh https://github.com/<owner>/<repo>.git" >&2
  exit 2
fi

REPO_URL="$1"
ROOT="$(git rev-parse --show-toplevel)"

# 确保门禁 hooks 已挂载
bash "${ROOT}/scripts/setup-hooks.sh" --quiet

if git -C "${ROOT}" remote get-url origin >/dev/null 2>&1; then
  OLD_URL="$(git -C "${ROOT}" remote get-url origin)"
  echo "ℹ️  更新 origin：${OLD_URL} -> ${REPO_URL}"
  git -C "${ROOT}" remote set-url origin "${REPO_URL}"
else
  echo "ℹ️  添加 origin：${REPO_URL}"
  git -C "${ROOT}" remote add origin "${REPO_URL}"
fi

echo "▶ 推送 main 分支到 origin（将自动触发 pre-push 全量门禁）..."
git -C "${ROOT}" push -u origin main

echo ""
echo "✅ 已成功关联并推送至 GitHub：${REPO_URL}"
echo "ℹ️  建议下一步在 GitHub 仓库 Settings -> Branches 中为 main 开启分支保护："
echo "   - Require a pull request before merging"
echo "   - Require status checks to pass before merging (Full Quality Gates)"
echo "   - Do not allow bypassing the above settings / 禁止 force push"
echo "ℹ️  此后通过 Paseo 创建新 Worktree 时，请显式使用 --base origin/main。"
