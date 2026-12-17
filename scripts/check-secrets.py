#!/usr/bin/env python3
"""防泄密 4 重门禁：禁止密钥、私钥、生产/商用配置文件进入 Git。

规则：
  R1 文件名  .env、.env.local、.env.production*、.env.commercial*、commercial*.env、
             *.commercial.env、deploy/secrets/**、*.pem、*.key。
             白名单示例文件（如 .env.example、deploy/*.env.example）必须仅含
             FAKE- 或 REPLACE_ME 占位符且不含哨兵行。
  R2 哨兵行  任何文件只要包含哨兵标记即拦截（无论文件名如何重命名）。
  R3 真实值  若本机配置了私有密钥文件（PROJECT_SECRETS_FILE 或 ~/.config/project-001/secrets.env），
             扫描其中所有 >=16 字符的 SECRET/TOKEN/KEY/PASS 值；命中仅报键名，绝不打印值。
  R4 密钥形  拦截常见云厂商 AK、GitHub Token、AI API Key、私钥头（仅扫新增行或全树）。

用法：
  check-secrets.py --staged          检查暂存区（遵守 GIT_INDEX_FILE）
  check-secrets.py --range A..B      检查指定提交范围
  check-secrets.py --tree            检查 HEAD 整棵树
  check-secrets.py --self-test       隔离临时仓库阳性/阴性对照自检

退出码：0 = 干净；1 = 发现泄密风险；2 = 量具异常（Fail-Closed，绝不折叠为 0）。
"""
from __future__ import annotations

import fnmatch
import os
import re
import subprocess
import sys
import tempfile

# 拼接定义哨兵，防止本脚本自身命中 R2。
SENTINEL = "# PROJECT-SECRETS" + " do-not-commit"

BLOCK_NAMES = [
    ".env",
    ".env.local",
    ".env.*.local",
    ".env.production*",
    ".env.commercial*",
    "commercial*.env",
    "*.commercial.env",
    "*.pem",
    "*.key",
]
BLOCK_DIRS = [
    "deploy/secrets/",
    ".secrets/",
]
ALLOWLIST_PATTERNS = [
    ".env.example",
    "*.env.example",
    "deploy/*.env.example",
]

# 拼接特征前缀，避免本脚本自身被 R4 误扫。
SHAPES = [
    ("AWS Access Key", re.compile(r"\b" + "AKIA" + r"[0-9A-Z]{16}\b")),
    ("阿里云 AccessKey", re.compile(r"\b" + "LTAI" + r"[0-9A-Za-z]{12,30}\b")),
    ("腾讯云 SecretId", re.compile(r"\b" + "AKID" + r"[0-9A-Za-z]{13,40}\b")),
    ("GitHub Classic Token", re.compile(r"\b" + "ghp_" + r"[0-9A-Za-z]{30,}\b")),
    ("GitHub Fine-Grained Token", re.compile(r"\b" + "github_pat_" + r"[0-9A-Za-z_]{30,}\b")),
    ("OpenAI / Anthropic API Key", re.compile(r"\b" + "sk-" + r"(?:ant-|proj-)?[0-9A-Za-z_-]{20,}\b")),
    ("Google API Key", re.compile(r"\b" + "AIza" + r"[0-9A-Za-z_-]{35}\b")),
    ("私钥块头", re.compile(r"-----BEGIN " + r"[A-Z ]*PRIVATE KEY-----")),
]

MIN_VALUE_LEN = 16
SECRET_KEY_RE = re.compile(r"(SECRET|TOKEN|KEY|PASS|CREDENTIAL)")
BINARY_EXT = (
    ".db", ".sqlite", ".wav", ".m4a", ".mp3", ".ogg", ".npy", ".ckpt", ".pt",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf", ".zip", ".gz", ".tar",
    ".woff", ".woff2", ".ttf", ".ico", ".mp4", ".mov",
)


def git(args: list[str], *, cwd: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)


def is_allowlisted(path: str) -> bool:
    base = os.path.basename(path)
    return any(fnmatch.fnmatch(path, pat) or fnmatch.fnmatch(base, pat) for pat in ALLOWLIST_PATTERNS)


def name_blocked(path: str) -> bool:
    if is_allowlisted(path):
        return False
    base = os.path.basename(path)
    if any(fnmatch.fnmatch(base, pat) for pat in BLOCK_NAMES):
        return True
    if any(path.startswith(d) or f"/{d}" in f"/{path}" for d in BLOCK_DIRS):
        return True
    return False


