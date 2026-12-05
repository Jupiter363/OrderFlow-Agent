"""Scoped read-only tools for the local teaching environment."""

from pydantic import BaseModel, ConfigDict

from .models import Intent, OrderSnapshot, ReadTool, RefundPolicy, Scenario, ShipmentStatus


ORDER_ID = "ORD-A1B2C3D4"
BUYER_ID = "demo-buyer"
RULE = RefundPolicy(
    policy_id="refund-cn",
    rule_id="R001",
    revision=18,
    version="refund-cn@18#R001",
    minimum_paid_hours=48,
    description="普通商品支付超过 48 小时且尚未发货，可申请全额退款。",
)
READ_TOOLS: dict[Intent, tuple[ReadTool, ...]] = {
    "refund": ("read_order", "read_logistics", "read_refund_history", "lookup_refund_policy"),
    "order_status": ("read_order", "read_logistics"),
    "clarify": (),
}


class LogisticsObservation(BaseModel):
    model_config = ConfigDict(frozen=True)

    source: str
    version: str
    shipment_status: ShipmentStatus | None


class RefundReceipt(BaseModel):
    model_config = ConfigDict(frozen=True)

    receipt_id: str
    version: str
    amount_cents: int


class ToolAccessDenied(PermissionError):
    """The run's intent or order scope does not permit the read."""


class FixtureReadTools:
    """Tool gateways independently check a server-selected intent and buyer scope."""

    def __init__(self, subject_id: str, scenario: Scenario, intent: Intent):
        self.subject_id = subject_id
        self.scenario = scenario
        self.intent = intent

    def _require(self, tool: ReadTool) -> None:
        if tool not in READ_TOOLS[self.intent] or self.subject_id != BUYER_ID:
            raise ToolAccessDenied(tool)

    def read_order(self) -> OrderSnapshot:
        self._require("read_order")
        version = (
            "order@1" if self.scenario in ("eligible", "response_timeout")
            else f"{self.scenario}@1"
        )
        return OrderSnapshot(
            order_id=ORDER_ID,
            amount_cents=12900,
            paid_hours=48 if self.scenario == "threshold_boundary" else 72,
            product_type="preorder" if self.scenario == "preorder" else "standard",
            shipment_status=None,
            version=version,
        )

    def read_logistics(self) -> list[LogisticsObservation]:
        self._require("read_logistics")
        if self.scenario == "conflict_evidence":
            return [
                LogisticsObservation(
                    source="仓库出库快照", version="warehouse@1", shipment_status="not_shipped"
                ),
                LogisticsObservation(
                    source="承运商揽收快照", version="carrier@1", shipment_status="shipped"
                ),
            ]
        status: ShipmentStatus | None = "not_shipped"
        if self.scenario == "missing_evidence":
            status = None
        elif self.scenario == "shipped":
            status = "shipped"
        return [LogisticsObservation(source="物流快照", version="logistics@1", shipment_status=status)]

    def read_refund_history(self) -> RefundReceipt | None:
        self._require("read_refund_history")
        if self.scenario == "already_refunded":
            # This receipt is initial fixture data from the simulated payment
            # service. It is separate from effects caused by the current run.
            return RefundReceipt(receipt_id="RF-DEMO-HISTORICAL", version="provider@1", amount_cents=12900)
        return None

    def lookup_refund_policy(self) -> RefundPolicy:
        self._require("lookup_refund_policy")
        return RULE
