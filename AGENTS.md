# AI Agent 协作契约（AGENTS.md）

所有接入本仓库的 AI Coding Agent（无论运行在 Paseo、Antigravity CLI、Claude Code、Codex 还是其他工具）必须严格遵守以下不可妥协的工程红线。

## 1. 工作区物理隔离（L1）

- **禁止在 `main` 分支直接开发或直推 `main`**。所有功能开发、缺陷修复与重构必须在独立的 Git Worktree 与功能分支（如 `feat/<topic>`、`fix/<topic>`）中进行。
- 在 Paseo 环境下，使用 `create_workspace(isolation: "worktree", mode: "branch-off", baseBranch: "origin/main")`（或尚无远端时使用 `refs/heads/main`）创建独立工作区。
- 合并到 `main` 必须由**唯一集成官（Integrator）**或经过 PR + CI 门禁串行合入，严禁多个 Agent 并发向同一分支直接写入。

## 2. 防覆盖与防回滚（L2）

- 如必须在共享 checkout 提交，禁止使用裸 `git commit`，必须使用 `zsh scripts/safe-commit.sh` 执行基线核验 + 文件名双向差集 + 删除行审计 + CAS 原子更新。
- 严禁使用 `git commit --no-verify` 或 `git push --no-verify` 绕过门禁。
- 若遇到 `check-ghost-deletions.py` 或 `check-stale-deletions.py` 拦截，必须先核查索引状态与他人最近提交，确认无误后再处理；只有明确有意 revert 或 untrack 时才允许在说明原因后使用显式环境变量放行。

## 3. 单一真相门禁与 Fail-Closed 原则（L3 / L4 / L5）

- 本仓库所有本地 Git Hooks 与 GitHub Actions CI 共享唯一入口：`bash scripts/check.sh`（`fast` / `full` / `self-test`）。
- **Fail-Closed 哲学**：任何门禁、测试收集器、扫描脚本遇到「读不到结果 / 0 条测试 / 命令异常」时，一律判红退出，绝不允许静默折叠成通过（绿灯）。
- 新增门禁或技术栈检查脚本时：
  1. 放入 `scripts/gates/`（按 `fast-*.sh` / `full-*.sh` 命名自动被 `scripts/check.sh` 发现执行）；
  2. 必须实现 `--self-test` 阳性/阴性对照自检；
  3. 同步在 `scripts/check-module-cache.py` 中登记显式依赖路径。

## 4. 严禁密钥入库与运行期防爆（L5）

- 禁止将 `.env`、`.env.production*`、`commercial*.env`、API Key、云厂商 AK/SK、私钥文件提交到 Git。
- 严禁盲目执行 `pkill` / `killall` 误杀宿主机其他服务进程；停进程必须先用 `lsof -nP -iTCP:<port> -sTCP:LISTEN` 精准定位 PID。
- Shell 脚本输出中文时，变量与中文标点相邻必须使用 `${VAR}` 花括号写法（例如 `${MODE}（fast）`），严禁裸写 `$VAR中文`。

## 5. 上线与交付实证（L6）

- 任何合并或发布声明必须附带真实命令输出（commit hash、通过的门禁列表、自检结果），不得凭记忆声称“已通过”。
- 完整规范见：[docs/RELEASE_STANDARDS.md](docs/RELEASE_STANDARDS.md) 与 [docs/PASEO_COLLABORATION.md](docs/PASEO_COLLABORATION.md)。
