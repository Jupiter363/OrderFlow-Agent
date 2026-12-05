from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
import re
from secrets import compare_digest, token_urlsafe
from typing import Any, Literal, NotRequired, TypedDict
from unicodedata import normalize

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .core_tools import (
    BUYER_ID,
    CAPABILITY_TOOLS,
    ORDER_ID,
    READ_TOOLS,
    RULE,
    FixtureReadTools,
    ToolAccessDenied,
)
from .intent import IntentDecision, classify_intent
from .ledger import RefundLedger
from .models import (
    Confirmation,
    ContextLogisticsObservation,
    ContextPacket,
    Evidence,
    Intent,
    IntentRoute,
    IntentSource,
    OrderSnapshot,
    ReadTool,
    RefundPolicy,
    RefundQuote,
    RunEvent,
    RunStatus,
    Scenario,
)


APPROVAL_TTL = timedelta(minutes=15)
EXPLICIT_ORDER_ID = re.compile(r"(?<![A-Z0-9_-])ORD-[A-Z0-9][A-Z0-9_-]*")
INTENT_LABELS: dict[Intent, str] = {
    "refund": "退款申请",
    "order_status": "查询订单",
    "tracking": "物流跟踪",
    "refund_status": "查询退款进度",
    "return_policy": "查询退货规则",
    "exchange_policy": "查询换货规则",
    "invoice": "查询发票",
    "delivery_change": "查询改址条件",
    "cancel_order": "查询取消订单条件",
    "after_sales_ticket": "查询售后工单",
    "clarify": "需要澄清",
}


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
    order: NotRequired[dict | None]
    capability_result: NotRequired[dict]
    read_tools: NotRequired[list[ReadTool]]
    evidence_conflict: NotRequired[bool]
    logistics_observations: NotRequired[list[dict]]
    context_packet: NotRequired[dict]
    policy_version: NotRequired[str]
    responsibility: NotRequired[Literal["merchant"]]
    policy: NotRequired[dict]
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


def tools_for(state: WorkflowState) -> FixtureReadTools:
    return FixtureReadTools(state["subject_id"], state["scenario"], state["intent"])


def read_order_snapshot(subject_id: str, scenario: Scenario) -> OrderSnapshot | None:
    """Read and merge authoritative observations for a scoped fixture."""
    tools = FixtureReadTools(subject_id, scenario, "order_status")
    try:
        order = tools.read_order()
        observations = tools.read_logistics()
    except ToolAccessDenied:
        return None
    statuses = {item.shipment_status for item in observations if item.shipment_status}
    if len(statuses) == 1:
        return order.model_copy(update={"shipment_status": next(iter(statuses))})
    return order


def record(
    state: WorkflowState,
    node: str,
    message: str,
    *,
    routing: IntentRoute | None = None,
    **updates: Any,
) -> dict:
    event = RunEvent(node=node, message=message, routing=routing)
    return {
        **updates,
        "message": message,
        "events": [*state["events"], event.model_dump(exclude_none=True)],
    }


def next_intent_node(intent: Intent) -> Literal["clarify", "plan_evidence"]:
    return "clarify" if intent == "clarify" else "plan_evidence"


def classify(
    state: WorkflowState, *, intent_classifier: Callable[[str], IntentDecision] = classify_intent
) -> dict:
    decision = intent_classifier(state["request"])
    source = "模型" if decision.source == "model" else "离线分类器"
    label = INTENT_LABELS[decision.intent]
    reasons = {
        "refund": "进入退款查证，读取订单、物流、退款历史和当前规则。",
        "order_status": "进入只读查单，只计划读取订单和物流。",
        "clarify": "当前请求未选定任务，先澄清，暂不读取业务工具。",
    }
    routing = IntentRoute(
        intent=decision.intent,
        source=decision.source,
        next_node=next_intent_node(decision.intent),
        reason=reasons.get(decision.intent, f"先核对订单权限，再调用{label}的只读工具。"),
    )
    return record(
        state,
        "classify_intent",
        f"由{source}判定请求意图为{label}。",
        routing=routing,
        intent=decision.intent,
        intent_source=decision.source,
    )


def plan_evidence(state: WorkflowState) -> dict:
    intent = state["intent"]
    selected = READ_TOOLS[intent]
    if intent == "refund":
        message = "查询计划包含订单、物流、历史退款和版本化规则。"
    elif intent == "order_status":
        message = "查询计划包含订单和物流。"
    else:
        logistics = "、物流" if "read_logistics" in selected else ""
        message = f"查询计划包含订单{logistics}和{INTENT_LABELS[intent]}所需证据。"
    return record(state, "plan_evidence", message, read_tools=list(selected))


def clarify(state: WorkflowState) -> dict:
    return record(
        state, "clarify", "还不能确定要先处理哪一项。请选一个目标，例如查物流、查退款进度或查发票。", status="needs_clarification"
    )


