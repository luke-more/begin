#!/usr/bin/env python3
"""运行期命令防爆护栏（可挂载为 Agent 的 PreToolUse Hook）。

拦截目标：
  1. 按进程名盲杀（pkill / killall / kill $(pgrep ...)）—— 极易误杀宿主机其他服务
  2. kill <PID> 命中环境变量 GUARD_PROTECTED_PORTS 指定的受保护端口
  3. 绕过门禁或破坏主干历史：git commit/push --no-verify、强制推送 main/master
  4. 破坏性递归删除：rm -rf /、rm -rf ~、rm -rf .git

设计原则：
  - 只在命令位置匹配，不拦截 commit message 或文档中“提到”的词，避免误报逼人绕过。
  - 退出码 2 表示硬拦截（stderr 会回显给 Agent）；退出码 0 表示放行。

用法：
  从 stdin 读取 JSON（PreToolUse Hook 协议），或运行：
  python3 scripts/guard-bash.py --self-test
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys

CMD_POS = r"(?:^|[;&|(`\n]|\$\()\s*(?:sudo\s+|env\s+\S+=\S+\s+)*"


def protected_ports() -> set[str]:
    raw = os.environ.get("GUARD_PROTECTED_PORTS", "")
    return {p.strip() for p in raw.split(",") if p.strip().isdigit()}


def ports_of_pid(pid: str) -> set[str]:
    if not shutil.which("lsof"):
        return set()
    try:
        out = subprocess.run(
            ["lsof", "-nP", "-a", "-p", pid, "-iTCP", "-sTCP:LISTEN"],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout
    except Exception:
        return set()
    return set(re.findall(r":(\d+)\s+\(LISTEN\)", out))


def inspect_command(cmd: str, *, ports_override: set[str] | None = None, pid_ports_fn=ports_of_pid) -> str | None:
    """返回拦截原因字符串；放行则返回 None。"""
    stripped = re.sub(r"#.*$", "", cmd, flags=re.MULTILINE)

    # 1. 按进程名盲杀
    if re.search(CMD_POS + r"(pkill|killall)\b", stripped):
        return (
            "🔴 拦下了：禁止使用 pkill / killall 按进程名盲杀。\n"
            "请先用 `lsof -nP -iTCP:<端口> -sTCP:LISTEN` 确认唯一 PID，再精准 `kill <PID>`。"
        )
    if re.search(r"\bkill\b[^|;&]*\$\(\s*pgrep", stripped) or re.search(
        r"\bpgrep\b[^|]*\|[^|]*\bxargs\b[^|]*\bkill\b", stripped
    ):
        return "🔴 拦下了：pgrep 管道给 kill 等价于按进程名盲杀，请先按端口核对唯一 PID。"

    # 2. kill <PID> 命中受保护端口
    p_ports = protected_ports() if ports_override is None else ports_override
    if p_ports:
        for pid in re.findall(r"\bkill\s+(?:-\w+\s+)*(\d{2,7})\b", stripped):
            hit = pid_ports_fn(pid) & p_ports
            if hit:
                return f"🔴 拦下了：PID {pid} 正在监听受保护端口 {', '.join(sorted(hit))}，禁止终止。"

    # 3. 绕过门禁或强推主干
    if re.search(CMD_POS + r"git\s+(?:commit|push)\b[^\n;&|]*--no-verify\b", stripped):
        return "🔴 拦下了：禁止使用 --no-verify 绕过仓库质量门禁。"
    if re.search(CMD_POS + r"git\s+push\b[^\n;&|]*(?:-f|--force|--force-with-lease)\b[^\n;&|]*\b(?:main|master)\b", stripped):
        return "🔴 拦下了：禁止向 main/master 分支执行 force push。"

    # 4. 危险删除
    if re.search(CMD_POS + r"rm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+(?:/(?:\s|$)|~(?:\s|$)|\.git(?:\s|/|$))", stripped):
        return "🔴 拦下了：命中高危递归删除目标（/、~ 或 .git），已阻止执行。"

    return None


def self_test() -> int:
    cases = [
        ("阳性：pkill 盲杀", "pkill -f node", True),
        ("阳性：pgrep xargs kill", "pgrep -f server | xargs kill -9", True),
        ("阳性：kill 命中受保护端口", "kill 12345", True),
        ("阳性：git commit --no-verify", "git commit -m 'skip' --no-verify", True),
        ("阳性：强推 main", "git push --force origin main", True),
        ("阳性：rm -rf .git", "rm -rf .git", True),
        ("阴性：commit 信息提及 pkill", "git commit -m 'docs: explain why not to use pkill'", False),
        ("阴性：只读查询端口", "lsof -nP -iTCP:3000 -sTCP:LISTEN", False),
        ("阴性：普通功能分支推送", "git push -u origin feat/demo", False),
    ]
    failed = 0
    for label, cmd, expect_block in cases:
        reason = inspect_command(
            cmd,
            ports_override={"7089"},
            pid_ports_fn=lambda pid: {"7089"} if pid == "12345" else set(),
        )
        got = reason is not None
        ok = got == expect_block
        failed += 0 if ok else 1
        print(f"  {'✓' if ok else '✗'} {label}：{'拦下' if got else '放行'}（应{'拦下' if expect_block else '放行'}）")
    if failed:
        print(f"🔴 guard-bash 自检失败 {failed} 项")
        return 2
    print(f"✅ guard-bash 自检通过（{len(cases)} 个样本）")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[1] == "--self-test":
        return self_test()
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    if payload.get("tool_name") != "Bash":
        return 0
    cmd = (payload.get("tool_input") or {}).get("command") or ""
    reason = inspect_command(cmd)
    if reason:
        print(reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
