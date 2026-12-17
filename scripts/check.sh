#!/usr/bin/env bash
# 单一真相质量门禁总控：本地手动检查、Git Hooks（pre-commit / pre-push）与 GitHub Actions CI
# 全部调用本脚本，消除规则分叉。
#
# 用法：
#   bash scripts/check.sh fast       提交前快门禁（<=15s）
#   bash scripts/check.sh full       推送前 / CI 全量门禁（含自检、构建与性能插件）
#   bash scripts/check.sh self-test  仅执行全部核心量具阳性/阴性对照自检
#
# 环境变量：
#   CHECK_NO_CACHE=1   强制禁用子树哈希缓存与 fast->full 同树复用
#   CHECK_WORKERS=6    并发 worker 上限（默认 6，给桌面应用留余量）
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODE="${1:-full}"
CHECK_WORKERS="${CHECK_WORKERS:-6}"
export REPO_ROOT CHECK_MODE="${MODE}" CHECK_WORKERS

FAILED=()

run_gate() {
  local name="$1"; shift
  echo ""
  echo "▶ ${name}"
  if "$@"; then
    echo "  ✓ ${name}"
  else
    echo "  ✗ ${name}"
    FAILED+=("${name}")
  fi
}

# --- 核心通用门禁 ---

gate_shell_health() {
  local sh_count=0
  local bad=0
  while IFS= read -r f; do
    sh_count=$((sh_count + 1))
    local first_line
    first_line="$(head -n 1 "${f}")"
    if [[ "${first_line}" == *"zsh"* ]]; then
      if command -v zsh >/dev/null 2>&1; then
        zsh -n "${f}" || bad=1
      fi
    else
      bash -n "${f}" || bad=1
    fi
  done < <(find "${REPO_ROOT}/scripts" "${REPO_ROOT}/.githooks" -maxdepth 3 -type f \( -name "*.sh" -o -path "*/.githooks/*" \) 2>/dev/null | sort)
  if [ "${sh_count}" -eq 0 ]; then
    echo "    🔴 未发现任何 shell 脚本 —— Fail-Closed"
    return 1
  fi
  echo "    已语法校验 ${sh_count} 个 shell 脚本"
  python3 "${REPO_ROOT}/scripts/lint-shell-vars.py" "${REPO_ROOT}/scripts" "${REPO_ROOT}/.githooks" || bad=1
  return "${bad}"
}

gate_secrets() {
  if [ -n "${GIT_INDEX_FILE:-}" ]; then
    python3 "${REPO_ROOT}/scripts/check-secrets.py" --staged
  else
    python3 "${REPO_ROOT}/scripts/check-secrets.py" --tree
  fi
}

gate_ghost_deletions() {
  if [ -z "${GIT_INDEX_FILE:-}" ]; then
    echo "    不在提交流程中（无 GIT_INDEX_FILE），跳过暂存区幽灵删除检查"
    return 0
  fi
  python3 "${REPO_ROOT}/scripts/check-ghost-deletions.py"
}

gate_stale_deletions() {
  if [ -z "${GIT_INDEX_FILE:-}" ]; then
    echo "    不在提交流程中（无 GIT_INDEX_FILE），跳过暂存区陈旧删除检查"
    return 0
  fi
  if ! git -C "${REPO_ROOT}" rev-parse --verify -q HEAD >/dev/null 2>&1; then
    echo "    首个提交（无 HEAD 历史），跳过陈旧删除检查"
    return 0
  fi
  if git -C "${REPO_ROOT}" diff --cached --quiet HEAD 2>/dev/null; then
    echo "    暂存区相对 HEAD 无变更，跳过"
    return 0
  fi
  python3 "${REPO_ROOT}/scripts/check-stale-deletions.py"
}

