# 上线标准与基础门禁体系（Release Standards & Quality Gates）

> 本规范参考《多 Agent 协同合并到 main 的防覆盖与质量保障机制》实战体系建立，将“靠人/Agent 自觉”转化为“工程上无法绕过的硬约束”，并随新项目技术栈演进持续扩展。

---

## 1. 核心原则

1. **单一真相（Single Source of Truth）**：本地手动检查、`pre-commit` / `pre-push` 钩子与 GitHub Actions CI 全部调用同一入口 `bash scripts/check.sh`，消除“本地绿、CI 红”或“规则分叉”。
2. **Fail-Closed（故障封闭）**：任何量具、脚本、测试运行器或缓存模块遇到「读不到输出 / 0 条测试 / Git 异常 / 权限失败」时，**一律退出非零判红**，绝不允许将异常静默折叠为通过（0）。
3. **量具先自检（Self-Test First）**：防止守卫脚本因正则漂移或环境差异“静默放行”，所有核心守卫均提供 `--self-test` 阳性（必拦）+ 阴性（必放）对照验证。
4. **分层提速但不降质**：提交前跑快门禁（目标 ≤15s，杜绝开发者因等待太久而 `--no-verify`），推送前跑全门禁 + 构建 + 性能基线，并借助 Fail-Closed 子树哈希缓存避免重复编译未改动模块。

---

## 2. 六层纵深防御架构

| 层级 | 防御目标 | 落地机制 | 对应文件 |
| :--- | :--- | :--- | :--- |
| **L1 物理隔离与串行集成** | 防止多 Agent 同目录互踩、直推污染 `main` | Paseo 独立 Git Worktree + 独立功能分支 + 唯一集成官（Integrator）串行审计合入 | `paseo.json`、`.worktreeinclude`、`docs/PASEO_COLLABORATION.md` |
| **L2 防覆盖三件套（CAS / 反回滚）** | 防止过期索引静默覆盖他人刚提交的代码或误删整批文件 | `safe-commit.sh`（zsh 强校验 + 基线验证 + 文件双向差集 + 禁删行 + CAS `update-ref`）、`check-ghost-deletions.py`、`check-stale-deletions.py` | `scripts/safe-commit.sh`、`scripts/check-ghost-deletions.py`、`scripts/check-stale-deletions.py` |
| **L3 提交前快门禁与子树缓存** | 快速阻断低级错误、密钥泄密、Shell 语法坑与误删 | `.githooks/pre-commit` → `scripts/check.sh fast` + `check-module-cache.py` Fail-Closed 子树哈希缓存 | `.githooks/pre-commit`、`scripts/check.sh`、`scripts/check-module-cache.py` |
| **L4 推送前全门禁与构建红线** | “能跑”不等于“能发布”：全量构建、端到端/性能红线、CI 同口径复验 | `.githooks/pre-push` → `scripts/check.sh full` + GitHub Actions `ci.yml` | `.githooks/pre-push`、`.github/workflows/ci.yml` |
| **L5 量具自检与运行期防爆护栏** | 防止守卫自身静默失效，防止 Agent 运行期误杀宿主机服务或强推破坏 | 全部守卫内置 `--self-test` + `guard-bash.py` PreToolUse 命令防爆拦截 | `scripts/guard-bash.py`、`scripts/lint-shell-vars.py`、`scripts/check-secrets.py` |
| **L6 原子发布、回滚与上线实证** | 防止并发发布竞态、版本号倒挂与半成品覆盖 | `flock` 独占锁发布、版本号严格递增校验、先写制品后原子 `rename` manifest、保留最近 2 版、上线后健康探活 | 随业务制品形态在 `scripts/release/` 接入 |

---

## 3. 上线准入标准（Definition of Ready to Merge & Release）

### 3.1 PR / 分支合入 `main` 必过清单

- [ ] **隔离来源**：改动产生于独立 Worktree 与功能分支，非脏工作区直接提交。
- [ ] **门禁全绿**：`bash scripts/check.sh full`（含所有量具 `--self-test`）在当前 `HEAD^{tree}` 上退出码为 `0`。
- [ ] **GitHub CI 全绿**：远端 CI 流水线（`CHECK_NO_CACHE=1` 强跑模式）全部通过，无跳过。
- [ ] **防覆盖核验**：`check-ghost-deletions.py` 与 `check-stale-deletions.py` 通过；若存在跨分支冲突，已由集成官逐行审计融合。
- [ ] **防泄密核验**：`check-secrets.py`（R1 敏感文件名 / R2 哨兵 / R3 本地私有 env 值 / R4 密钥格式）零命中。
- [ ] **风险标签与定向审计**：已在 PR / 任务描述中标注风险标签，并完成对应专项核查：
  - `security`：鉴权、权限边界、密钥与输入校验专项核查
  - `data-migration`：数据库 schema 变更、备份、可回滚性核查
  - `external-io`：外发请求、邮件/消息/写外部系统操作确认门核查
  - `breaking`：接口/配置破坏性变更与迁移说明
  - `infra`：CI、构建、部署、门禁脚本自身变更（必须重跑全量 `--self-test`）
  - `other`：常规功能/文档变更

### 3.2 正式发布上线（Release）必过清单

1. **版本单调递增**：新版本号严格大于线上当前 manifest 版本，拒绝同版本覆盖或降级。
2. **原子切换（Atomic Publish）**：使用 `flock` 独占锁串行化发布；制品包校验 SHA-256 一致后再通过 `os.replace` 原子替换 `manifest.json`。
3. **可回滚窗口**：线上至少保留最近 2 个完整版本制品，支持秒级回滚。
4. **上线后真实冒烟（Post-Deploy Smoke）**：验证核心健康检查接口 / 进程存活 / 关键鉴权路径返回预期状态码，留存实证记录。

---

## 4. 可扩展技术栈门禁槽位（`scripts/gates/`）

当新项目确定并引入具体技术栈（如 TypeScript/Node.js、Python、Go、Rust、Swift）时，无需重写门禁总控：

- 在 `scripts/gates/` 下添加可执行脚本：
  - `fast-<name>.sh`：在 `pre-commit`（`fast`）与 `pre-push`（`full`）阶段自动执行（例如：`tsc --noEmit`、单元测试、Linter）。
  - `full-<name>.sh`：仅在 `pre-push`（`full`）与 CI 阶段执行（例如：生产 `build`、集成测试、性能基准红线）。
- 脚本执行时可读取环境变量 `REPO_ROOT`、`CHECK_MODE`、`PRE_PUSH_REMOTE`、`PRE_PUSH_REFS`。
- 如需接入子树哈希缓存加速，只需在 `scripts/check-module-cache.py` 的 `MODULE_DEPS` 中注册该门禁及其全部跨模块依赖路径即可。
