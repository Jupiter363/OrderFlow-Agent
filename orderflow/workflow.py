from secrets import compare_digest, token_urlsafe
from typing import Any, NotRequired, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .intent import classify_intent
from .ledger import RefundLedger
from .models import (
    Confirmation,
    Evidence,
    Intent,
    IntentSource,
    OrderSnapshot,
    RefundPolicy,
    RefundQuote,
    RunEvent,
    RunStatus,
    Scenario,
)


ORDER_ID = "ORD-A1B2C3D4"
BUYER_ID = "demo-buyer"
RULE = RefundPolicy(
    version="refund-cn@18#R001",
    minimum_paid_hours=48,
    description="普通商品支付超过 48 小时且尚未发货，可申请全额退款。",
)


class WorkflowState(TypedDict):
    run_id: str
    scenario: Scenario
    request: str
    subject_id: str
    status: RunStatus
    message: str
    events: list[dict]
    evidence: list[dict]
    intent: NotRequired[Intent]
    intent_source: NotRequired[IntentSource]
    order: NotRequired[dict]
    policy_version: NotRequired[str]
    quote: NotRequired[dict]
    confirmation: NotRequired[dict]
    operation_id: NotRequired[str]


def token_matches(expected: str, provided: str) -> bool:
    return compare_digest(expected.encode(), provided.encode())


def initial_state(run_id: str, scenario: Scenario, request: str) -> WorkflowState:
    return {
        "run_id": run_id,
        "scenario": scenario,
        "request": request,
        "subject_id": "demo-other-buyer" if scenario == "permission_denied" else BUYER_ID,
        "status": "processing",
        "message": "正在读取练习订单。",
        "events": [],
        "evidence": [],
    }


def read_order_snapshot(subject_id: str, scenario: Scenario) -> OrderSnapshot | None:
    """Read a per-run fixture under the simulated buyer's resource scope."""
    if subject_id != BUYER_ID:
        return None
    version = "order@1" if scenario in ("eligible", "response_timeout") else f"{scenario}@1"
    return OrderSnapshot(
        order_id=ORDER_ID,
        amount_cents=12900,
        paid_hours=48 if scenario == "threshold_boundary" else 72,
        product_type="preorder" if scenario == "preorder" else "standard",
        shipment_status=None if scenario == "missing_evidence" else "not_shipped",
        version=version,
    )


def record(state: WorkflowState, node: str, message: str, **updates: Any) -> dict:
    event = RunEvent(node=node, message=message)
    return {**updates, "message": message, "events": [*state["events"], event.model_dump()]}


def classify(state: WorkflowState) -> dict:
    decision = classify_intent(state["request"])
    source = "模型" if decision.source == "model" else "离线分类器"
    labels = {"refund": "退款申请", "order_status": "查询订单", "clarify": "需要澄清"}
    return record(
        state,
        "classify_intent",
        f"由{source}判定请求意图为{labels[decision.intent]}。",
        intent=decision.intent,
        intent_source=decision.source,
    )


def clarify(state: WorkflowState) -> dict:
    return record(
        state, "clarify", "请说明想查询订单状态，还是想核对退款条件。", status="needs_clarification"
    )


def read_order(state: WorkflowState) -> dict:
    order = read_order_snapshot(state["subject_id"], state["scenario"])
    if order is None:
        return record(
            state, "read_order", "当前演示身份没有这笔订单的读取权限。", status="permission_denied"
        )
    shipment_label = {"not_shipped": "尚未发货", "shipped": "已发货", None: "缺少发货记录"}
    product_label = {"standard": "普通商品", "preorder": "预售商品", None: "商品类型未知"}
    paid_label = (
        "缺少支付时间" if order.paid_hours is None else f"已支付 {order.paid_hours} 小时"
    )
    evidence = [
        Evidence(
            source="订单快照",
            detail=f"{order.order_id}，{product_label[order.product_type]}，{paid_label}。",
        ),
        Evidence(source="物流快照", detail=f"{shipment_label[order.shipment_status]}。"),
    ]
    message = "已读取订单。"
    status: RunStatus = "processing"
    if state["intent"] == "order_status":
        status = "order_status"
        message = f"已查询订单，{shipment_label[order.shipment_status]}。"
    return record(
        state,
        "read_order",
        message,
        status=status,
        order=order.model_dump(),
        evidence=[item.model_dump() for item in evidence],
    )