gate_self_tests() {
  python3 "${REPO_ROOT}/scripts/lint-shell-vars.py" --self-test || return 1
  python3 "${REPO_ROOT}/scripts/check-secrets.py" --self-test || return 1
  python3 "${REPO_ROOT}/scripts/check-ghost-deletions.py" --self-test || return 1
  python3 "${REPO_ROOT}/scripts/check-stale-deletions.py" --self-test || return 1
  python3 "${REPO_ROOT}/scripts/check-module-cache.py" --self-test || return 1
  python3 "${REPO_ROOT}/scripts/guard-bash.py" --self-test || return 1
}

gate_paseo_json() {
  local pj="${REPO_ROOT}/paseo.json"
  if [ ! -f "${pj}" ]; then
    echo "    🔴 缺少 paseo.json"
    return 1
  fi
  python3 - "${pj}" <<'PY'
import json, sys
p = sys.argv[1]
data = json.load(open(p, encoding="utf-8"))
assert isinstance(data, dict), "paseo.json 顶层必须为对象"
wt = data.get("worktree", {})
assert isinstance(wt, dict) and wt.get("setup"), "paseo.json 缺少 worktree.setup"
print("    paseo.json 合法且已配置 worktree.setup")
PY
}

# --- 可插拔技术栈门禁自动发现（scripts/gates/fast-*.sh 与 full-*.sh） ---

run_plugin_gates() {
  local prefix="$1"
  local found=0
  local script
  for script in "${REPO_ROOT}/scripts/gates/${prefix}"-*.sh; do
    [ -e "${script}" ] || continue
    found=1
    local base
    base="$(basename "${script}")"
    if [ ! -x "${script}" ]; then
      run_gate "插件门禁 ${base}" bash -c "echo '🔴 ${base} 缺少可执行权限（请 chmod +x）' >&2; exit 1"
    else
      run_gate "插件门禁 ${base}" bash "${script}"
    fi
  done
  if [ "${found}" -eq 0 ]; then
    echo ""
    echo "  ℹ️  scripts/gates/${prefix}-*.sh 暂无技术栈插件（预留扩展槽位）"
  fi
}

# --- Fail-Closed 树哈希与子树缓存 ---

check_tree_fingerprint() {
  if [ -n "${GIT_INDEX_FILE:-}" ]; then
    if [ -z "$(git -C "${REPO_ROOT}" diff --name-only 2>/dev/null)" ] &&
       [ -z "$(git -C "${REPO_ROOT}" ls-files --others --exclude-standard 2>/dev/null)" ]; then
      git -C "${REPO_ROOT}" write-tree 2>/dev/null || true
    fi
    return
  fi
  if [ -z "$(git -C "${REPO_ROOT}" status --porcelain 2>/dev/null)" ]; then
    git -C "${REPO_ROOT}" rev-parse 'HEAD^{tree}' 2>/dev/null || true
  fi
}

MOD_CACHE_PY="${REPO_ROOT}/scripts/check-module-cache.py"

module_cache_hit() {
  local mod="$1"
  [ -n "${TREE_FP:-}" ] || return 1
  python3 -B "${MOD_CACHE_PY}" check "${REPO_ROOT}" "${mod}" "${TREE_FP}" 2>/dev/null
}

module_cache_record() {
  local mod="$1"
  [ -n "${TREE_FP:-}" ] || return 0
  python3 -B "${MOD_CACHE_PY}" record "${REPO_ROOT}" "${mod}" "${TREE_FP}" >/dev/null 2>&1 || true
}

run_cached_gate() {
  local mod="$1" name="$2"; shift 2
  local hit
  if hit=$(module_cache_hit "${mod}"); then
    local fp age
    read -r fp age <<<"${hit}"
    echo ""
    echo "▶ ${name}"
    echo "    未改动，复用 ${age}s 前通过记录（${fp}；设 CHECK_NO_CACHE=1 可强跑）"
    echo "  ✓ ${name}"
    return 0
  fi
  echo ""
  echo "▶ ${name}"
  if "$@"; then
    echo "  ✓ ${name}"
    module_cache_record "${mod}"
  else
    echo "  ✗ ${name}"
    FAILED+=("${name}")
  fi
}

