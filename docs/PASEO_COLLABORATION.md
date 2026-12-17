# Paseo 多 Agent 协同机制与工程落地方案

本手册梳理 Paseo 的底层多 Agent 协同能力，并将其与本项目的 **6 层防覆盖与门禁体系**结合，形成可立即落地的标准作业流程（SOP）。

---

## 1. Paseo 核心架构全景

Paseo 是一个本地优先（Local-First）的开源 Agentic 开发与编排平台（Daemon + Desktop/Mobile/Web/CLI + MCP）：

- **Daemon 守护进程**：运行在本机或远端服务器（本机当前运行 `v0.21.5`，`serverId: srv_AA0hTXDpl8hi`，监听 `127.0.0.1:6767`），统一管理项目（Project）、工作区（Workspace）、托管终端、服务反向代理、定时任务与各类 Coding Agent 会话。
- **跨 Provider 异构编排**：支持 Antigravity、Claude Code、Codex、Copilot、OpenCode、Pi、Gemini CLI 等多种 Provider；不同子任务可按专长委派给不同模型或配置好的 **Agent Profile**。
- **双通道控制面**：
  - **MCP 工具面**：主 Agent 直接调用 `create_workspace`、`create_agent`、`send_agent_prompt`、`list_agents`、`get_agent_status`、`archive_workspace`、`list_workspace_scripts`、`start_workspace_script` 等工具进行自动化编排。
  - **CLI 命令行面**：`paseo workspace`、`paseo run`、`paseo send`、`paseo script`、`paseo schedule`、`paseo heartbeat` 与 MCP 拥有完全一致的归属与生命周期语义，且支持 `--host` 跨主机编排。

---

## 2. Worktree 物理隔离与 `paseo.json` 生命周期

### 2.1 三种 Worktree 创建模式

1. **`branch-off`（推荐日常开发）**：从指定基线 ref（有远端时强烈建议显式传 `origin/main`，避免本地 `main` 过期；纯本地仓库传 `refs/heads/main`）拉出全新分支与独立 worktree。
2. **`checkout-branch`**：检出已存在分支到独立 worktree（若该分支已在其他 worktree 检出，Paseo 会直接复用而非重复创建）。
3. **`checkout-pr`**：直接将指定 PR 编号检出到独立 worktree 进行审查或修补。

默认托管目录位于 `~/.paseo/worktrees/<source-path-hash>/<worktree-slug>/`，归档最后一个引用该 worktree 的 workspace 时，Paseo 会自动执行 `teardown` 并清理目录。

### 2.2 `paseo.json` 与 `.worktreeinclude` 协同

- **`.worktreeinclude`**（最先执行）：将 `.gitignore` 忽略的本地必要文件（如 `.env.local`）从源工作区复制到新 worktree，绝不纳入 Git 版本控制。
- **`paseo.json` → `worktree.setup`**（随后执行）：每次创建新 worktree 自动运行初始化命令。本项目已配置自动执行 `bash scripts/setup-hooks.sh --quiet`，确保**每个新 worktree 出生即强制挂载 `.githooks`**。
- **`paseo.json` → `scripts`（普通脚本 & Service 服务）**：
  - 普通脚本（如 `check-fast`、`check-full`、`self-test`）可通过 UI、CLI 或 MCP 一键触发。
  - `type: "service"` 服务由 Paseo 分配独立动态端口 `$PASEO_PORT`（及互访变量 `$PASEO_SERVICE_<NAME>_URL`），彻底避免多 worktree 并行启动 dev server 时端口撞车。

---

## 3. 多 Agent 协同模式与通信机制

### 3.1 推荐拓扑：主控编排 + 并行 Feature Worktree + 唯一集成官（Integrator）

```text
                ┌──────────────────────────────┐
                │  主控 Agent / Coordinator     │
                │  （规划任务、拆分边界、汇总）  │
                └──────┬───────────────┬───────┘
                       │               │
       create_workspace(worktree)   create_workspace(worktree)
                       ▼               ▼
         ┌──────────────────┐   ┌──────────────────┐
         │ Feature Agent A  │   │ Feature Agent B  │
         │ worktree: feat-a │   │ worktree: feat-b │
         │ 自跑 check.sh    │   │ 自跑 check.sh    │
         └────────┬─────────┘   └────────┬─────────┘
                  └──────────┬───────────┘
                             ▼  独立评审（Reviewer / Advisor）
                 ┌───────────────────────┐
                 │  唯一集成官 Integrator │
                 │  worktree: integrator │
                 │  串行合入 → check full │
                 │  → 推送 PR / main      │
                 └───────────────────────┘
```

### 3.2 四种标准编排范式

| 范式 | 适用场景 | Paseo 操作方式 |
| :--- | :--- | :--- |
| **并行开发（Fan-out Worktrees）** | 多个互不阻塞的功能/Bug 同时推进 | 为每个任务调用 `create_workspace(isolation: "worktree")` + `create_agent`，完成后逐一核验 diff 与门禁证据 |
| **实现-评审分离（Implement then Review）** | 避免写代码的 Agent 自查盲区 | Feature Agent 完成后，在同一 `workspaceId` 启动第二个只读 Reviewer Agent（明确要求不改文件）审计 diff 与测试缺口 |
| **独立顾问 / 委员会（Advisor / Committee）** | 架构决策、卡死排障、复杂方案权衡 | 使用 `/paseo-advisor`（单顾问）或 `/paseo-committee`（双异构高推理 Agent 独立分析并交叉收敛），全程禁止修改文件 |
| **上下文交接（Handoff）** | 长对话上下文臃肿或需切换执行人 | 使用 `/paseo-handoff` 生成自包含任务简报，移交给全新 Agent（可选独立 worktree） |

### 3.3 异步通知与运行中干预（Steering）

- **事件驱动，严禁轮询**：`create_agent` 默认 `notifyOnFinish: true`，父 Agent 结束当前轮次即可休眠，子 Agent 完成、报错或请求权限时 Paseo 自动唤醒父 Agent。
- **跨 Agent 通信**：通过 `send_agent_prompt({ agentId, prompt, activeTurnBehavior })` 向任意同宿主机（或带 `serverId` 跨主机）Agent 发送消息：
  - `steer`（默认）：在目标 Agent 下一步推理时注入指令（注意若目标中途终止，未读 steer 会丢失）；
  - `queue`：等当前 turn 结束后必达；
  - `interrupt`：立即中断当前 turn 并以新消息开启新 turn。
- **长程自治**：
  - `create_heartbeat`：按 cron 周期唤醒**同一个** Agent 延续上下文推进长任务或看护构建（务必设置 `expiresIn` / `maxRuns`）；
  - `create_schedule`：按 cron 周期拉起**全新** Agent 执行巡检、回归测试或定时汇报。

---

## 4. 关键避坑指南

1. **有远端后统一以 `origin/main` 拉分支**：裸 `main` 会优先解析本地分支，若本地 `main` 落后于远端会导致新 worktree 基于旧历史开叉。
2. **`paseo.json` 必须提交到基线分支**：Paseo 读取的是所选 `baseBranch` 中**已提交版本**的 `paseo.json`，未提交的修改不会作用于新建 worktree。
3. **动态端口绑定**：后续新增 Web/API 服务时，务必监听 `$PASEO_PORT` 而非写死端口，保证多 worktree 并发运行互不冲突。
4. **建议配置 Agent Profiles**：可在 Paseo Desktop 的 **Settings → Agent profiles** 中按角色（如 `Planner`、`Implementer`、`Reviewer`）保存模型、思考深度与 `When to use` 说明，供编排器按需自动挑选。