def retrieve_policy(state: WorkflowState) -> dict:
    evidence = Evidence(source=RULE.version, detail=RULE.description)
    return record(
        state,
        "retrieve_policy",
        f"已检索适用范围待核对的规则 {RULE.version}。",
        policy_version=RULE.version,
        evidence=[*state["evidence"], evidence.model_dump()],
    )


def evaluate_policy(state: WorkflowState) -> dict:
    order = OrderSnapshot.model_validate(state["order"])
    if order.product_type is None or order.paid_hours is None or order.shipment_status is None:
        return record(
            state,
            "evaluate_policy",
            "订单或物流证据不完整，补齐事实后才能判断。",
            status="needs_evidence",
        )
    if order.product_type == "preorder":
        return record(
            state, "evaluate_policy", "R001 不适用于预售商品。", status="ineligible"
        )
    if order.shipment_status != "not_shipped" or order.paid_hours <= RULE.minimum_paid_hours:
        return record(
            state, "evaluate_policy", "订单未满足 R001 的退款条件。", status="ineligible"
        )
    quote = RefundQuote(
        run_id=state["run_id"],
        subject_id=state["subject_id"],
        order_id=order.order_id,
        amount_cents=order.amount_cents,
        order_version=order.version,
        rule_version=RULE.version,
        token=token_urlsafe(24),
    )
    return record(
        state,
        "evaluate_policy",
        "订单满足 R001。请确认退款方案，确认前退款写入数为 0。",
        status="awaiting_confirmation",
        quote=quote.model_dump(),
    )


def await_confirmation(state: WorkflowState) -> dict:
    quote = RefundQuote.model_validate(state["quote"])
    payload = interrupt({
        "kind": "confirmation",
        "order_id": quote.order_id,
        "amount_cents": quote.amount_cents,
        "order_version": quote.order_version,
        "rule_version": quote.rule_version,
    })
    confirmation = Confirmation.model_validate(payload)
    if not token_matches(quote.token, confirmation.confirmation_token):
        raise ValueError("Confirmation must match the current quote.")
    status: RunStatus = "processing" if confirmation.approved else "rejected"
    message = "已确认当前退款方案。" if confirmation.approved else "已拒绝退款方案。"
    return record(
        state, "await_confirmation", message, status=status, confirmation=confirmation.model_dump()
    )


def approved_quote(state: WorkflowState) -> RefundQuote | None:
    """Recheck the persisted decision against current server-owned facts."""
    quote = RefundQuote.model_validate(state["quote"])
    confirmation = Confirmation.model_validate(state["confirmation"])
    order = read_order_snapshot(state["subject_id"], state["scenario"])
    if (
        confirmation.approved
        and token_matches(quote.token, confirmation.confirmation_token)
        and state["intent"] == "refund"
        and quote.run_id == state["run_id"]
        and quote.subject_id == state["subject_id"]
        and quote.rule_version == RULE.version
        and order is not None
        and quote.order_id == order.order_id
        and quote.order_version == order.version
        and quote.amount_cents == order.amount_cents
        and order.product_type == "standard"
        and order.paid_hours is not None
        and order.paid_hours > RULE.minimum_paid_hours
        and order.shipment_status == "not_shipped"
    ):
        return quote
    return None


def await_reconciliation(state: WorkflowState) -> dict:
    trigger = interrupt({"kind": "reconciliation", "operation_id": state["operation_id"]})
    if trigger != "reconcile":
        raise ValueError("Only the reconciliation action can resume this node.")
    return {}


