"""Read-only after-sales capabilities routed through the real LangGraph workflow."""

from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
import pytest

from orderflow.core_tools import ORDER_ID
from orderflow.intent import IntentDecision
from orderflow.ledger import RefundLedger
from orderflow.models import DEFAULT_REQUEST, RunView
from orderflow.workflow import build_workflow, initial_state


CAPABILITY_CASES = (
    ("tracking", "read_tracking", "物流状态", "尚未发货", True),
    ("refund_status", "read_refund_progress", "退款历史", "暂无已入账凭证", False),
    ("return_policy", "lookup_return_policy", "普通商品申请期限", "签收后 7 天（教学规则）", False),
    ("exchange_policy", "lookup_exchange_policy", "换货范围", "同商品可用规格", False),
    ("invoice", "read_invoice_status", "开票状态", "尚未开具", False),
    ("delivery_change", "lookup_delivery_change_policy", "建议下一步", "联系商家申请更改", True),
    ("cancel_order", "lookup_cancellation_policy", "建议下一步", "提交取消申请并确认退款方案", True),
    ("after_sales_ticket", "read_after_sales_ticket", "模拟工单", "AS-DEMO-001", False),
)


@pytest.fixture
def run_workflow(tmp_path):
    ledger = RefundLedger(tmp_path / "capabilities.sqlite3")
    checkpointer = InMemorySaver()

    def start(intent, scenario="eligible", request=DEFAULT_REQUEST):
        # Hold classification constant to exercise the main graph and the
        # actual scoped fixture tools for each selected route.
        def classify(_: str) -> IntentDecision:
            return IntentDecision(intent=intent, source="offline")

        graph = build_workflow(checkpointer, ledger, intent_classifier=classify)
        run_id = str(uuid4())
        config = {"configurable": {"thread_id": run_id}}
        graph.invoke(initial_state(run_id, scenario, request), config)
        snapshot = graph.get_state(config)
        view = RunView.model_validate({**snapshot.values, "refund_count": ledger.count(run_id)})
        return view, ledger.lookup(run_id)

    return start


def assert_no_refund(view, stored_operation):
    assert view.refund_count == 0
    assert view.quote is None
    assert view.confirmation_token is None
    assert view.operation_id is None
    assert stored_operation is None


@pytest.mark.parametrize(("intent", "tool", "label", "value", "uses_logistics"), CAPABILITY_CASES)
def test_extended_intent_uses_actual_tool_node(run_workflow, intent, tool, label, value, uses_logistics):
    view, stored_operation = run_workflow(intent)
    assert view.status == "information_ready"
    assert view.intent == intent
    assert view.order is not None and view.order.order_id == ORDER_ID
    assert [event.node for event in view.events] == ["classify_intent", "plan_evidence", "read_order", tool]
    assert view.read_tools == (["read_order", "read_logistics", tool] if uses_logistics else ["read_order", tool])
    assert (view.order.shipment_status == "not_shipped") is uses_logistics
    assert any(item.kind == "logistics" for item in view.evidence) is uses_logistics

    result = view.capability_result
    assert result is not None and result.tool == tool
    assert {item.label: item.value for item in result.facts}[label] == value
    evidence = view.evidence[-1]
    assert evidence.kind == "capability"
    assert evidence.order_id == ORDER_ID
    assert evidence.version == result.version
    assert evidence.source == result.source
    assert view.message == evidence.detail == result.summary
    assert_no_refund(view, stored_operation)


@pytest.mark.parametrize("intent", [case[0] for case in CAPABILITY_CASES])
def test_denied_subject_cannot_reach_extended_tool_node(run_workflow, intent):
    view, stored_operation = run_workflow(intent, scenario="permission_denied")
    assert view.status == "permission_denied"
    assert view.order is None and view.evidence == []
    assert view.capability_result is None
    assert [event.node for event in view.events] == ["classify_intent", "plan_evidence", "read_order"]
    assert_no_refund(view, stored_operation)


@pytest.mark.parametrize("request_text", ["帮我看 ORD-A1B2C3D4 的发票", "帮我看 ｏｒｄ－Ａ１Ｂ２Ｃ３Ｄ４ 的发票"])
def test_explicit_fixture_order_is_allowed(run_workflow, request_text):
    view, stored_operation = run_workflow("invoice", request=request_text)
    assert view.status == "information_ready"
    assert view.order is not None and view.order.order_id == ORDER_ID
    assert_no_refund(view, stored_operation)


@pytest.mark.parametrize(
    "request_text",
    [
        "帮我看 ORD-OTHER-FIXTURE 的发票",
        "帮我比较 ORD-A1B2C3D4 和 ORD-OTHER-FIXTURE 的发票",
        "帮我看 ｏｒｄ－ＯＴＨＥＲ 的发票",
    ],
)
def test_explicit_other_order_does_not_fall_back_to_fixture(run_workflow, request_text):
    view, stored_operation = run_workflow("invoice", request=request_text)
    assert view.status == "permission_denied"
    assert view.order is None and not view.evidence
    assert view.capability_result is None
    assert [event.node for event in view.events] == ["classify_intent", "plan_evidence", "read_order"]
    assert_no_refund(view, stored_operation)


def test_tracking_does_not_invent_shipment_when_sources_conflict(run_workflow):
    view, stored_operation = run_workflow("tracking", scenario="conflict_evidence")
    assert view.status == "information_ready"
    assert view.order is not None and view.order.shipment_status is None
    assert view.capability_result is not None
    assert {item.value for item in view.capability_result.facts} >= {"待核对", "暂无可核对记录"}
    assert_no_refund(view, stored_operation)


def test_existing_refund_pause_resumes_without_capability_state(tmp_path):
    ledger = RefundLedger(tmp_path / "legacy.sqlite3")
    checkpointer = InMemorySaver()

    def classify(_: str) -> IntentDecision:
        return IntentDecision(intent="refund", source="offline")

    graph = build_workflow(checkpointer, ledger, intent_classifier=classify)
    run_id = str(uuid4())
    config = {"configurable": {"thread_id": run_id}}
    graph.invoke(initial_state(run_id, "eligible", DEFAULT_REQUEST), config)
    pending = graph.get_state(config).values
    assert pending["status"] == "awaiting_confirmation"
    assert "capability_result" not in pending
    assert ledger.count(run_id) == 0

    rebuilt = build_workflow(checkpointer, ledger, intent_classifier=classify)
    rebuilt.invoke(
        Command(resume={"approved": True, "confirmation_token": pending["quote"]["token"]}),
        config,
    )
    final = rebuilt.get_state(config).values
    assert final["status"] == "settled"
    assert "capability_result" not in final
    assert ledger.count(run_id) == 1
