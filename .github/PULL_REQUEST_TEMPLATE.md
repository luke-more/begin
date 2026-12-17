## 变更摘要

<!-- 简述本次 PR 解决的问题、改动范围及设计要点 -->

## 风险标签（必选，至少勾选一项）

- [ ] `security`（鉴权、权限边界、密钥、输入校验）
- [ ] `data-migration`（数据库 Schema 变更、数据迁移、可回滚性）
- [ ] `external-io`（外发邮件/消息/写第三方系统，需确认门）
- [ ] `breaking`（破坏性接口/配置变更）
- [ ] `infra`（CI / 构建 / 门禁脚本 / 发布流水线）
- [ ] `other`（常规功能或文档变更）

## 质量门禁与实证

- [ ] 改动来自独立 Git Worktree 与功能分支（未在 `main` 直接开发）
- [ ] 本地执行 `bash scripts/check.sh full` 全部通过（未用 `--no-verify`）
- [ ] 若改动涉及门禁/脚本，已通过 `bash scripts/check.sh self-test`

```text
# 粘贴核心验证命令与通过结果摘要
```