def read_order(state: WorkflowState) -> dict:
    supplied_ids = set(EXPLICIT_ORDER_ID.findall(normalize("NFKC", state["request"]).upper()))
    if supplied_ids - {ORDER_ID}:
        return record(
            state,
            "read_order",
            "当前练习仅能读取会话绑定的订单。请核对请求中的订单编号。",
            status="permission_denied",
        )
    tools = tools_for(state)
    try:
        order = tools.read_order()
        observations = tools.read_logistics() if "read_logistics" in READ_TOOLS[state["intent"]] else []
    except ToolAccessDenied:
        return record(
            state, "read_order", "当前演示身份没有这笔订单的读取权限。", status="permission_denied"
        )
    logistics = [
        ContextLogisticsObservation(
            evidence_id=f"logistics:{item.version}",
            source=item.source,
            version=item.version,
            shipment_status=item.shipment_status,
        )
        for item in observations
    ]
    observed_statuses = {item.shipment_status for item in logistics if item.shipment_status}
    conflict = len(observed_statuses) > 1
    if len(observed_statuses) == 1:
        order = order.model_copy(update={"shipment_status": next(iter(observed_statuses))})
    shipment_label = {"not_shipped": "尚未发货", "shipped": "已发货", None: "缺少发货记录"}
    product_label = {"standard": "普通商品", "preorder": "预售商品", None: "商品类型未知"}
    paid_label = (
        "缺少支付时间" if order.paid_hours is None else f"已支付 {order.paid_hours} 小时"
    )
    evidence = [
        Evidence(
            source="订单快照",
            detail=f"{order.order_id}，{product_label[order.product_type]}，{paid_label}。",
            id=f"order:{order.version}",
            kind="order",
            version=order.version,
            order_id=order.order_id,
        ),
        *(
            Evidence(
                source=item.source,
                detail=f"{shipment_label[item.shipment_status]}。",
                id=item.evidence_id,
                kind="logistics",
                version=item.version,
                order_id=order.order_id,
            )
            for item in logistics
        ),
    ]
    message = "已读取订单。"
    status: RunStatus = "processing"
    if state["intent"] == "order_status":
        status = "needs_evidence" if conflict else "order_status"
        message = (
            "物流来源互相冲突，暂时无法确认发货状态。"
            if conflict else f"已查询订单，{shipment_label[order.shipment_status]}。"
        )
    return record(
        state,
        "read_order",
        message,
        status=status,
        order=order.model_dump(),
        evidence_conflict=conflict,
        logistics_observations=[item.model_dump() for item in logistics],
        evidence=[item.model_dump() for item in evidence],
    )


def next_after_order(state: WorkflowState) -> str:
    if state["status"] != "processing":
        return END
    if state["intent"] == "refund":
        return "read_refund_history"
    return CAPABILITY_TOOLS[state["intent"]]


def read_capability(state: WorkflowState, *, node: ReadTool) -> dict:
    order = OrderSnapshot.model_validate(state["order"])
    try:
        result = tools_for(state).read_capability(order)
    except ToolAccessDenied:
        return record(
            state,
            node,
            "当前演示身份没有这笔订单的查询权限。",
            status="permission_denied",
            order=None,
            evidence=[],
        )
    if result.tool != node:
        raise RuntimeError("The tool result did not match the selected capability.")
    evidence = Evidence(
        source=result.source,
        detail=result.summary,
        id=f"capability:{result.tool}:{result.version}",
        kind="capability",
        version=result.version,
        order_id=order.order_id,
    )
    return record(
        state,
        node,
        result.summary,
        status="information_ready",
        capability_result=result.model_dump(mode="json"),
        evidence=[*state["evidence"], evidence.model_dump()],
    )


def read_refund_history(state: WorkflowState) -> dict:
    receipt = tools_for(state).read_refund_history()
    if receipt is None:
        return record(state, "read_refund_history", "权威退款历史中没有已完成的退款。")
    evidence = Evidence(
        source="支付服务退款历史",
        detail=f"已入账凭证 {receipt.receipt_id}，金额 {receipt.amount_cents / 100:.2f} 元。",
        id=f"refund_history:{receipt.receipt_id}",
        kind="refund_history",
        version=receipt.version,
        order_id=state["order"]["order_id"],
    )
    return record(
        state,
        "read_refund_history",
        "支付服务已有退款凭证，本次操作结束。",
        status="already_refunded",
        evidence=[*state["evidence"], evidence.model_dump()],
    )


