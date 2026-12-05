# OrderFlow 课程验收

阶段 0–12 共用订单 `ORD-A1B2C3D4`。默认普通商品实付 129.00 元，已付款 72 小时且未发货。教学规则 `refund-cn@18#R001` 要求严格超过 48 小时。主流程和各实验都运行模拟数据。

## 阶段与验收输出

启动 [本地服务](../README.md#本地运行)，可从首页进入[课程实验](http://127.0.0.1:8100/static/labs.html)。用命令行运行时，将表中的实验 ID 传给 `python -m orderflow.labs`。

| 阶段 | 入口 | 应观察的结果 |
| --- | --- | --- |
| 0 工程基础栈 | `runtime-contract` · [API 文档](http://127.0.0.1:8100/docs) · `/health/live`、`/health/ready` | 能启动 FastAPI 服务。合法请求得到结构化任务，错误字段或类型得到校验拒绝。默认模式只需要 SQLite。还可将证据不足的同一任务转交模拟工单，重复提交沿用原工单号。 |
| 1 Prompt 工程 | `prompt-contract` | 能选用指定版本并回退。建议必须通过结构校验，且预览必须引用授权的订单和规则证据。 |
| 2 Agent 范式 | `paradigms` | 比较固定回复、受限只读工具计划和实际 LangGraph 流程。轨迹列出工具调用，C001 进入待确认，48 小时边界拒绝。 |
| 3 Agent Harness | `runtime-contract` · 退款演练 | 图先记录订单、规则和报价，再通过检查点暂停。只有匹配的有效确认可以推进写入。 |
| 4 Tool Calling、MCP 与 Skills | `mcp-tools` | MCP 客户端发现并调用本地标准 stdio 服务，读取订单、物流和规则资源；范围检查拒绝其他订单。实验展示 Skill 如何加入规则资料。 |
| 5 记忆与上下文 | `memory` | 展示任务、用户和事件记忆的不同范围，验证同意、租户与主体隔离、纠正、删除、过期和预算。权威物流状态优先。 |
| 6 RAG、GraphRAG 与规则 | `rule-evidence` | 沿订单、商品类型、规则的显式关系和生效日期查到正确版本。历史日期返回旧规则，报价的证据 ID 都可解析。C001 显示责任方为商家、等待确认且写入数为零。退款准入由确定性规则判断，规则门禁不使用向量相似度。 |
| 7 规划、反思与验证 | `plan-verifier` | 缺失时在预算内补查一次，遇到证据冲突停止。主退款流程分别演示待补证和证据齐备后请求确认，审批前均为 0 笔写入。 |
| 8 多 Agent 与 A2A | `a2a-handoff` | 读取本地 Agent Card，委派只读证据任务。模拟响应丢失后，沿用同一委派身份找回任务。未授权请求被拒绝。对比分工与本地基线的证据、角色记录和本次用时。 |
| 9 微调工程 | `tool-sft` · [训练命令](#导出训练和评估结果) | 导出分组隔离的训练集和留出集，比较低秩更新前后的工具决策。结构化输出、只读工具和权限边界仍须满足约束。 |
| 10 安全与可靠性 | `runtime-contract` · `prompt-contract` · 退款演练 | 未授权场景不披露证据，外部自由文本不提供可信授权。错误凭据、过期确认和拒绝不入账，两类超时保持 0 或 1 笔。 |
| 11 评估与可观测性 | `eval-trace` · [评估命令](#导出训练和评估结果) | 执行版本化的 15 个用例，核对业务结果、退款笔数和轨迹。报告列出失败归因、运行耗时和相对于基线的退化。 |
| 12 生产部署与 AgentOps | `release-recovery` · [服务重启](#手动验收服务重启) | 本地灰度指针回退后，新任务使用稳定版本，旧任务保留原发布标签。服务进程重启后可按原任务和操作编号完成对账。 |

MCP 实验在本地使用只读工具和标准 stdio 传输。A2A 实验只覆盖所用的本地发现、认证、委派与查询行为。完整远程 OAuth、生产身份体系以及跨厂商 A2A 合规性需要独立验收。阶段 6 以显式关系及版本规则演示证据检索，规模化图检索和向量检索可另行扩展。阶段 9 的低秩更新在小型线性路由器上运行，样本为合成数据。结果用于教学，不代表大模型 LoRA 或生产泛化表现。阶段 12 的发布策略由本地注册表模拟，SQLite 检查点与退款账本是真实持久化。

## 阶段 0 可选基础设施

默认开发环境用 SQLite。已有 Docker 和 Docker Compose 时，也可以直接启动应用，或用 `infra` 配置附带 PostgreSQL、Redis 和 Qdrant。

```bash
docker compose up -d --build --wait
```

在仓库根目录启动下列配置并运行基础设施检查。检查访问应用就绪接口，执行 PostgreSQL 查询、Redis 带过期时间的写入与读取，以及 Qdrant 临时集合的写入与查询。检查完成后会清理临时记录。可选服务用于阶段 0 基础设施练习，应用主流程继续使用 SQLite。

```bash
docker compose --profile infra up -d --build --wait
uv run --locked python scripts/infra_smoke.py
docker compose --profile infra down
```

应用和 Qdrant 只监听本机回环地址，端口默认分别为 8100 和 6333。可设置 `ORDERFLOW_PORT` 和 `ORDERFLOW_QDRANT_PORT`。PostgreSQL 和 Redis 留在 Compose 内部网络。普通 `down` 保留命名数据卷。

## 运行实验并导出报告

在仓库根目录执行。安装依赖后这些命令无需启动网页服务，也不需要模型密钥。

```bash
uv sync --locked
uv run --locked python -m orderflow.labs
uv run --locked python -m orderflow.labs runtime-contract
uv run --locked python -m orderflow.labs a2a-handoff --out qa-evidence/a2a-handoff.json
```

不带参数列出实验。单项实验输出 `checks` 和 `details`，`--out` 将报告保存为 JSON。任一断言失败时，命令以非零状态退出。网页实验使用相同的入口，也可以通过 `GET /api/labs` 列出实验，用 `POST /api/labs/{lab_id}/run` 运行一项。

### 导出训练和评估结果

```bash
uv run --locked python -m orderflow.labs.training --output-dir qa-evidence/tool-sft
uv run --locked python -m orderflow.labs.evaluation --out qa-evidence/eval-baseline.json
uv run --locked python -m orderflow.labs.evaluation --baseline qa-evidence/eval-baseline.json --out qa-evidence/eval-candidate.json
```

训练导出 `train.jsonl`、`holdout.jsonl`、`adapter.json` 和 `report.json`。对比同一留出集上的基线与低秩更新结果，并检查非法工具或越权读取次数。评估保存每个用例的状态、退款笔数、节点和耗时。修改规则或工作流后，用旧版本生成的 `orderflow-eval@1` 报告评估候选版本；如果原先通过的用例失败，报告将其列入 `regressions` 并返回非零状态。

### 手动验收服务重启

1. 在仓库根目录启动服务。沿用同一个数据目录和端口，建议为本次验收选择独立的 `ORDERFLOW_DATA_DIR`。
2. 在首页选择「退款已入账，响应丢失」，发起任务并确认退款。界面进入待对账时，记下任务 ID 和操作编号，此时当前入账 1 笔。
3. 停止 Uvicorn 进程，再用相同数据目录启动。保持同一个网页标签页并刷新，或用 `GET /api/runs/{run_id}` 查看原任务。
4. 点击「查询退款状态」。原操作应进入已退款，操作编号不变，入账仍为 1 笔。对「响应超时，退款未入账」场景重复这些步骤，对账后应确认未入账，入账仍为 0 笔。

## 手动观察实时流程

1. 发送「这笔订单发货了吗」。点击「判断意图」，核对当前意图、分类来源和随后执行的只读能力。
2. 发送「请帮我看看这笔订单能不能退款」。点击「组装上下文」，对照右侧的订单版本、物流事实、规则和证据编号。此时退款账本仍是 0 笔。
3. 用相同请求，切换到「物流证据冲突」场景。右侧应展示两个来源和不同发货事实，这轮停在待补证据，无法通过界面确认退款。
4. 勾选「逐步查看」再次发起请求。通过「下一步」阅读已收到的节点事件。取消勾选会恢复实时展示，确认和对账仍只由各自的按钮推进。

## 核对多意图及工具节点

1. 在同一个输入框分别问「退货有什么条件」和「尺码不合适，可以换货吗」。检查右侧是否走到两个不同的只读节点，且都没有出现审批按钮。
2. 切换到「历史退款已入账」场景，发送「退款到账了吗」。确认它查询退款状态，且单独的查询任务没有新增退款。
3. 输入两个需要独立处理的请求，或显式输入其他订单号。前一种先询问要处理哪个目标，后一种不显示订单与证据。
4. 在验收报告中打开 `routing_generalization`，查看不同说法在同一意图下的命中情况。也可运行 `uv run --locked python -m orderflow.labs.routing_eval`。

## 运行自动检查

浏览器脚本使用独立端口和临时数据目录，可以与本地预览同时运行。

```bash
uv run --locked pytest -q
uv run --locked playwright install chromium
uv run --locked python scripts/cloud_ui.py
```

pytest 用于验证业务契约、课程实验和持久化行为。Playwright 用于重放桌面及手机端的交互。浏览器证据输出到 `qa-evidence/`。仓库的 [GitHub Actions 工作流](../.github/workflows/acceptance.yml)列出了 CI 的依赖安装和检查命令。

## 第一轮记录

[第一轮 GitHub Actions](https://github.com/Jupiter363/OrderFlow-Agent/actions/runs/47537611032)通过 45 项契约检查和桌面、手机端浏览器流程，覆盖订单条件、审批有效期和两类退款超时。阶段矩阵列出第二轮扩展内容的验收目标。
