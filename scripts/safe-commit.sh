#!/bin/zsh
# 在共享 checkout 场景下安全原子提交（多道校验 + Compare-And-Swap）：
#   (0) 基线核验：read-tree 时的 BASE 必须仍是分支当前 HEAD
#   (1) 文件名双向差集：绝不多带、也不漏掉文件
#   (2) 删除行审查：禁止删掉不属于本次范围的他人标记（附量具阳性自测）
#   (2b) 防泄密 4 重扫描（因 commit-tree 不跑 git hook，此处强制亲自调用）
#   (2c) 防幽灵删除检查（索引删了但磁盘还在）
#   (3) commit-tree + update-ref <new> <base> CAS 原子提交
#
# 用法：
#   zsh scripts/safe-commit.sh <私有索引路径> <提交消息文件> <分支名> <read-tree时的基线commit> <禁止删除标记,逗号分隔|-> <预期修改文件...>
set -u

# 必须在 zsh 下执行：bash 中无 print 内建，会导致检查输出异常且存在静默放行风险。
if [ -z "${ZSH_VERSION:-}" ]; then
  echo "🔴 safe-commit.sh 必须使用 zsh 执行（./scripts/safe-commit.sh 或 zsh scripts/safe-commit.sh）。" >&2
  exit 1
fi

if [ "$#" -lt 6 ]; then
  print -r -- "用法: zsh scripts/safe-commit.sh <索引路径> <消息文件> <分支> <基线commit> <禁删标记|-> <文件...>" >&2
  exit 2
fi

IDX="$1"; MSG="$2"; BRANCH="$3"; BASE_AT_READTREE="$4"; FORBID="$5"; shift 5
WANT=("$@")

case "$IDX" in
  *'$$'*)
    print -r -- "🔴 索引路径含字面 \$\$（每次调用 PID 不同），中止"
    exit 1
    ;;
esac

ROOT="$(git rev-parse --show-toplevel)"
export GIT_INDEX_FILE="$IDX"

BASE=$(git rev-parse "$BASE_AT_READTREE") || { print -r -- "🔴 无法解析基线 ${BASE_AT_READTREE}"; exit 1; }
CUR=$(git rev-parse "refs/heads/${BRANCH}") || { print -r -- "🔴 无法解析分支 refs/heads/${BRANCH}"; exit 1; }

if [ "$BASE" != "$CUR" ]; then
  print -r -- "🔴 索引基线 ${BASE:0:8} 已过期，分支 ${BRANCH} 已推进到 ${CUR:0:8}。"
  print -r -- "   期间新增 $(git rev-list --count "${BASE}..${CUR}") 个提交："
  git log --oneline "${BASE}..${CUR}" | sed 's/^/     /'
  print -r -- "   请基于最新基线重新 read-tree 并合并后再提交。"
  exit 1
fi
print -r -- "✅ (0) 索引基线 ${BASE:0:8} 仍是 ${BRANCH} 当前值"

# (1) 文件名双向差集
git diff --cached --name-only "$BASE" | sort > "${IDX}.actual"
print -rl -- "${WANT[@]}" | sort > "${IDX}.want"
EXTRA=$(comm -13 "${IDX}.want" "${IDX}.actual")
MISS=$(comm -23 "${IDX}.want" "${IDX}.actual")
[ -n "$EXTRA" ] && { print -r -- "🔴 索引多了非预期文件："; print -r -- "$EXTRA" | sed 's/^/    /'; exit 1; }
[ -n "$MISS" ]  && { print -r -- "🔴 索引缺少预期文件：";   print -r -- "$MISS"  | sed 's/^/    /'; exit 1; }
print -r -- "✅ (1) 文件名双向差集为空（${#WANT[@]} 个文件）"

# (2) 删除行审查
if [ "$FORBID" != "-" ]; then
  git diff --cached "$BASE" | grep '^-' | grep -v '^---' > "${IDX}.del"
  NDEL=$(wc -l < "${IDX}.del" | tr -d ' ')
  HIT=0
  for m in ${(s:,:)FORBID}; do
    n=$(grep -cF -- "$m" "${IDX}.del" || true)
    if [ "${n:-0}" -gt 0 ]; then
      print -r -- "🔴 删除行命中禁止标记 '${m}'（${n} 行）"
      HIT=1
    fi
  done
  [ "$HIT" = 1 ] && { print -r -- "   → 索引疑似过期，别人的改动会被误删。请重新合并。"; exit 1; }
  if [ "$NDEL" -gt 0 ]; then
    probe=$(head -1 "${IDX}.del" | sed 's/^-//' | cut -c1-24)
    if [ -n "$probe" ] && ! grep -qF -- "$probe" "${IDX}.del"; then
      print -r -- "🔴 删除行量具自测失败，中止"
      exit 1
    fi
  fi
  print -r -- "✅ (2) ${NDEL} 条删除行通过禁删标记审查（量具已自测）"
fi

# (2b) 防泄密
if ! python3 "${ROOT}/scripts/check-secrets.py" --staged; then
  print -r -- "🔴 检测到敏感配置或密钥，中止提交"
  exit 1
fi
print -r -- "✅ (2b) 防泄密检查通过"

# (2c) 防幽灵删除
if ! python3 "${ROOT}/scripts/check-ghost-deletions.py"; then
  print -r -- "🔴 检测到「索引删了、磁盘还在」的文件，中止提交"
  exit 1
fi
print -r -- "✅ (2c) 防幽灵删除检查通过"

# (3) Compare-And-Swap 原子更新引用
NOW=$(git rev-parse "refs/heads/${BRANCH}")
if [ "$BASE" != "$NOW" ]; then
  print -r -- "🔴 校验期间 ${BRANCH} 从 ${BASE:0:8} 推进到 ${NOW:0:8}，中止"
  exit 1
fi
TREE=$(git write-tree)
NEW=$(git commit-tree "$TREE" -p "$BASE" -F "$MSG")
if git update-ref -m "safe-commit" "refs/heads/${BRANCH}" "$NEW" "$BASE"; then
  print -r -- "✅ (3) 已提交 ${NEW:0:8}（父 ${BASE:0:8}，CAS 成功）"
else
  print -r -- "🔴 CAS 失败：期间他人已提交，未改动任何引用。"
  exit 1
fi
