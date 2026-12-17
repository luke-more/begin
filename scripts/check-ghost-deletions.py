#!/usr/bin/env python3
"""防幽灵删除守卫：拦截「索引标记为删除（D）、但磁盘上仍存在」的文件。

典型事故场景：
多会话异常中断或共享索引残留旧状态时，暂存区可能将大量实际仍在磁盘上的文件标为 D，
一次裸 `git commit` 就会酿成整批文件静默删除。

正当例外仅有一种：`git rm --cached`（停止跟踪但保留本地文件），需显式设置：
  ALLOW_UNTRACK=1 git commit ...

用法：
  check-ghost-deletions.py
  check-ghost-deletions.py --self-test
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile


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


def ghost_deletions(cwd: str | None = None, keep_index: bool = True) -> list[str]:
    root = git("rev-parse", "--show-toplevel", cwd=cwd, keep_index=keep_index).strip()
    head_ok = subprocess.run(
        ["git", "rev-parse", "--verify", "-q", "HEAD"],
        cwd=cwd,
        capture_output=True,
        env=_clean_git_env(keep_index=keep_index),
    ).returncode == 0
    if not head_ok:
        return []
    out = git("diff", "--cached", "--name-only", "--diff-filter=D", "-z", "HEAD", cwd=cwd, keep_index=keep_index)
    paths = [p for p in out.split("\0") if p]
    return [p for p in paths if os.path.lexists(os.path.join(root, p))]


def self_test() -> int:
    failed = 0
    with tempfile.TemporaryDirectory(prefix="ghost-del-selftest-") as td:
        git("init", "-q", cwd=td, keep_index=False)
        git("config", "user.email", "t@example.com", cwd=td, keep_index=False)
        git("config", "user.name", "Test", cwd=td, keep_index=False)
        keep_file = os.path.join(td, "keep.txt")
        real_del = os.path.join(td, "gone.txt")
        open(keep_file, "w", encoding="utf-8").write("hello\n")
        open(real_del, "w", encoding="utf-8").write("bye\n")
        git("add", "keep.txt", "gone.txt", cwd=td, keep_index=False)
        git("commit", "-q", "-m", "init", cwd=td, keep_index=False)

        # 阳性对照：索引删了，磁盘还在（git rm --cached）
        git("rm", "--cached", "-q", "keep.txt", cwd=td, keep_index=False)
        g1 = ghost_deletions(cwd=td, keep_index=False)
        ok1 = g1 == ["keep.txt"]
        failed += 0 if ok1 else 1
        print(f"  {'✓' if ok1 else '✗'} 阳性：索引删了磁盘还在 → {'拦下' if g1 else '放行'}（应拦下）")

        # 阴性对照：真删除（磁盘也没了）
        git("reset", "-q", "HEAD", cwd=td, keep_index=False)
        git("rm", "-q", "gone.txt", cwd=td, keep_index=False)
        g2 = ghost_deletions(cwd=td, keep_index=False)
        ok2 = g2 == []
        failed += 0 if ok2 else 1
        print(f"  {'✓' if ok2 else '✗'} 阴性：正常 git rm 删除 → {'拦下' if g2 else '放行'}（应放行）")

    if failed:
        print(f"🔴 check-ghost-deletions 自检失败 {failed} 项")
        return 2
    print("✅ check-ghost-deletions 自检通过（2 个样本）")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[1] == "--self-test":
        return self_test()
    try:
        ghosts = ghost_deletions()
    except RuntimeError as e:
        print(f"🔴 量具出错（Fail-Closed）：{e}", file=sys.stderr)
        return 2
    if not ghosts:
        print("    没有「索引删了、磁盘还在」的幽灵删除文件")
        return 0
    if os.environ.get("ALLOW_UNTRACK") == "1":
        print(f"    ALLOW_UNTRACK=1：显式放行 {len(ghosts)} 个不再跟踪但保留本地的文件")
        return 0
    print(f"    🔴 本次提交要删 {len(ghosts)} 个文件，但它们仍在磁盘上：")
    for p in ghosts[:20]:
        print(f"       {p}")
    if len(ghosts) > 20:
        print(f"       …… 另外 {len(ghosts) - 20} 个")
    print("    → 若是旧索引残留：先 `git reset -q` 对齐 HEAD，再只 add 自己的文件。")
    print("    → 若确实要取消跟踪并保留本地：ALLOW_UNTRACK=1 git commit ...")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