def local_secret_values() -> dict[str, str]:
    candidates = [
        os.environ.get("PROJECT_SECRETS_FILE", ""),
        os.path.expanduser("~/.config/project-001/secrets.env"),
    ]
    out: dict[str, str] = {}
    for p in candidates:
        if not p or not os.path.isfile(p):
            continue
        try:
            text = open(p, encoding="utf-8").read()
        except OSError:
            continue
        for line in text.splitlines():
            m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$", line)
            if not m:
                continue
            key, val = m.group(1), m.group(2).strip().strip('"').strip("'")
            if len(val) >= MIN_VALUE_LEN and SECRET_KEY_RE.search(key):
                out[key] = val
    return out


def check_file(path: str, content: str | None, added: str | None, values: dict[str, str]) -> list[str]:
    hits: list[str] = []
    if name_blocked(path):
        hits.append(f"R1 敏感文件名禁止入库：{path}")
    if is_allowlisted(path) and content is not None:
        if "FAKE-" not in content and "REPLACE_ME" not in content:
            hits.append(f"R1 示例白名单文件必须使用 FAKE- 或 REPLACE_ME 占位：{path}")
    if content is not None:
        if SENTINEL in content:
            hits.append(f"R2 包含受保护哨兵行：{path}")
        for k, v in values.items():
            if v in content:
                hits.append(f"R3 包含本机私有密钥 {k} 的值：{path}")
        scan = added if added is not None else content
        for label, rx in SHAPES:
            if rx.search(scan):
                hits.append(f"R4 疑似{label}：{path}")
    return hits


def read_blob(spec: str, *, cwd: str | None = None) -> str | None:
    r = subprocess.run(["git", "cat-file", "-p", spec], cwd=cwd, capture_output=True)
    if r.returncode != 0:
        return None
    try:
        return r.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return None


def scan_staged(values: dict[str, str], *, cwd: str | None = None) -> list[str]:
    head = git(["rev-parse", "--verify", "-q", "HEAD"], cwd=cwd).stdout.strip()
    base = head or "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
    r = git(["diff", "--cached", "--name-only", "--diff-filter=ACMR", base], cwd=cwd)
    if r.returncode != 0:
        raise RuntimeError(f"git diff --cached 失败：{r.stderr.strip()}")
    hits: list[str] = []
    for p in [x for x in r.stdout.splitlines() if x]:
        content = read_blob(f":{p}", cwd=cwd)
        d = git(["diff", "--cached", "-U0", base, "--", p], cwd=cwd).stdout
        added = "\n".join(l[1:] for l in d.splitlines() if l.startswith("+") and not l.startswith("+++"))
        hits += check_file(p, content, added, values)
    return hits


def scan_range(rng: str, values: dict[str, str], *, cwd: str | None = None) -> list[str]:
    r = git(["log", "--format=%H", rng], cwd=cwd)
    if r.returncode != 0:
        raise RuntimeError(f"git log {rng} 失败：{r.stderr.strip()}")
    hits: list[str] = []
    for sha in [x for x in r.stdout.splitlines() if x]:
        names = git(["diff-tree", "--no-commit-id", "--name-only", "-r", "--diff-filter=ACMR", "--root", sha], cwd=cwd).stdout
        for p in [x for x in names.splitlines() if x]:
            content = read_blob(f"{sha}:{p}", cwd=cwd)
            d = git(["show", "-U0", "--format=", sha, "--", p], cwd=cwd).stdout
            added = "\n".join(l[1:] for l in d.splitlines() if l.startswith("+") and not l.startswith("+++"))
            hits += [f"{h}（提交 {sha[:8]}）" for h in check_file(p, content, added, values)]
    return hits