def retrieve_policy(state: WorkflowState) -> dict:
    policy = tools_for(state).lookup_refund_policy()
    evidence = Evidence(
        source=policy.version,
        detail=policy.description,
        id=f"rule:{policy.version}",
        kind="rule",
        version=policy.version,
    )
    return record(
        state,
        "retrieve_policy",
        f"已查到当前教学规则 {policy.version}，等待核对适用条件。",
        policy_version=policy.version,
        policy=policy.model_dump(),
        evidence=[*state["evidence"], evidence.model_dump()],
    )


def evidence_ids(state: WorkflowState) -> list[str]:
    return [item["id"] for item in state["evidence"] if item.get("id")]


def assemble_context(state: WorkflowState) -> dict:
    """Normalize scoped tool results into the rule verifier's input."""
    saved_observations = state.get("logistics_observations")
    if saved_observations is None:
        # A resumed legacy run may have reached the graph without typed observations.
        return record(state, "assemble_context", "此任务沿用旧版检查点保存的证据。")
    logistics = [ContextLogisticsObservation.model_validate(item) for item in saved_observations]
    statuses = {item.shipment_status for item in logistics if item.shipment_status is not None}
    if len(statuses) == 1:
        logistics_state: Literal["confirmed", "missing", "conflicting"] = "confirmed"
        shipment_status = next(iter(statuses))
    else:
        logistics_state = "conflicting" if statuses else "missing"
        shipment_status = None

    order = OrderSnapshot.model_validate(state["order"]).model_copy(
        update={"shipment_status": shipment_status}
    )
    policy = RefundPolicy.model_validate(state["policy"])
    packet = ContextPacket(
        order=order,
        policy=policy,
        logistics_state=logistics_state,
        logistics_observations=logistics,
        evidence_ids=evidence_ids(state),
    )
    descriptions = {
        "confirmed": "物流来源一致",
        "missing": "缺少有效物流状态",
        "conflicting": "物流来源互相冲突",
    }
    return record(
        state,
        "assemble_context",
        f"已为退款核验整理订单、规则和证据引用。{descriptions[packet.logistics_state]}。",
        context_packet=packet.model_dump(),
    )


def evaluate_policy(state: WorkflowState) -> dict:
    if state.get("context_packet") is not None:
        packet = ContextPacket.model_validate(state["context_packet"])
        order, policy = packet.order, packet.policy
        conflicting = packet.logistics_state == "conflicting"
        missing_logistics = packet.logistics_state == "missing"
        references = packet.evidence_ids
    else:
        # Older checkpoints can already have a pending evaluate_policy node.
        order = OrderSnapshot.model_validate(state["order"])
        policy = RefundPolicy.model_validate(state["policy"]) if state.get("policy") else RULE
        conflicting = state.get("evidence_conflict", False)
        missing_logistics = order.shipment_status is None
        references = evidence_ids(state)
    if conflicting:
        return record(
            state,
            "evaluate_policy",
            "仓库与承运商的发货状态冲突，请先补充可核实的物流证据。",
            status="needs_evidence",
        )
    if (
        missing_logistics
        or order.product_type is None
        or order.paid_hours is None
        or order.shipment_status is None
    ):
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
    if order.shipment_status == "shipped":
        return record(
            state, "evaluate_policy", "已有发货证据，订单不满足 R001。", status="ineligible"
        )
    if order.paid_hours <= policy.minimum_paid_hours:
        return record(
            state, "evaluate_policy", "订单未满足 R001 的退款条件。", status="ineligible"
        )
    quote = RefundQuote(
        run_id=state["run_id"],
        subject_id=state["subject_id"],
        order_id=order.order_id,
        amount_cents=order.amount_cents,
        order_version=order.version,
        rule_version=policy.version,
        expires_at=datetime.now(UTC) + APPROVAL_TTL,
        evidence_ids=references,
        token=token_urlsafe(24),
    )
    return record(
        state,
        "evaluate_policy",
        "符合 R001，责任方为商家。请确认退款方案，确认前退款写入数为 0。",
        status="awaiting_confirmation",
        responsibility="merchant",
        quote=quote.model_dump(mode="json"),
    )


def await_confirmation(state: WorkflowState) -> dict:
    quote = RefundQuote.model_validate(state["quote"])
    payload = interrupt({
        "kind": "confirmation",
        "order_id": quote.order_id,
        "amount_cents": quote.amount_cents,
        "order_version": quote.order_version,
        "rule_version": quote.rule_version,
        "expires_at": quote.expires_at.isoformat() if quote.expires_at else None,
    })
    confirmation = Confirmation.model_validate(payload)
    if not token_matches(quote.token, confirmation.confirmation_token):
        raise ValueError("Confirmation must match the current quote.")
    if confirmation.approved and quote_expired(quote, state["scenario"]):
        return record(
            state,
            "await_confirmation",
            "退款方案已过确认期限。请重新启动练习生成新方案。",
            status="approval_expired",
            confirmation=confirmation.model_dump(),
        )
    status: RunStatus = "processing" if confirmation.approved else "rejected"
    message = "已确认当前退款方案。" if confirmation.approved else "已拒绝退款方案。"
    return record(
        state, "await_confirmation", message, status=status, confirmation=confirmation.model_dump()
    )


