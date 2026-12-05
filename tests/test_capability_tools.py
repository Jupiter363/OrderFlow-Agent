import pytest

from orderflow.core_tools import (
    BUYER_ID,
    CAPABILITY_TOOLS,
    LOGISTICS_CAPABILITIES,
    ORDER_ID,
    READ_TOOLS,
    FixtureReadTools,
    ToolAccessDenied,
)
from orderflow.models import CapabilityResult


def checked_order(tools):
    order = tools.read_order()
    if "read_logistics" in READ_TOOLS[tools.intent]:
        observed = {entry.shipment_status for entry in tools.read_logistics() if entry.shipment_status}
        if len(observed) == 1:
            order = order.model_copy(update={"shipment_status": next(iter(observed))})
    return order


@pytest.mark.parametrize(("intent", "tool"), CAPABILITY_TOOLS.items())
def test_capability_is_bound_to_intent_and_fixture_order(intent, tool):
    gateway = FixtureReadTools(BUYER_ID, "eligible", intent)
    order = checked_order(gateway)
    result = gateway.read_capability(order)

    assert order.order_id == ORDER_ID
    assert isinstance(result, CapabilityResult)
    assert result.tool == tool
    assert result.summary and result.source and result.version
    assert all(fact.label and fact.value for fact in result.facts)
    if intent in LOGISTICS_CAPABILITIES:
        assert READ_TOOLS[intent] == ("read_order", "read_logistics", tool)
    else:
        assert READ_TOOLS[intent] == ("read_order", tool)
        with pytest.raises(ToolAccessDenied):
            gateway.read_logistics()


@pytest.mark.parametrize(
    "changes",
    [
        {"order_id": "ORDER-OUTSIDE-SCOPE"},
        {"version": "stale-order@1"},
        {"amount_cents": 1},
        {"shipment_status": "shipped"},
    ],
)
def test_capability_rejects_order_outside_verified_facts(changes):
    gateway = FixtureReadTools(BUYER_ID, "eligible", "delivery_change")
    order = checked_order(gateway)
    with pytest.raises(ToolAccessDenied):
        gateway.read_capability(order.model_copy(update=changes))


def test_capability_does_its_own_buyer_and_intent_check():
    allowed_order = FixtureReadTools(BUYER_ID, "eligible", "invoice").read_order()
    with pytest.raises(ToolAccessDenied):
        FixtureReadTools("demo-other-buyer", "eligible", "invoice").read_capability(allowed_order)
    with pytest.raises(ToolAccessDenied):
        FixtureReadTools(BUYER_ID, "eligible", "refund").read_capability(allowed_order)


@pytest.mark.parametrize("scenario", ["missing_evidence", "conflict_evidence"])
def test_shipping_sensitive_capabilities_require_verified_status(scenario):
    for intent in LOGISTICS_CAPABILITIES:
        gateway = FixtureReadTools(BUYER_ID, scenario, intent)
        order = checked_order(gateway)
        assert order.shipment_status is None
        facts = {item.label: item.value for item in gateway.read_capability(order).facts}
        if intent == "tracking":
            assert facts["物流状态"] == "待核对"
            assert "模拟运单" not in facts
        else:
            assert facts["建议下一步"] == "先核对物流状态"
        with pytest.raises(ToolAccessDenied):
            gateway.read_capability(order.model_copy(update={"shipment_status": "not_shipped"}))


def test_refund_progress_reads_historical_receipt_only_for_matching_fixture():
    eligible = FixtureReadTools(BUYER_ID, "eligible", "refund_status")
    refunded = FixtureReadTools(BUYER_ID, "already_refunded", "refund_status")
    pending_result = eligible.read_capability(eligible.read_order())
    past_result = refunded.read_capability(refunded.read_order())
    assert not any(fact.label == "历史凭证" for fact in pending_result.facts)
    assert any(fact.label == "历史凭证" for fact in past_result.facts)
