#!/usr/bin/env bash
# 一键挂载仓库统一 Git Hooks（支持主仓库与任意 Git Worktree）。
# Paseo 创建新 worktree 时也会通过 paseo.json 的 worktree.setup 自动执行本脚本。
set -euo pipefail

QUIET=0
if [ "${1:-}" = "--quiet" ]; then
  QUIET=1
fi

ROOT="$(git rev-parse --show-toplevel)"
chmod +x "${ROOT}"/.githooks/pre-commit "${ROOT}"/.githooks/pre-push \
         "${ROOT}"/scripts/*.sh "${ROOT}"/scripts/*.py 2>/dev/null || true

# core.hooksPath 在 git 仓库及关联 worktree 中统一指向 .githooks
git -C "${ROOT}" config core.hooksPath .githooks

CURRENT="$(git -C "${ROOT}" config --get core.hooksPath || true)"
if [ "${CURRENT}" != ".githooks" ]; then
  echo "🔴 core.hooksPath 设置失败（当前值：${CURRENT:-空}）" >&2
  exit 1
fi

if [ "${QUIET}" -eq 0 ]; then
  echo "✅ 已挂载 Git Hooks：core.hooksPath = ${CURRENT}（仓库：${ROOT}）"
fi