def build_workflow(checkpointer: SqliteSaver, ledger: RefundLedger):
    def prepare_operation(state: WorkflowState) -> dict:
        quote = approved_quote(state)
        if quote is None:
            return record(
                state,
                "prepare_operation",
                "订单、规则版本或确认信息已经变化，请重新核对。",
                status="needs_evidence",
            )
        operation_id = ledger.prepare(
            quote.run_id,
            quote.order_id,
            quote.amount_cents,
            order_version=quote.order_version,
            rule_version=quote.rule_version,
        )
        return record(
            state, "prepare_operation", "已持久化退款操作与幂等键。", operation_id=operation_id
        )

    def submit_refund(state: WorkflowState) -> dict:
        operation_id = state["operation_id"]
        # A crash may occur after the provider records the effect but before
        # this node saves its checkpoint. Consult the ledger before any replay.
        if ledger.reconcile(operation_id) == "settled":
            return record(state, "submit_refund", "权威记录已有退款结果，跳过重复提交。")
        if approved_quote(state) is None:
            return record(
                state,
                "submit_refund",
                "当前订单、规则或确认信息已变化，退款未提交。",
                status="needs_evidence",
            )
        result = ledger.submit(operation_id, simulate_timeout=state["scenario"] == "response_timeout")
        if result == "unknown":
            return record(
                state,
                "submit_refund",
                "退款提交响应超时。请查询原操作的权威结果。",
                status="pending_reconciliation",
            )
        return record(state, "submit_refund", "模拟退款服务已响应，正在核对实际结果。")

    def reconcile_refund(state: WorkflowState) -> dict:
        result = ledger.reconcile(state["operation_id"])
        message = (
            "权威退款记录已核实，退款完成。"
            if result == "settled"
            else "权威记录确认该操作未入账。"
        )
        evidence = Evidence(source="模拟退款账本", detail=message)
        return record(
            state,
            "reconcile_refund",
            message,
            status=result,
            evidence=[*state["evidence"], evidence.model_dump()],
        )

    graph = StateGraph(WorkflowState)
    graph.add_node("classify_intent", classify)
    graph.add_node("clarify", clarify)
    graph.add_node("read_order", read_order)
    graph.add_node("retrieve_policy", retrieve_policy)
    graph.add_node("evaluate_policy", evaluate_policy)
    graph.add_node("await_confirmation", await_confirmation)
    graph.add_node("prepare_operation", prepare_operation)
    graph.add_node("submit_refund", submit_refund)
    graph.add_node("await_reconciliation", await_reconciliation)
    graph.add_node("reconcile_refund", reconcile_refund)

    graph.add_edge(START, "classify_intent")
    graph.add_conditional_edges(
        "classify_intent",
        lambda state: "clarify" if state["intent"] == "clarify" else "read_order",
        ["clarify", "read_order"],
    )
    graph.add_edge("clarify", END)
    graph.add_conditional_edges(
        "read_order",
        lambda state: "retrieve_policy" if state["status"] == "processing" else END,
        ["retrieve_policy", END],
    )
    graph.add_edge("retrieve_policy", "evaluate_policy")
    graph.add_conditional_edges(
        "evaluate_policy",
        lambda state: "await_confirmation" if state["status"] == "awaiting_confirmation" else END,
        ["await_confirmation", END],
    )
    graph.add_conditional_edges(
        "await_confirmation",
        lambda state: "prepare_operation" if state["status"] == "processing" else END,
        ["prepare_operation", END],
    )
    graph.add_conditional_edges(
        "prepare_operation",
        lambda state: "submit_refund" if state["status"] == "processing" else END,
        ["submit_refund", END],
    )
    graph.add_conditional_edges(
        "submit_refund",
        lambda state: {
            "processing": "reconcile_refund",
            "pending_reconciliation": "await_reconciliation",
        }.get(state["status"], END),
        ["reconcile_refund", "await_reconciliation", END],
    )
    graph.add_edge("await_reconciliation", "reconcile_refund")
    graph.add_edge("reconcile_refund", END)
    return graph.compile(checkpointer=checkpointer)
