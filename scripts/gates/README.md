# 可插拔技术栈门禁目录（scripts/gates/）

`scripts/check.sh` 会按文件名字典序自动发现并运行本目录下的可执行 `.sh` 脚本：

| 命名规则 | 执行时机 | 适用场景示例 |
| :--- | :--- | :--- |
| `fast-*.sh` | `pre-commit`（`fast`）与 `pre-push`（`full`） | `tsc --noEmit`、单元测试（vitest / pytest / go test）、ESLint / Ruff |
| `full-*.sh` | 仅 `pre-push`（`full`）与 GitHub CI | 生产 `build`、E2E / 集成测试、性能延迟红线、打包验签 |

## 编写规范（Fail-Closed）

1. 必须加 `chmod +x` 且以 `#!/usr/bin/env bash` 和 `set -euo pipefail` 开头。
2. 变量相邻中文标点必须使用 `${VAR}` 花括号写法。
3. 严禁把“0 条测试 / 未找到构建目标 / 命令报错”折叠为 `exit 0`。
4. 可直接使用总控注入的环境变量：
   - `REPO_ROOT`：仓库根目录绝对路径
   - `CHECK_MODE`：当前模式（`fast` 或 `full`）
   - `CHECK_WORKERS`：推荐并发 worker 上限
   - `PRE_PUSH_REMOTE` / `PRE_PUSH_REFS`：推送阶段透传的 ref 信息
5. 如需启用子树哈希缓存加速，请在 `scripts/check-module-cache.py` 的 `MODULE_DEPS` 中注册该门禁名称与全部依赖路径。
