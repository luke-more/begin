#!/usr/bin/env python3
"""防陈旧删除守卫：提交前拦截「把最近 N 个提交刚新增的可辨认行删掉」。

核心设计原则：
1. 必须从 `HEAD` 对象树统计样板行频次（`git cat-file --batch`），绝不读磁盘，
   避免其他 Agent 未提交的脏文件污染分母导致静默放行。
2. Diff 解析同时追踪 `--- a/` 与 `+++ b/`，确保整文件删除（`+++ /dev/null`）不会漏报。
3. 报告按文件聚合，永不因单文件命中过多而截断其他受影响文件的清单。
4. 保留全部来源提交（不截断为第一个来源），便于准确溯源。

用法：
  check-stale-deletions.py              检查暂存区相对 HEAD 的删除行
  check-stale-deletions.py <commit>     复核指定历史提交
  check-stale-deletions.py --self-test  在隔离临时仓库跑阳性/阴性对照自检
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile

_TRIVIAL = re.compile(r"^[\s{}()\[\];,>.`'\"]*$")
_COMMON_MAX = 2
_SOURCE_EXTS = (
    ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".py", ".sh", ".go", ".rs", ".swift", ".java", ".kt",
    ".css", ".scss", ".html", ".json", ".yaml", ".yml", ".toml", ".md",
)


def _clean_git_env(keep_index: bool = True) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    if keep_index and "GIT_INDEX_FILE" in os.environ:
        env["GIT_INDEX_FILE"] = os.environ["GIT_INDEX_FILE"]
    return env


def git(*args: str, cwd: str | None = None, keep_index: bool = True) -> str:
    r = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        env=_clean_git_env(keep_index=keep_index),
    )
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 失败 (exit {r.returncode}): {r.stderr.strip()}")
    return r.stdout


def extract_lines(diff: str, sign: str) -> dict[str, list[str]]:
    """按文件提取 diff 中的增行（+）或删行（-），完整覆盖整文件删除。"""
    out: dict[str, list[str]] = {}
    cur: str | None = None
    prev_a: str | None = None
    for line in diff.splitlines():
        if line.startswith("--- "):
            prev_a = line[6:] if line.startswith("--- a/") else None
            cur = None
        elif line.startswith("+++ "):
            cur = line[6:] if line.startswith("+++ b/") else prev_a
            if cur:
                out.setdefault(cur, [])
        elif cur and line.startswith(sign) and not line.startswith(sign * 3):
            out[cur].append(line[1:])
    return out


def tree_frequency(ref: str = "HEAD", cwd: str | None = None, keep_index: bool = True) -> dict[str, int]:
    files = [f for f in git("ls-tree", "-r", "--name-only", ref, cwd=cwd, keep_index=keep_index).splitlines() if f]
    want = [f for f in files if f.endswith(_SOURCE_EXTS)]
    if not want:
        raise RuntimeError(f"{ref} 上未列出任何源码文件 —— 量具不可信（Fail-Closed）")
    req = "".join(f"{ref}:{f}\n" for f in want)
    proc = subprocess.run(
        ["git", "cat-file", "--batch"],
        input=req.encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        env=_clean_git_env(keep_index=keep_index),
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git cat-file --batch 失败：{proc.stderr.decode('utf-8', 'replace')}")
    freq: dict[str, int] = {}
    buf, pos = proc.stdout, 0
    while pos < len(buf):
        nl = buf.find(b"\n", pos)
        if nl < 0:
            break
        header = buf[pos:nl].decode("utf-8", "replace")
        pos = nl + 1
        parts = header.rsplit(" ", 2)
        if len(parts) != 3 or parts[1] != "blob":
            continue
        size = int(parts[2])
        body = buf[pos : pos + size].decode("utf-8", "replace")
        pos += size + 1
        for raw in body.splitlines():
            t = raw.strip()
            if t:
                freq[t] = freq.get(t, 0) + 1
    if not freq:
        raise RuntimeError(f"{ref} 的 blob 未读到任何有效文本行 —— 量具不可信（Fail-Closed）")
    return freq


def is_distinctive(line: str, freq: dict[str, int]) -> bool:
    t = line.strip()
    if len(t) < 12 or _TRIVIAL.match(t):
        return False
    return freq.get(t, 0) <= _COMMON_MAX


def recent_additions(
    base_ref: str,
    window_commits: int,
    freq: dict[str, int],
    *,
    cwd: str | None = None,
    keep_index: bool = True,
) -> tuple[dict[str, list[tuple[str, str]]], list[str]]:
    revs = git("rev-list", "-n", str(window_commits), base_ref, cwd=cwd, keep_index=keep_index).split()
    if not revs:
        raise RuntimeError("读不到任何最近提交 —— 量具不可信（Fail-Closed）")
    added: dict[str, list[tuple[str, str]]] = {}
    for rev in revs:
        subj = git("log", "-1", "--format=%h %ad %s", "--date=format:%H:%M:%S", rev, cwd=cwd, keep_index=keep_index).strip()
        d = git("show", "--format=", "--unified=0", rev, cwd=cwd, keep_index=keep_index)
        for path, ls in extract_lines(d, "+").items():
            for l in ls:
                if is_distinctive(l, freq):
                    added.setdefault(l.strip(), []).append((subj, path))
    return added, revs


def inspect_stale(
    window: int,
    target: str | None = None,
    *,
    cwd: str | None = None,
    keep_index: bool = True,
) -> tuple[list[tuple[str, str, list[tuple[str, str]]]], int, int, int]:
    head_ok = subprocess.run(
        ["git", "rev-parse", "--verify", "-q", "HEAD"],
        cwd=cwd,
        capture_output=True,
        env=_clean_git_env(keep_index=keep_index),
    ).returncode == 0
    if not head_ok:
        return [], 0, 0, 0

    if target:
        parent_ref = target + "^"
        freq = tree_frequency(parent_ref, cwd=cwd, keep_index=keep_index)
        diff = git("show", "--format=", "--unified=0", target, cwd=cwd, keep_index=keep_index)
        added, revs = recent_additions(parent_ref, window, freq, cwd=cwd, keep_index=keep_index)
    else:
        freq = tree_frequency("HEAD", cwd=cwd, keep_index=keep_index)
        diff = git("diff", "--cached", "--unified=0", "HEAD", cwd=cwd, keep_index=keep_index)
        added, revs = recent_additions("HEAD", window, freq, cwd=cwd, keep_index=keep_index)

    deleted = extract_lines(diff, "-")
    hits: list[tuple[str, str, list[tuple[str, str]]]] = []
    ndel = 0
    for path, ls in deleted.items():
        for l in ls:
            if not is_distinctive(l, freq):
                continue
            ndel += 1
            src = added.get(l.strip())
            if src:
                hits.append((path, l.strip(), src))
    return hits, len(revs), len(added), ndel


def self_test() -> int:
    failed = 0
    with tempfile.TemporaryDirectory(prefix="stale-del-selftest-") as td:
        git("init", "-q", cwd=td, keep_index=False)
        git("config", "user.email", "t@example.com", cwd=td, keep_index=False)
        git("config", "user.name", "Test", cwd=td, keep_index=False)

        p1 = os.path.join(td, "app.py")
        p2 = os.path.join(td, "helper.py")
        open(p1, "w", encoding="utf-8").write("def base_func():\n    return 'baseline_value_001'\n")
        git("add", "app.py", cwd=td, keep_index=False)
        git("commit", "-q", "-m", "init", cwd=td, keep_index=False)

        # 别人刚落地的功能行与新文件
        open(p1, "a", encoding="utf-8").write("def peer_feature_alpha():\n    return 'unique_peer_line_alpha'\n")
        open(p2, "w", encoding="utf-8").write("def peer_helper_beta():\n    return 'unique_peer_helper_beta'\n")
        git("add", "app.py", "helper.py", cwd=td, keep_index=False)
        git("commit", "-q", "-m", "peer add features", cwd=td, keep_index=False)

        # 阳性 1：覆盖删除别人刚加的同文件行
        open(p1, "w", encoding="utf-8").write("def base_func():\n    return 'baseline_value_001'\n")
        git("add", "app.py", cwd=td, keep_index=False)
        hits1, *_ = inspect_stale(12, cwd=td, keep_index=False)
        ok1 = any(h[0] == "app.py" for h in hits1)
        failed += 0 if ok1 else 1
        print(f"  {'✓' if ok1 else '✗'} 阳性1：覆盖删掉同文件最近新增行 → {'拦下' if ok1 else '放行'}（应拦下）")

        # 阳性 2：整文件误删（+++ /dev/null）
        git("reset", "-q", "--hard", "HEAD", cwd=td, keep_index=False)
        git("rm", "-q", "helper.py", cwd=td, keep_index=False)
        hits2, *_ = inspect_stale(12, cwd=td, keep_index=False)
        ok2 = any(h[0] == "helper.py" for h in hits2)
        failed += 0 if ok2 else 1
        print(f"  {'✓' if ok2 else '✗'} 阳性2：整文件误删最近新增文件 → {'拦下' if ok2 else '放行'}（应拦下）")

        # 阴性：正常追加自己的代码，不删别人行
        git("reset", "-q", "--hard", "HEAD", cwd=td, keep_index=False)
        open(p1, "a", encoding="utf-8").write("def my_new_feature():\n    return 'fresh_feature_999'\n")
        git("add", "app.py", cwd=td, keep_index=False)
        hits3, *_ = inspect_stale(12, cwd=td, keep_index=False)
        ok3 = len(hits3) == 0
        failed += 0 if ok3 else 1
        print(f"  {'✓' if ok3 else '✗'} 阴性：正常追加新代码 → {'放行' if ok3 else '拦下'}（应放行）")

    if failed:
        print(f"🔴 check-stale-deletions 自检失败 {failed} 项")
        return 2
    print("✅ check-stale-deletions 自检通过（3 个样本）")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[1] == "--self-test":
        return self_test()
    if os.environ.get("ALLOW_STALE_DELETIONS") == "1":
        print("    ALLOW_STALE_DELETIONS=1：显式跳过陈旧删除检查")
        return 0
    window = int(os.environ.get("STALE_DEL_WINDOW", "12"))
    target = argv[1] if len(argv) > 1 else None
    try:
        hits, nrevs, nadded, ndel = inspect_stale(window, target=target)
    except RuntimeError as e:
        print(f"🔴 量具出错（Fail-Closed）：{e}", file=sys.stderr)
        return 2
    if nrevs == 0:
        print("    首个提交（无 HEAD 历史），跳过陈旧删除比对")
        return 0
    print(f"    比对范围：最近 {nrevs} 个提交新增的 {nadded} 条可辨认行；本次删除 {ndel} 条可辨认行")
    if not hits:
        print("    没有删到最近提交新增的行")
        return 0
    print(f"\n    🔴 有 {len(hits)} 条删除行是最近提交刚新增的（疑似基线过期覆盖）：\n")
    by_file: dict[str, dict[str, object]] = {}
    for path, line, srcs in hits:
        entry = by_file.setdefault(path, {"subjs": {}, "lines": []})
        entry["lines"].append(line)  # type: ignore[attr-defined]
        for subj, _p in srcs:
            entry["subjs"][subj] = None  # type: ignore[index]
    for path, info in sorted(by_file.items()):
        ls: list[str] = info["lines"]  # type: ignore[assignment]
        subjs: list[str] = list(info["subjs"])  # type: ignore[arg-type]
        origin = f"来自 {subjs[0]}" if len(subjs) == 1 else f"来自 {len(subjs)} 个提交：\n        " + "\n        ".join(subjs)
        print(f"      {path}  —— {len(ls)} 条，{origin}")
        for sample in ls[:3]:
            print(f"          - {sample[:90]}")
        if len(ls) > 3:
            print(f"          … 另有 {len(ls) - 3} 条")
    print(f"\n    共 {len(by_file)} 个文件受影响。若确为有意 revert：ALLOW_STALE_DELETIONS=1 再提交。")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
