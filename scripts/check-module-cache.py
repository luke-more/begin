#!/usr/bin/env python3
"""Fail-Closed 按模块子树哈希缓存器（服务于 scripts/check.sh）。

只有同时满足以下所有条件时才复用通过记录（任一不满足即回退重跑）：
  1. 未设置 CI 且未设置 CHECK_NO_CACHE
  2. 评估的代码树精确可验证（pre-commit 时工作区与暂存区逐字节一致并取 git write-tree；
     非 pre-commit 时工作区完全干净并取 HEAD^{tree}）
  3. 该模块登记的全部依赖路径（含 scripts/check.sh 与本脚本自身）树哈希 100% 一致
  4. 缓存未过期（默认 TTL 24 小时）

用法：
  check-module-cache.py check  <repo_root> <module> [tree]
  check-module-cache.py record <repo_root> <module> [tree]
  check-module-cache.py --self-test
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DEFAULT_TTL_S = 24 * 3600

COMMON_DEPS: tuple[str, ...] = (
    "scripts/check.sh",
    "scripts/check-module-cache.py",
)

# 随着项目引入具体技术栈门禁（scripts/gates/*.sh），在此登记对应模块与全部跨模块依赖路径。
MODULE_DEPS: dict[str, tuple[str, ...]] = {
    "core_shell": (
        "scripts",
        ".githooks",
    ),
    "core_selftest": (
        "scripts",
        ".githooks",
    ),
}


def _clean_git_env(env: dict[str, str] | None = None, *, keep_index: bool = False) -> dict[str, str]:
    src = os.environ if env is None else env
    base = {k: v for k, v in src.items() if not k.startswith("GIT_")}
    if keep_index and src.get("GIT_INDEX_FILE"):
        base["GIT_INDEX_FILE"] = src["GIT_INDEX_FILE"]
    return base


def _git(repo: Path, *args: str, keep_index: bool = False, env: dict[str, str] | None = None) -> str | None:
    try:
        return subprocess.check_output(
            ["git", "-C", str(repo), *args],
            stderr=subprocess.DEVNULL,
            text=True,
            env=_clean_git_env(env, keep_index=keep_index),
        )
    except Exception:
        return None


def resolve_tree(repo: Path, env: dict[str, str] | None = None) -> str | None:
    e = os.environ if env is None else env
    if e.get("GIT_INDEX_FILE"):
        unstaged = _git(repo, "diff", "--name-only", keep_index=True, env=e)
        if unstaged is None or unstaged.strip():
            return None
        untracked = _git(repo, "ls-files", "--others", "--exclude-standard", keep_index=True, env=e)
        if untracked is None or untracked.strip():
            return None
        t = _git(repo, "write-tree", keep_index=True, env=e)
        return t.strip() if t and t.strip() else None
    status = _git(repo, "status", "--porcelain", env=e)
    if status is None or status.strip():
        return None
    t = _git(repo, "rev-parse", "HEAD^{tree}", env=e)
    return t.strip() if t and t.strip() else None


def fingerprint(repo: Path, tree: str, module: str) -> str | None:
    deps = MODULE_DEPS.get(module)
    if not deps:
        return None
    paths = sorted(set(COMMON_DEPS) | set(deps))
    listing = _git(repo, "ls-tree", tree, "--", *paths)
    if listing is None:
        return None
    h = hashlib.sha256()
    h.update(f"v1|{module}\n".encode("utf-8"))
    for line in sorted(listing.splitlines()):
        h.update((line + "\n").encode("utf-8"))
    return h.hexdigest()


def cache_file(repo: Path) -> Path | None:
    gd = _git(repo, "rev-parse", "--git-dir")
    if not gd or not gd.strip():
        return None
    p = Path(gd.strip())
    if not p.is_absolute():
        p = repo / p
    return p / "project-module-cache.json"


def _load(path: Path) -> dict[str, dict[str, object]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def _save(path: Path, data: dict[str, dict[str, object]]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".modcache.", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2, sort_keys=True)
                fh.write("\n")
            os.replace(tmp, path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    except Exception:
        pass


def check_hit(
    repo: Path,
    module: str,
    *,
    tree: str | None = None,
    ttl_s: int = DEFAULT_TTL_S,
    now: float | None = None,
    env: dict[str, str] | None = None,
) -> tuple[bool, str | None, int | None]:
    e = os.environ if env is None else env
    if e.get("CI") or e.get("CHECK_NO_CACHE"):
        return (False, None, None)
    t = tree if tree is not None else resolve_tree(repo, e)
    if not t:
        return (False, None, None)
    fp = fingerprint(repo, t, module)
    if not fp:
        return (False, None, None)
    cf = cache_file(repo)
    if not cf or not cf.exists():
        return (False, fp, None)
    entry = _load(cf).get(module)
    if not isinstance(entry, dict) or entry.get("fp") != fp:
        return (False, fp, None)
    at = entry.get("at")
    if not isinstance(at, (int, float)):
        return (False, fp, None)
    ts = time.time() if now is None else now
    age = int(ts - at)
    if age < 0 or age > ttl_s:
        return (False, fp, None)
    return (True, fp, age)


def record_pass(
    repo: Path,
    module: str,
    *,
    tree: str | None = None,
    now: float | None = None,
    env: dict[str, str] | None = None,
) -> bool:
    e = os.environ if env is None else env
    if e.get("CI"):
        return False
    t = tree if tree is not None else resolve_tree(repo, e)
    if not t:
        return False
    fp = fingerprint(repo, t, module)
    cf = cache_file(repo)
    if not fp or not cf:
        return False
    try:
        cf.parent.mkdir(parents=True, exist_ok=True)
        with open(cf.with_suffix(".lock"), "a+", encoding="utf-8") as lock_fh:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
            try:
                data = _load(cf)
                data[module] = {"fp": fp, "at": int(time.time() if now is None else now)}
                _save(cf, data)
            finally:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
    except Exception:
        return False
    return True


def self_test() -> int:
    git_env = _clean_git_env()
    with tempfile.TemporaryDirectory(prefix="modcache-selftest-") as td:
        repo = Path(td)
        subprocess.check_call(["git", "-C", str(repo), "init", "-q"], env=git_env)
        subprocess.check_call(["git", "-C", str(repo), "config", "user.email", "t@example.com"], env=git_env)
        subprocess.check_call(["git", "-C", str(repo), "config", "user.name", "T"], env=git_env)

        def write(rel: str, text: str) -> None:
            p = repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")

        def commit(msg: str) -> None:
            subprocess.check_call(["git", "-C", str(repo), "add", "-A"], env=git_env)
            subprocess.check_call(["git", "-C", str(repo), "commit", "-q", "-m", msg], env=git_env)

        write("scripts/check.sh", "echo v1\n")
        write("scripts/check-module-cache.py", "# v1\n")
        write(".githooks/pre-commit", "#!/usr/bin/env bash\n")
        write("docs/note.md", "hello\n")
        commit("init")

        clean_env: dict[str, str] = {}
        t0 = 1_700_000_000

        # 1. 冷启动未命中 -> 写入 -> 命中
        assert not check_hit(repo, "core_shell", now=t0, env=clean_env)[0]
        assert record_pass(repo, "core_shell", now=t0, env=clean_env)
        assert check_hit(repo, "core_shell", now=t0 + 10, env=clean_env)[0]

        # 2. 无关目录 docs/ 改动，core_shell 仍应命中
        write("docs/note.md", "hello v2\n")
        commit("touch docs")
        assert check_hit(repo, "core_shell", now=t0 + 20, env=clean_env)[0]

        # 3. 依赖脚本改动 1 字节必须失效
        write("scripts/check.sh", "echo v2\n")
        commit("touch check.sh")
        assert not check_hit(repo, "core_shell", now=t0 + 30, env=clean_env)[0]

        # 4. CI / CHECK_NO_CACHE / TTL 超时 / 脏工作区 / 未知模块必须失效（Fail-Closed）
        assert record_pass(repo, "core_shell", now=t0 + 30, env=clean_env)
        assert not check_hit(repo, "core_shell", now=t0 + 35, env={"CI": "1"})[0]
        assert not check_hit(repo, "core_shell", now=t0 + 35, env={"CHECK_NO_CACHE": "1"})[0]
        assert not check_hit(repo, "core_shell", now=t0 + 30 + DEFAULT_TTL_S + 1, env=clean_env)[0]
        assert not check_hit(repo, "unknown_mod", now=t0 + 35, env=clean_env)[0]
        write("scripts/check.sh", "echo dirty\n")
        assert not check_hit(repo, "core_shell", now=t0 + 35, env=clean_env)[0]

        # 5. pre-commit GIT_INDEX_FILE 模式：暂存一致命中，半暂存立即失效
        idx_env = {"GIT_INDEX_FILE": str(repo / ".git" / "index")}
        assert resolve_tree(repo, env=idx_env) is None
        subprocess.check_call(["git", "-C", str(repo), "add", "scripts/check.sh"], env=git_env)
        assert resolve_tree(repo, env=idx_env) is not None
        assert record_pass(repo, "core_shell", now=t0 + 40, env=idx_env)
        assert check_hit(repo, "core_shell", now=t0 + 45, env=idx_env)[0]
        write("scripts/check.sh", "echo half-staged\n")
        assert not check_hit(repo, "core_shell", now=t0 + 46, env=idx_env)[0]

    print("✅ check-module-cache 自检通过（5 组 Fail-Closed 场景）")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[1] == "--self-test":
        return self_test()
    if len(argv) < 4:
        print("usage: check-module-cache.py <check|record> <repo_root> <module> [tree]", file=sys.stderr)
        return 2
    cmd, repo, module = argv[1], Path(argv[2]), argv[3]
    tree = argv[4] if len(argv) >= 5 and argv[4] else None
    if cmd == "check":
        hit, fp, age = check_hit(repo, module, tree=tree)
        if hit and fp is not None and age is not None:
            print(f"{fp[:8]} {age}")
            return 0
        return 1
    if cmd == "record":
        return 0 if record_pass(repo, module, tree=tree) else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