def scan_tree(values: dict[str, str], *, cwd: str | None = None) -> list[str]:
    head_ok = git(["rev-parse", "--verify", "-q", "HEAD"], cwd=cwd).returncode == 0
    if not head_ok:
        # 尚未有首个提交时，回退扫描暂存区，防止空仓库误报错
        return scan_staged(values, cwd=cwd)
    r = git(["ls-tree", "-r", "HEAD"], cwd=cwd)
    if r.returncode != 0:
        raise RuntimeError(f"git ls-tree 失败：{r.stderr.strip()}")
    entries: list[tuple[str, str]] = []
    for line in r.stdout.splitlines():
        meta, p = line.split("\t", 1)
        _mode, kind, sha = meta.split()
        if kind == "blob":
            entries.append((p, sha))
    if not entries:
        raise RuntimeError("HEAD 未列出任何文件，量具不可信（Fail-Closed）")
    hits: list[str] = []
    for p, _ in entries:
        if name_blocked(p):
            hits.append(f"R1 敏感文件名禁止入库：{p}")
    want = [(p, sha) for p, sha in entries if not p.lower().endswith(BINARY_EXT)]
    proc = subprocess.Popen(["git", "cat-file", "--batch"], cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    out, _ = proc.communicate("".join(f"{sha}\n" for _, sha in want).encode("utf-8"))
    if proc.returncode != 0:
        raise RuntimeError("git cat-file --batch 失败")
    pos = 0
    read_count = 0
    for p, sha in want:
        nl = out.index(b"\n", pos)
        header = out[pos:nl].decode("utf-8", "replace")
        parts = header.split()
        if len(parts) != 3 or parts[0] != sha:
            raise RuntimeError(f"批量读取对象不匹配：期望 {sha[:8]}，实际 {header[:40]}")
        size = int(parts[2])
        data = out[nl + 1 : nl + 1 + size]
        pos = nl + 1 + size + 1
        read_count += 1
        if size > 2_000_000:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        hits += [h for h in check_file(p, text, None, values) if not h.startswith("R1 敏感文件名")]
    if read_count != len(want):
        raise RuntimeError(f"应读 {len(want)} 个对象，实际读取 {read_count} 个")
    return hits


def self_test() -> int:
    fake_secret = "SECRETVAL-" + "z" * 20
    cases = [
        ("阳性 R1：.env", ".env", "A=1\n", True),
        ("阳性 R1：.env.production", "app/.env.production", "A=1\n", True),
        ("阳性 R1：deploy/secrets", "deploy/secrets/prod.txt", "A=1\n", True),
        ("阳性 R1：私钥扩展名 .pem", "certs/server.pem", "dummy\n", True),
        ("阳性 R2：改名文件含哨兵行", "notes.txt", SENTINEL + "\nFOO=bar\n", True),
        ("阳性 R3：命中本地私有密钥值", "src/cfg.txt", f"token={fake_secret}\n", True),
        ("阳性 R4：阿里云 AK", "src/ak.ts", "const ak = '" + "LTAI" + "5tAbCdEfGhIjKlMn';\n", True),
        ("阳性 R4：GitHub Token", "src/gh.ts", "const t = '" + "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6';\n", True),
        ("阳性 R4：私钥块头", "src/pk.txt", "-----BEGIN " + "RSA PRIVATE KEY-----\nabc\n", True),
        ("阳性 R1：白名单示例缺占位符", ".env.example", "API_TOKEN=real_looking_val\n", True),
        ("阴性：白名单示例含 FAKE- 占位", ".env.example", "API_TOKEN=FAKE-local-dev\n", False),
        ("阴性：普通业务源码", "src/index.ts", "export const ok = true;\n", False),
    ]
    saved = {k: os.environ.pop(k, None) for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    failed = 0
    try:
        with tempfile.TemporaryDirectory(prefix="secrets-selftest-") as td:
            subprocess.run(["git", "init", "-q"], cwd=td, check=True)
            subprocess.run(
                ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "init"],
                cwd=td,
                check=True,
            )
            for label, rel, body, expect_hit in cases:
                subprocess.run(["git", "rm", "-rq", "--cached", "--ignore-unmatch", "."], cwd=td, check=True, capture_output=True)
                full = os.path.join(td, rel)
                os.makedirs(os.path.dirname(full) or td, exist_ok=True)
                open(full, "w", encoding="utf-8").write(body)
                subprocess.run(["git", "add", "-f", rel], cwd=td, check=True)
                got = bool(scan_staged({"DEMO_API_TOKEN": fake_secret}, cwd=td))
                ok = got == expect_hit
                failed += 0 if ok else 1
                print(f"  {'✓' if ok else '✗'} {label}：{'拦下' if got else '放行'}（应{'拦下' if expect_hit else '放行'}）")
                os.remove(full)
    finally:
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v
    if failed:
        print(f"🔴 check-secrets 自检失败 {failed} 项")
        return 2
    print(f"✅ check-secrets 自检通过（{len(cases)} 个样本）")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    mode = argv[1]
    if mode == "--self-test":
        return self_test()
    values = local_secret_values()
    try:
        if mode == "--staged":
            hits = scan_staged(values)
        elif mode == "--range" and len(argv) > 2:
            hits = scan_range(argv[2], values)
        elif mode == "--tree":
            hits = scan_tree(values)
        else:
            print(__doc__)
            return 2
    except RuntimeError as e:
        print(f"🔴 量具出错（Fail-Closed）：{e}", file=sys.stderr)
        return 2
    if hits:
        print("🔴 发现敏感配置或密钥试图进入 Git：")
        for h in hits:
            print(f"    {h}")
        return 1
    print("    防泄密 4 重检查通过（无敏感文件/哨兵/私钥/密钥命中）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
