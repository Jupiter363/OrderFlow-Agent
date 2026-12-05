# OrderFlow-Agent 云端接续记录

这是第二轮集成前的交接快照。当前运行和验收入口见 [验收指南](acceptance.md)。

在 `Jupiter363/OrderFlow-Agent` 的 `codex/orderflow-round-2` 分支继续。目标是完成两轮优化，覆盖「Agent 大师之路」路线图阶段 0–12 的 OrderFlow 教学任务，并留可复现验收记录。 [课程路线图](https://jupiter-ws.cn/posts/agent/elite-agent-engineer-roadmap/)

## 已完成

- 第一轮提交 `498deef`。扩展订单条件、审批有效期和两类退款超时。手机端操作后会聚焦任务结果并滚到下一步按钮。
- 第一轮 [GitHub Actions](https://github.com/Jupiter363/OrderFlow-Agent/actions/runs/47537611032) 已通过 45 项契约检查和桌面、手机浏览器流程。
- 第二轮各实验初稿已在 `orderflow/labs/`。课程实验界面在 `orderflow/static/labs.html`。这些文件尚未集成验收。

## 接续任务

1. 注册 `GET /api/labs` 目录和 `POST /api/labs/{id}/run`。目录应返回 `[{id,title,summary,stages}]`，运行应返回 `{id,title,passed,checks,details}`。`passed` 由每项实际断言求值。向首页增加课程实验入口。
2. 用官方 MCP SDK v1 添加 `mcp>=1.20,<2` 并更新 uv 锁文件。运行 `mcp-tools` 的 stdio 和 `a2a-handoff` 的本地授权委派，说明 A2A 实现仅覆盖本课要用的 JSON-RPC 场景。其余各模块有 `LABS` 和 `run_lab`。
3. 修复 `evaluation.py` 中待接线的离线配置。给 `OrderFlowLab` 添加可选的意图分类器参数，默认沿用现有行为。实验使用 `IntentDecision(intent=offline_intent(text), source="offline")` 注入，避免外部密钥影响可复现性。保留退款 API、审批和 SQLite 检查点兼容。
4. 对照阶段 0–12 补齐 README、实验入口和验收矩阵。加入健康探针及可选本地基础设施练习。对检索、微调、A2A、灰度实验明确教学实现与真实部署边界。
5. 扩充 pytest 与 Playwright。检查每个实验 UI 能运行，实际重启后从同一 SQLite 数据目录恢复待对账任务，运行版本化评估，检查两个超时场景的退款笔数。保留桌面和手机截图与失败诊断。现有工作流见 `.github/workflows/acceptance.yml`。
6. 用户要求在云端完成开发和验证。请运行完整验收，处理失败，完成后给出提交、测试范围、证据与已知限制。第二轮集成验收通过前保留公开 `main` 原样。博客不在此工作区，无须修改博客。

所有业务数据和付款均使用本地模拟器。不要引入用户凭据或真实订单数据。
