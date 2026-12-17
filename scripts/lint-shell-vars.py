#!/usr/bin/env python3
"""Shell 变量名吞噬守卫：拦截 `$VAR中文` 写法。

在 bash 中写 `echo "模式：$MODE（fast）"` 时，非 ASCII 中文字符会被拼进变量名，
导致查找名为 `MODE（` 的变量，在 `set -u` 下运行时直接崩溃。
正确写法永远是花括号：`${MODE}（fast）`。

用法：
  lint-shell-vars.py [目录或文件...]   默认扫描 scripts 与 .githooks
  lint-shell-vars.py --self-test       阳性/阴性对照自检
"""
from __future__ import annotations

import pathlib
import re
import sys
import tempfile

# 匹配 $NAME 后紧跟非 ASCII 字符（${NAME} 与 $1/$? 等特殊变量安全，不命中）。
PATTERN = re.compile(r"\$[A-Za-z_][A-Za-z0-9_]*[^\x00-\x7F]")


def scan_files(paths: list[pathlib.Path]) -> list[tuple[pathlib.Path, int, str, str]]:
    hits: list[tuple[pathlib.Path, int, str, str]] = []
    for f in paths:
        try:
            lines = f.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError) as e:
            raise RuntimeError(f"无法读取脚本 {f}：{e}") from e
        for lineno, line in enumerate(lines, 1):
            if line.lstrip().startswith("#"):
                continue
            m = PATTERN.search(line)
            if m:
                hits.append((f, lineno, line.strip(), m.group(0)))
    return hits


def collect_targets(roots: list[str]) -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for raw in roots:
        p = pathlib.Path(raw)
        if not p.exists():
            continue
        if p.is_file():
            files.append(p)
        else:
            for item in sorted(p.rglob("*")):
                if not item.is_file():
                    continue
                if item.suffix == ".sh" or ".githooks" in item.parts:
                    files.append(item)
    return sorted(set(files))


def self_test() -> int:
    cases = [
        ("阳性：裸变量紧跟中文括号", 'echo "模式：$MODE（fast）"\n', True),
        ("阳性：裸变量紧跟中文文字", 'echo "已写入$OUT完成"\n', True),
        ("阴性：花括号安全写法", 'echo "模式：${MODE}（fast）"\n', False),
        ("阴性：注释中的反例说明", '# 错误写法：$MODE（fast）\n', False),
        ("阴性：纯 ASCII 写法", 'echo "mode=$MODE ok"\n', False),
    ]
    failed = 0
    with tempfile.TemporaryDirectory(prefix="lint-shell-selftest-") as td:
        for label, body, expect_hit in cases:
            f = pathlib.Path(td) / "sample.sh"
            f.write_text(body, encoding="utf-8")
            got = bool(scan_files([f]))
            ok = got == expect_hit
            failed += 0 if ok else 1
            print(f"  {'✓' if ok else '✗'} {label}：{'拦下' if got else '放行'}（应{'拦下' if expect_hit else '放行'}）")
    if failed:
        print(f"🔴 lint-shell-vars 自检失败 {failed} 项")
        return 2
    print(f"✅ lint-shell-vars 自检通过（{len(cases)} 个样本）")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[1] == "--self-test":
        return self_test()
    roots = argv[1:] or ["scripts", ".githooks"]
    targets = collect_targets(roots)
    if not targets:
        print(f"🔴 未找到任何可扫描的 shell 脚本（目标：{roots}）—— Fail-Closed", file=sys.stderr)
        return 2
    try:
        hits = scan_files(targets)
    except RuntimeError as e:
        print(f"🔴 量具异常：{e}", file=sys.stderr)
        return 2
    if not hits:
        print(f"    已扫描 {len(targets)} 个 shell 脚本，无裸变量吞噬风险")
        return 0
    print("    🔴 变量后紧跟非 ASCII 字符会被 bash 吞进变量名，必须改为 ${VAR}：")
    for f, lineno, line, frag in hits:
        print(f"      {f}:{lineno}  {frag!r}")
        print(f"        {line}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