def quote_expired(quote: RefundQuote, scenario: Scenario) -> bool:
    expires_at = quote.expires_at
    if expires_at is None:
        # Older local checkpoints did not put a deadline on the quote.
        return False
    now = expires_at if scenario == "expired_approval" else datetime.now(UTC)
    return now >= expires_at


def approved_quote(state: WorkflowState) -> RefundQuote | None:
    """Recheck the persisted decision against current server-owned facts."""
    quote = RefundQuote.model_validate(state["quote"])
    confirmation = Confirmation.model_validate(state["confirmation"])
    order = read_order_snapshot(state["subject_id"], state["scenario"])
    context = state.get("context_packet")
    packet_matches = context is None or quote.evidence_ids == context["evidence_ids"]
    if (
        confirmation.approved
        and token_matches(quote.token, confirmation.confirmation_token)
        and not quote_expired(quote, state["scenario"])
        and state["intent"] == "refund"
        and quote.run_id == state["run_id"]
        and quote.subject_id == state["subject_id"]
        and quote.rule_version == RULE.version
        and packet_matches
        and (not quote.evidence_ids or quote.evidence_ids == evidence_ids(state))
        and order is not None
        and quote.order_id == order.order_id
        and quote.order_version == order.version
        and quote.amount_cents == order.amount_cents
        and order.product_type == "standard"
        and order.paid_hours is not None
        and order.paid_hours > RULE.minimum_paid_hours
        and order.shipment_status == "not_shipped"
        and tools_for(state).read_refund_history() is None
    ):
        return quote
    return None


def await_reconciliation(state: WorkflowState) -> dict:
    trigger = interrupt({"kind": "reconciliation", "operation_id": state["operation_id"]})
    if trigger != "reconcile":
        raise ValueError("Only the reconciliation action can resume this node.")
    return {}


def build_workflow(
    checkpointer: BaseCheckpointSaver,
    ledger: RefundLedger,
    *,
    intent_classifier: Callable[[str], IntentDecision] = classify_intent,
):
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
            state,
            "prepare_operation",
            "已复核确认范围、证据和规则版本，并持久化退款操作与幂等键。",
            operation_id=operation_id,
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
        result = ledger.submit(
            operation_id,
            simulate_timeout=state["scenario"] == "response_timeout",
            simulate_uncommitted=state["scenario"] == "response_timeout_uncommitted",
        )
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
        evidence = Evidence(
            source="模拟退款账本",
            detail=message,
            id=f"refund_ledger:{state['operation_id']}",
            kind="refund_ledger",
            version="ledger@1",
            order_id=state["order"]["order_id"],
        )
        return record(
            state,
            "reconcile_refund",
            message,
            status=result,
            evidence=[*state["evidence"], evidence.model_dump()],
        )

    graph = StateGraph(WorkflowState)
    graph.add_node("classify_intent", partial(classify, intent_classifier=intent_classifier))
    graph.add_node("clarify", clarify)
    graph.add_node("plan_evidence", plan_evidence)
    graph.add_node("read_order", read_order)
    capability_nodes = list(dict.fromkeys(CAPABILITY_TOOLS.values()))
    for node in capability_nodes:
        graph.add_node(node, partial(read_capability, node=node))
        graph.add_edge(node, END)
    graph.add_node("read_refund_history", read_refund_history)
    graph.add_node("retrieve_policy", retrieve_policy)
    graph.add_node("assemble_context", assemble_context)
    graph.add_node("evaluate_policy", evaluate_policy)
    graph.add_node("await_confirmation", await_confirmation)
    graph.add_node("prepare_operation", prepare_operation)
    graph.add_node("submit_refund", submit_refund)
    graph.add_node("await_reconciliation", await_reconciliation)
    graph.add_node("reconcile_refund", reconcile_refund)

    graph.add_edge(START, "classify_intent")
    graph.add_conditional_edges(
        "classify_intent",
        lambda state: next_intent_node(state["intent"]),
        ["clarify", "plan_evidence"],
    )
    graph.add_edge("clarify", END)
    graph.add_edge("plan_evidence", "read_order")
    graph.add_conditional_edges(
        "read_order",
        next_after_order,
        ["read_refund_history", *capability_nodes, END],
    )
    graph.add_conditional_edges(
        "read_refund_history",
        lambda state: "retrieve_policy" if state["status"] == "processing" else END,
        ["retrieve_policy", END],
    )
    graph.add_edge("retrieve_policy", "assemble_context")
    graph.add_edge("assemble_context", "evaluate_policy")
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
