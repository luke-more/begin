# Project 001 — 多 Agent 协同工程基线

本仓库在项目启动阶段即内置完整的 **6 层防覆盖与上线质量门禁体系**，并与 **Paseo 多 Agent 编排与 Worktree 隔离机制** 深度集成。

## 快速开始

### 1. 挂载 Git Hooks 并运行全量门禁与自检

```bash
bash scripts/setup-hooks.sh
bash scripts/check.sh self-test
bash scripts/check.sh full
```

### 2. 关联 GitHub 远程仓库

```bash
bash scripts/connect-github.sh https://github.com/<owner>/<repo>.git
```

### 3. 在 Paseo 中开启并行开发 Worktree

`paseo.json` 已预置 `worktree.setup`（自动挂载 `.githooks`）与常用验收脚本：

```bash
paseo workspace create \
  --isolation worktree \
  --mode branch-off \
  --new-branch feat/example \
  --worktree-slug feat-example \
  --base origin/main
```

## 目录说明

| 路径 | 用途 |
| :--- | :--- |
| `AGENTS.md` | AI Agent 强制协作红线与工程契约 |
| `paseo.json` | Paseo Worktree 初始化钩子、清理钩子与托管脚本 |
| `.worktreeinclude` | Paseo 自动复制本地 gitignored 配置的白名单规则 |
| `.githooks/` | 统一 Git Hooks（`pre-commit` → `fast`，`pre-push` → `full`） |
| `scripts/check.sh` | 单一真相门禁总控（本地、Hooks、CI 共用） |
| `scripts/gates/` | 可插拔技术栈门禁目录（后续接入 TS/Python/Go 等自动发现） |
| `scripts/safe-commit.sh` | 共享 checkout 场景 CAS 防覆盖原子提交工具 |
| `scripts/guard-bash.py` | Agent 运行期危险命令防爆守卫（PreToolUse Hook） |
| `docs/RELEASE_STANDARDS.md` | 上线标准与 6 层质量门禁规范 |
| `docs/PASEO_COLLABORATION.md` | Paseo 多 Agent 协同与 Worktree 编排手册 |
| `.github/workflows/ci.yml` | GitHub Actions 统一 CI 流水线 |