# --- 主调度流程 ---

if [ "${MODE}" = "self-test" ]; then
  echo "═══ 核心量具自检（self-test）═══"
  run_gate "全部守卫量具阳性/阴性对照自检" gate_self_tests
  echo ""
  if [ "${#FAILED[@]}" -eq 0 ]; then
    echo "═══ 全部量具自检通过 ═══"
    exit 0
  fi
  echo "═══ 自检失败：${FAILED[*]} ═══"
  exit 1
fi

if [ "${MODE}" != "fast" ] && [ "${MODE}" != "full" ]; then
  echo "🔴 未知模式：${MODE}（仅支持 fast | full | self-test）" >&2
  exit 2
fi

echo "═══ 项目质量门禁（${MODE}）═══"

GIT_DIR_PATH="$(git -C "${REPO_ROOT}" rev-parse --git-dir 2>/dev/null || true)"
STAMP_FILE=""
if [ -n "${GIT_DIR_PATH}" ]; then
  if [[ "${GIT_DIR_PATH}" != /* ]]; then
    GIT_DIR_PATH="${REPO_ROOT}/${GIT_DIR_PATH}"
  fi
  STAMP_FILE="${GIT_DIR_PATH}/project-fast-pass"
fi
TREE_FP="$(check_tree_fingerprint)"

REUSED_FAST=0
if [ "${MODE}" = "full" ] && [ -z "${CI:-}" ] && [ -z "${CHECK_NO_CACHE:-}" ] &&
   [ -n "${TREE_FP}" ] && [ -n "${STAMP_FILE}" ] && [ -f "${STAMP_FILE}" ]; then
  read -r stamp_tree stamp_ts <"${STAMP_FILE}" 2>/dev/null || true
  now_ts="$(date +%s)"
  if [ -n "${stamp_tree:-}" ] && [ -n "${stamp_ts:-}" ] && [ "${stamp_tree}" = "${TREE_FP}" ]; then
    age=$((now_ts - stamp_ts))
    if [ "${age}" -ge 0 ] && [ "${age}" -le 1800 ]; then
      REUSED_FAST=1
      echo ""
      echo "  ✓ 复用 ${age}s 前同树哈希（${TREE_FP:0:8}）刚通过的 fast 门禁（设 CHECK_NO_CACHE=1 可强跑）"
    fi
  fi
fi

if [ "${REUSED_FAST}" -eq 0 ]; then
  run_cached_gate "core_shell" "Shell 语法与变量名吞噬体检" gate_shell_health
  run_gate "Paseo 配置合法性校验" gate_paseo_json
  run_gate "防幽灵删除检查（索引删了磁盘还在）" gate_ghost_deletions
  run_gate "防陈旧删除检查（未误删他人最近新增行）" gate_stale_deletions
  run_plugin_gates "fast"
fi

# 防泄密在任何模式下每次必跑，不走缓存
run_gate "防泄密 4 重扫描（敏感文件/哨兵/私钥/密钥）" gate_secrets

if [ "${MODE}" = "full" ]; then
  run_cached_gate "core_selftest" "核心量具阳性/阴性对照自检" gate_self_tests
  run_plugin_gates "full"
fi

echo ""
if [ "${#FAILED[@]}" -eq 0 ]; then
  if [ "${MODE}" = "fast" ] && [ -n "${TREE_FP}" ] && [ -n "${STAMP_FILE}" ]; then
    printf '%s %s\n' "${TREE_FP}" "$(date +%s)" >"${STAMP_FILE}" 2>/dev/null || true
  fi
  echo "═══ 全部通过（${MODE}）═══"
  exit 0
fi

echo "═══ 门禁失败（${MODE}）：${FAILED[*]} ═══"
exit 1
