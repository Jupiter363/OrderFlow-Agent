# OrderFlow-Agent

「Agent 大师之路」的订单售后练习。用 Python、FastAPI、Pydantic 和 LangGraph 实现一条可暂停、可恢复的模拟退款流程。打开网页即可试用。默认使用离线意图规则和固定订单，退款只写本地模拟账本。

[阅读 Agent 大师之路](https://jupiter-ws.cn/series/ai-agent/)

## 本地运行

安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，然后执行以下命令。项目支持 Python 3.11–3.14。首次运行会下载依赖。

```bash
git clone https://github.com/Jupiter363/OrderFlow-Agent.git
cd OrderFlow-Agent
uv sync --locked
uv run --locked uvicorn orderflow.api:app --host 127.0.0.1 --port 8100
```

打开 [演练界面](http://127.0.0.1:8100/) 或 [API 文档](http://127.0.0.1:8100/docs)。默认将工作流检查点和退款账本写入 `.orderflow/`，也可以设置 `ORDERFLOW_DATA_DIR`。重启服务时沿用同一个目录，网页在同一个标签页刷新后会继续读取上次任务。

Docker 也可以使用同一个锁文件构建。命名卷用来保留检查点和账本。

```bash
docker build -t orderflow-agent .
docker run --rm -p 127.0.0.1:8100:8100 -v orderflow-data:/var/lib/orderflow orderflow-agent
```

## 从路线图的练习开始

默认是订单 `ORD-A1B2C3D4`。普通商品实付 129.00 元，已付款 72 小时，尚未发货。规则 `refund-cn@18#R001` 要求严格超过 48 小时。金额、商品类型、支付时间和物流状态来自模拟业务快照。

| 界面场景 | 可以观察到的结果 |
|---|---|
| 符合规则，正常退款 | 确认前有证据和退款预览，账本为 0。确认后有一笔退款。拒绝后账本仍为 0。 |
| 退款已入账，响应丢失 | 确认后工作流暂停在待对账。点击「查询退款状态」，读取模拟退款服务的权威结果。账本始终只有一笔。 |
| 缺少物流证据 | 暂停在待补充证据，账本为 0。 |
| 无权查看此订单 | 权限检查拦截请求，界面只显示权限结果。 |
| 恰好付款 48 小时 | 不满足严格大于 48 小时的条件。 |
| 预售商品 | R001 不适用，当前练习结束。 |

也可把问题换成「这笔订单发货了吗」，观察只读查单路径。每次「开始演练」都会创建一个独立任务，用同一份模拟订单覆盖不同场景。

## 核心代码

| 文章主题 | 代码入口 |
|---|---|
| 工程基础栈与结构化数据 | [FastAPI 接口](orderflow/api.py) · [Pydantic 模型](orderflow/models.py) |
| 意图识别和工具调用 | [意图分类](orderflow/intent.py) · [LangGraph 工作流](orderflow/workflow.py) |
| 证据、规则与人工确认 | 工作流先查权限、订单和规则，判断退款资格后暂停，等待本次报价对应的决定。 |
| 持久执行和幂等对账 | LangGraph 的 SQLite 检查点保存任务进度，[退款账本](orderflow/ledger.py) 持久化退款操作和模拟入账结果。 |
| 演练与观察 | [网页](orderflow/static/) 展示执行轨迹、证据、操作编号和入账次数。 |

API 先用 `POST /api/runs` 创建任务，例如发送 `{"scenario":"response_timeout"}`。从返回结果取得 `run_id` 和 `confirmation_token`，向 `POST /api/runs/{run_id}/confirm` 提交 `{"approved":true,"confirmation_token":"…"}`。使用 `GET /api/runs/{run_id}` 读取任务，使用 `POST /api/runs/{run_id}/reconcile` 恢复待对账任务。API 文档列出完整参数和响应。

## 可选模型接入

配置 `ORDERFLOW_MODEL_BASE_URL`（带版本路径的兼容 API 基址）、`ORDERFLOW_MODEL`（模型名）和可选的 `ORDERFLOW_MODEL_API_KEY` 后，服务会在意图分类节点调用兼容的 `/chat/completions` 接口。模型接收用户输入并选择查单、退款或请求澄清。连接失败或输出无法通过校验时回退到离线分类。订单、退款规则、审批与写入由模拟业务代码处理。

当前仓库覆盖路线图的单服务练习。规则检索用固定版本的本地证据，权限用演练身份，运行用单个 Uvicorn worker。MCP、A2A、生产鉴权和分布式部署留给后续章节的扩展练习。
