from copy import deepcopy
from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from orderflow.core_tools import ORDER_ID, RULE
from orderflow.intent import IntentDecision, offline_intent
from orderflow.ledger import RefundLedger
from orderflow.models import DEFAULT_REQUEST, ContextPacket, RunView
from orderflow.workflow import assemble_context, build_workflow, evaluate_policy, initial_state


@pytest.fixture
def start_workflow(tmp_path):
    ledger = RefundLedger(tmp_path / "refunds.sqlite3")
    classifier_inputs: list[str] = []

    def classify_request(request: str) -> IntentDecision:
        classifier_inputs.append(request)
        return IntentDecision(intent=offline_intent(request), source="offline")

    graph = build_workflow(InMemorySaver(), ledger, intent_classifier=classify_request)

    def start(scenario="eligible", request=DEFAULT_REQUEST):
        run_id = str(uuid4())
        config = {"configurable": {"thread_id": run_id}}
        graph.invoke(initial_state(run_id, scenario, request), config)
        snapshot = graph.get_state(config)
        view = RunView.model_validate({**snapshot.values, "refund_count": ledger.count(run_id)})
        return view, snapshot.values, classifier_inputs

    return start


def test_refund_routes_then_assembles_packet_for_quote(start_workflow):
    view, _, classifier_inputs = start_workflow()
    assert classifier_inputs == [DEFAULT_REQUEST]
    first = view.events[0]
    assert first.node == "classify_intent"
    assert first.routing is not None
    assert first.routing.input == "request_text"
    assert first.routing.intent == view.intent == "refund"
    assert first.routing.next_node == "plan_evidence"
    assert first.routing.source == view.intent_source == "offline"

    nodes = [event.node for event in view.events]
    assert nodes.index("retrieve_policy") < nodes.index("assemble_context") < nodes.index("evaluate_policy")
    packet = view.context_packet
    quote = view.quote
    assert packet is not None and quote is not None
    assert packet.purpose == "refund_eligibility"
    assert packet.order.order_id == quote.order_id == ORDER_ID
    assert packet.order.version == quote.order_version
    assert packet.policy.version == quote.rule_version == RULE.version
    assert packet.policy.minimum_paid_hours == 48
    assert packet.logistics_state == "confirmed"
    assert packet.order.shipment_status == "not_shipped"
    assert packet.evidence_ids == quote.evidence_ids == [entry.id for entry in view.evidence]
    assert {obs.evidence_id for obs in packet.logistics_observations} == {
        entry.id for entry in view.evidence if entry.kind == "logistics"
    }
    assert view.status == "awaiting_confirmation"
    assert view.refund_count == 0
    assert view.operation_id is None


@pytest.mark.parametrize(
    ("scenario", "logistics_state", "observed_statuses"),
    [
        ("missing_evidence", "missing", {None}),
        ("conflict_evidence", "conflicting", {"shipped", "not_shipped"}),
    ],
)
def test_context_distinguishes_missing_and_conflicting_logistics(
    start_workflow, scenario, logistics_state, observed_statuses
):
    view, _, _ = start_workflow(scenario)
    packet = view.context_packet
    assert packet is not None
    assert packet.logistics_state == logistics_state
    assert packet.order.shipment_status is None
    assert {obs.shipment_status for obs in packet.logistics_observations} == observed_statuses
    assert view.status == "needs_evidence"
    assert view.quote is None
    assert view.refund_count == 0


@pytest.mark.parametrize(
    ("scenario", "request_text", "intent", "next_node", "status"),
    [
        ("eligible", "这笔订单发货了吗", "order_status", "plan_evidence", "order_status"),
        ("eligible", "你好", "clarify", "clarify", "needs_clarification"),
        ("permission_denied", DEFAULT_REQUEST, "refund", "plan_evidence", "permission_denied"),
        ("already_refunded", DEFAULT_REQUEST, "refund", "plan_evidence", "already_refunded"),
    ],
)
def test_paths_without_refund_verification_do_not_assemble_context(
    start_workflow, scenario, request_text, intent, next_node, status
):
    view, _, classifier_inputs = start_workflow(scenario, request_text)
    assert classifier_inputs == [request_text]
    assert view.status == status
    assert view.context_packet is None
    assert "assemble_context" not in [event.node for event in view.events]
    assert view.intent == intent
    route = view.events[0].routing
    assert route is not None and route.next_node == next_node
    if intent == "order_status":
        assert view.read_tools == ["read_order", "read_logistics"]
        assert view.policy is None
    if status in ("permission_denied", "needs_clarification"):
        assert view.order is None and not view.evidence
    assert view.refund_count == 0


def test_verifier_uses_normalized_packet_and_legacy_fallback(start_workflow):
    view, state, _ = start_workflow()
    packet = ContextPacket.model_validate(state["context_packet"])
    inconsistent_state = deepcopy(state)
    inconsistent_state["order"]["shipment_status"] = "shipped"
    inconsistent_state["policy"]["minimum_paid_hours"] = 120
    packet_result = evaluate_policy(inconsistent_state)
    assert packet_result["status"] == "awaiting_confirmation"
    assert packet_result["quote"]["evidence_ids"] == packet.evidence_ids

    legacy = deepcopy(state)
    del legacy["context_packet"]
    del legacy["logistics_observations"]
    assert "context_packet" not in assemble_context(legacy)
    legacy_result = evaluate_policy(legacy)
    assert legacy_result["status"] == view.status
    assert legacy_result["quote"]["evidence_ids"] == packet.evidence_ids
