# OrderFlow-Agent

「Agent 大师之路」的订单售后练习。用 Python、FastAPI、Pydantic 和 LangGraph 完成查单、规则核对、人工确认和退款对账。网页用一条对话展开 Agent 的实时执行步骤，并提供 11 项课程实验。默认离线运行，退款只写本地模拟账本。

[阅读 Agent 大师之路](https://jupiter-ws.cn/series/ai-agent/) · [阶段 0–12 验收矩阵](docs/acceptance.md)

## 本地运行

安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，然后执行以下命令。项目支持 Python 3.11–3.14。首次运行会下载依赖。

```bash
git clone https://github.com/Jupiter363/OrderFlow-Agent.git
cd OrderFlow-Agent
uv sync --locked
uv run --locked uvicorn orderflow.api:app --host 127.0.0.1 --port 8100
```

打开 [退款演练](http://127.0.0.1:8100/)、[课程实验](http://127.0.0.1:8100/static/labs.html) 或 [API 文档](http://127.0.0.1:8100/docs)。首页也可以直达课程实验。服务提供 [/health/live](http://127.0.0.1:8100/health/live) 和 [/health/ready](http://127.0.0.1:8100/health/ready)。

默认用单个 Uvicorn worker，将 LangGraph 检查点和退款账本写入 `.orderflow/`。可以设置 `ORDERFLOW_DATA_DIR` 指定独立目录。重启时沿用同一目录，网页在同一个标签页刷新后会继续读取上次任务。

Docker 也可以使用同一个锁文件构建。命名卷用来保留检查点和账本。若要练习 PostgreSQL、Redis 和 Qdrant 的基本操作，可运行[可选基础设施配置](docs/acceptance.md#阶段-0-可选基础设施)。

```bash
docker build -t orderflow-agent .
docker run --rm -p 127.0.0.1:8100:8100 -v orderflow-data:/var/lib/orderflow orderflow-agent
```

## 从退款演练开始

默认订单 `ORD-A1B2C3D4` 是普通商品，实付 129.00 元，已付款 72 小时，尚未发货。教学规则 `refund-cn@18#R001` 要求普通商品已付款严格超过 48 小时且尚未发货。

| 界面场景 | 可以观察到的结果 |
| --- | --- |
| 符合规则，正常退款 | 确认前查看报价与证据，当前入账 0 笔。确认后出现 1 笔，拒绝后仍为 0 笔。 |
| 确认有效期已过 | 确认过期，当前入账 0 笔。 |
| 退款已入账，响应丢失 | 确认后暂停在待对账。点击「查询退款状态」，原操作完成对账，当前入账始终 1 笔。 |
| 响应超时，退款未入账 | 确认后暂停在待对账。查询原操作，确认未入账，当前入账 0 笔。 |
| 历史退款已入账 | 证据区展示历史凭证，本次新增 0 笔。 |
| 缺少物流证据、物流证据冲突 | 转入待补充证据，当前入账 0 笔。 |
| 无权查看此订单 | 权限检查拦截请求。响应没有订单内容和业务证据。 |
| 恰好付款 48 小时、预售商品、已发货 | 不满足当前规则，当前入账 0 笔。 |

先在首页输入「这笔订单发货了吗」，看右侧只执行订单查询路径。再问「请帮我看看这笔订单能不能退款」，依次打开「判断意图」「选择能力」「组装上下文」和「核验退款条件」。上下文页列出订单版本、物流来源、规则和证据编号。退款核验读取这份材料，最终停在人工确认。

每次「发送」会创建一个独立任务。同一轮的退款确认与对账继续使用原任务 ID。可展开「切换模拟场景」改变模拟数据，再用同一句话观察不同结果。切换「逐步查看」后，点「下一步」查看已收到的节点事件。展示节奏不会推进审批。

API 用 `POST /api/runs` 创建任务，例如发送 `{"scenario":"response_timeout"}`。从响应取得 `run_id` 和 `confirmation_token`，向 `POST /api/runs/{run_id}/confirm` 提交 `{"approved":true,"confirmation_token":"…"}`。通过 `GET /api/runs/{run_id}` 查询任务，通过 `POST /api/runs/{run_id}/reconcile` 恢复待对账任务。完整结构见 [API 文档](http://127.0.0.1:8100/docs)。

首页使用 `POST /api/live/runs` 逐行读取 NDJSON。收到 `started` 时保存任务 ID，工作流实际运行时返回 `step`，结束或暂停时返回 `result`，异常时返回 `error`。确认与对账在 `/api/live/runs/{run_id}/confirm` 和 `/api/live/runs/{run_id}/reconcile` 使用相同事件格式。断开连接后可以按任务 ID 查询已保存进度。

## 用同一个输入框练习意图路由

选「更多示例」或用你自己的说法。每条路径先查订单权限，然后沿条件边进入对应的工具节点。点开右侧节点，可以核对实际读取的工具、数据版本和结果。

| 你可以问 | 路由到的工具节点 |
| --- | --- |
| 我的包裹到哪了？ | `read_tracking` 查包裹轨迹 |
| 退款到账了吗？ | `read_refund_progress` 查模拟退款服务 |
| 退货有什么条件？ | `lookup_return_policy` 查退货条款 |
| 尺码不合适，可以换货吗？ | `lookup_exchange_policy` 查换货条款 |
| 能开电子发票吗？ | `read_invoice_status` 查开票状态 |
| 能改收货地址吗？ | `lookup_delivery_change_policy` 查配送变更条款 |
| 能取消这笔订单吗？ | `lookup_cancellation_policy` 查取消条款 |
| 售后工单处理到哪了？ | `read_after_sales_ticket` 查工单进度 |

这些工具只读取模拟资料。退款申请仍走独立审批和账本流程，订单取消、配送变更、开票、退换货和工单状态的查询不会修改业务数据。每次请求仍绑定当前练习订单，输入其他 ORD- 开头的编号时会拒绝读取。

这些工具节点共用一个执行器。意图先确定允许读的工具，条件边把任务送到对应节点，工具本身再核对权限。离线路由回归可以通过以下命令复跑，结果包括每种意图的样本数和错分。

```bash
uv run --locked python -m orderflow.labs.routing_eval --out qa-evidence/intent-paraphrases.json
```

## 运行课程实验

课程页先给出可带入售后对话的示例。发出问题后，沿任务轨迹核对 Agent 的意图、证据和动作。各章节还提供独立实验，可在网页或命令行运行。每项实验给出 `checks` 断言和 `details` 运行结果，命令行在断言失败时返回非零退出码。

```bash
uv run --locked python -m orderflow.labs
uv run --locked python -m orderflow.labs mcp-tools
uv run --locked python -m orderflow.labs rule-evidence --out qa-evidence/rule-evidence.json
```

[验收指南](docs/acceptance.md)列出了每个阶段的实验入口和应观察的输出，也包含版本化评估、训练产物、真实进程重启和浏览器验收的运行方法。

## 核心代码

| 主题 | 代码入口 |
| --- | --- |
| API 和结构化数据 | [FastAPI 接口](orderflow/api.py) · [Pydantic 模型](orderflow/models.py) |
| 意图路由、工具权限与证据 | [意图分类](orderflow/intent.py) · [只读工具](orderflow/core_tools.py) |
| 人工确认、持久执行和对账 | [LangGraph 工作流](orderflow/workflow.py) · [SQLite 退款账本](orderflow/ledger.py) |
| 课程实验与验收 | [实验实现](orderflow/labs/) · [网页](orderflow/static/) · [验收指南](docs/acceptance.md) |

也可以复制 `.env.example` 为 `.env`，再用 `uv run --locked uvicorn orderflow.api:app --env-file .env --host 127.0.0.1 --port 8100` 读取本地配置。

## 可选模型接入

配置 `ORDERFLOW_MODEL_BASE_URL`（带版本路径的兼容 API 基址）、`ORDERFLOW_MODEL`（模型名）和可选的 `ORDERFLOW_MODEL_API_KEY` 后，服务会在意图分类节点调用兼容的 `/chat/completions` 接口。模型只接收用户输入，并输出本项目定义的售后意图或请求澄清。离线路由支持常见中英文搭配、否定和歧义检测。连接失败或输出无法通过校验时，回退到离线分类。订单、规则、审批与写入由模拟业务代码处理。课程实验保留离线夹具。

MCP 实验运行本地只读服务。A2A 实验演示本地委派与查询子集，完整的远程 OAuth 和跨厂商互操作验收留作扩展。训练实验使用合成样本和小型线性路由器的低秩更新。发布实验使用本地灰度分流，恢复验证使用实际 SQLite 数据和服务进程。
