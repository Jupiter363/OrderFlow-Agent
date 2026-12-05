from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints


Scenario = Literal[
    "eligible",
    "response_timeout",
    "missing_evidence",
    "permission_denied",
    "threshold_boundary",
    "preorder",
]
Intent = Literal["refund", "order_status", "clarify"]
IntentSource = Literal["offline", "model", "offline_fallback"]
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
    "needs_clarification",
    "confirmed_not_committed",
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
    shipment_status: Literal["not_shipped", "shipped"] | None
    version: str


class RefundPolicy(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: str
    minimum_paid_hours: int = Field(ge=0)
    description: str


class RefundQuote(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_id: str
    subject_id: str
    action: Literal["refund"] = "refund"
    order_id: str
    amount_cents: int = Field(gt=0)
    order_version: str
    rule_version: str
    token: str


class Evidence(BaseModel):
    source: str
    detail: str


class RunEvent(BaseModel):
    node: str
    message: str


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
    evidence: list[Evidence] = Field(default_factory=list)
    events: list[RunEvent] = Field(default_factory=list)
    confirmation_token: str | None = None
    operation_id: str | None = None
    refund_count: int
