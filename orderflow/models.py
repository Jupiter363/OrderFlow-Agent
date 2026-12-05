from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints


Scenario = Literal[
    "eligible",
    "response_timeout",
    "missing_evidence",
    "permission_denied",
    "threshold_boundary",
    "preorder",
    "shipped",
    "already_refunded",
    "conflict_evidence",
    "expired_approval",
    "response_timeout_uncommitted",
]
Intent = Literal[
    "refund",
    "order_status",
    "clarify",
    "tracking",
    "refund_status",
    "return_policy",
    "exchange_policy",
    "invoice",
    "delivery_change",
    "cancel_order",
    "after_sales_ticket",
]
IntentSource = Literal["offline", "model", "offline_fallback"]
ReadTool = Literal[
    "read_order",
    "read_logistics",
    "read_refund_history",
    "lookup_refund_policy",
    "read_tracking",
    "read_refund_progress",
    "lookup_return_policy",
    "lookup_exchange_policy",
    "read_invoice_status",
    "lookup_delivery_change_policy",
    "lookup_cancellation_policy",
    "read_after_sales_ticket",
]
ShipmentStatus = Literal["not_shipped", "shipped"]
RunStatus = Literal[
    "processing",
    "awaiting_confirmation",
    "pending_reconciliation",
    "needs_evidence",
    "permission_denied",
    "ineligible",
    "rejected",
    "settled",
    "order_status",
    "information_ready",
    "needs_clarification",
    "confirmed_not_committed",
    "already_refunded",
    "approval_expired",
]

DEFAULT_REQUEST = "请帮我看看这笔订单能不能退款"


class StartRun(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scenario: Scenario = "eligible"
    request: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)
    ] = DEFAULT_REQUEST


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    confirmation_token: str = Field(min_length=1, max_length=128)
    approved: StrictBool


class OrderSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    order_id: str
    amount_cents: int = Field(gt=0)
    paid_hours: int | None = Field(ge=0)
    product_type: Literal["standard", "preorder"] | None
    shipment_status: ShipmentStatus | None
    version: str


class RefundPolicy(BaseModel):
    model_config = ConfigDict(frozen=True)

    policy_id: str
    rule_id: str
    revision: int = Field(gt=0)
    version: str
    minimum_paid_hours: int = Field(ge=0)
    description: str


class QuoteView(BaseModel):
    model_config = ConfigDict(frozen=True)

    action: Literal["refund"] = "refund"
    order_id: str
    amount_cents: int = Field(gt=0)
    order_version: str
    rule_version: str
    expires_at: datetime | None = None
    evidence_ids: list[str] = Field(default_factory=list)


class RefundQuote(QuoteView):
    run_id: str
    subject_id: str
    token: str


class Evidence(BaseModel):
    source: str
    detail: str
    id: str | None = None
    kind: Literal["order", "logistics", "rule", "refund_history", "refund_ledger", "capability"] | None = None
    version: str | None = None
    order_id: str | None = None


class CapabilityFact(BaseModel):
    model_config = ConfigDict(frozen=True)

    label: str
    value: str


class CapabilityResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    tool: ReadTool
    summary: str
    facts: list[CapabilityFact]
    source: str
    version: str


class ContextLogisticsObservation(BaseModel):
    model_config = ConfigDict(frozen=True)

    evidence_id: str
    source: str
    version: str
    shipment_status: ShipmentStatus | None


class ContextPacket(BaseModel):
    model_config = ConfigDict(frozen=True)

    purpose: Literal["refund_eligibility"] = "refund_eligibility"
    order: OrderSnapshot
    policy: RefundPolicy
    logistics_state: Literal["confirmed", "missing", "conflicting"]
    logistics_observations: list[ContextLogisticsObservation]
    evidence_ids: list[str]


class IntentRoute(BaseModel):
    model_config = ConfigDict(frozen=True)

    input: Literal["request_text"] = "request_text"
    intent: Intent
    source: IntentSource
    next_node: Literal["clarify", "plan_evidence"]
    reason: str


class RunEvent(BaseModel):
    node: str
    message: str
    routing: IntentRoute | None = None


class RunView(BaseModel):
    run_id: str
    scenario: Scenario
    request: str
    status: RunStatus
    message: str
    intent: Intent | None = None
    intent_source: IntentSource | None = None
    order: OrderSnapshot | None = None
    policy_version: str | None = None
    responsibility: Literal["merchant"] | None = None
    policy: RefundPolicy | None = None
    context_packet: ContextPacket | None = None
    capability_result: CapabilityResult | None = None
    evidence: list[Evidence] = Field(default_factory=list)
    events: list[RunEvent] = Field(default_factory=list)
    read_tools: list[ReadTool] = Field(default_factory=list)
    quote: QuoteView | None = None
    confirmation_token: str | None = None
    operation_id: str | None = None
    refund_count: int
