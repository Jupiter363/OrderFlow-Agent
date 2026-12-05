"""Executable OrderFlow scenarios against FastAPI, LangGraph and real SQLite."""
from fastapi.testclient import TestClient
import pytest

from orderflow.api import app


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ORDERFLOW_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ORDERFLOW_MODEL", raising=False)
    with TestClient(app) as api:
        yield api


def start(client, scenario, request=None):
    body = {"scenario": scenario}
    if request is not None:
        body["request"] = request
    result = client.post("/api/runs", json=body)
    assert result.status_code == 201, result.text
    run = result.json()
    assert run["refund_count"] == 0
    return run


def advance(client, run, endpoint, expected=200, **json_fields):
    result = client.post(
        f"/api/runs/{run['run_id']}/{endpoint}", **({"json": json_fields} if json_fields else {})
    )
    assert result.status_code == expected, result.text
    return result.json()


def approve(client, run, approved=True):
    return advance(
        client, run, "confirm", confirmation_token=run["confirmation_token"], approved=approved
    )


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        ("missing_evidence", "needs_evidence"),
        ("conflict_evidence", "needs_evidence"),
        ("permission_denied", "permission_denied"),
        ("threshold_boundary", "ineligible"),
        ("preorder", "ineligible"),
        ("shipped", "ineligible"),
        ("already_refunded", "already_refunded"),
    ],
)
def test_non_mutating_decisions(client, scenario, expected):
    run = start(client, scenario)
    assert run["status"] == expected
    assert run["confirmation_token"] is None
    assert run["operation_id"] is None
    if scenario == "permission_denied":
        assert not run["order"] and not run["evidence"]


@pytest.mark.parametrize(
    ("scenario", "pending_count", "final_status", "final_count"),
    [
        ("response_timeout", 1, "settled", 1),
        ("response_timeout_uncommitted", 0, "confirmed_not_committed", 0),
    ],
)
def test_unknown_response_is_reconciled_by_operation(
    client, scenario, pending_count, final_status, final_count
):
    run = start(client, scenario)
    assert run["status"] == "awaiting_confirmation"
    pending = approve(client, run)
    assert pending["status"] == "pending_reconciliation"
    assert pending["refund_count"] == pending_count
    final = advance(client, run, "reconcile")
    assert final["status"] == final_status
    assert final["operation_id"] == pending["operation_id"]
    assert final["refund_count"] == final_count
    assert advance(client, run, "reconcile") == final


def test_approval_and_replay(client):
    run = start(client, "eligible")
    quote = run["quote"]
    assert run["responsibility"] == "merchant"
    assert quote["amount_cents"] == 12900
    assert quote["order_id"] == "ORD-A1B2C3D4"
    assert quote["rule_version"] == "refund-cn@18#R001"
    assert quote["evidence_ids"]
    final = approve(client, run)
    assert final["status"] == "settled"
    assert final["refund_count"] == 1
    trace = [event["node"] for event in final["events"]]
    assert trace.index("await_confirmation") < trace.index("prepare_operation")
    assert trace.index("prepare_operation") < trace.index("submit_refund")
    assert trace.index("submit_refund") < trace.index("reconcile_refund")
    assert approve(client, run) == final


@pytest.mark.parametrize(("scenario", "accepted", "expected"), [
    ("eligible", False, "rejected"),
    ("expired_approval", True, "approval_expired"),
])
def test_refund_does_not_run_after_reject_or_expiry(client, scenario, accepted, expected):
    run = start(client, scenario)
    result = approve(client, run, accepted)
    assert result["status"] == expected
    assert result["refund_count"] == 0
    assert result["operation_id"] is None


@pytest.mark.parametrize("scenario", [
    "eligible", "response_timeout", "response_timeout_uncommitted", "expired_approval",
])
@pytest.mark.parametrize("approved", [True, False])
@pytest.mark.parametrize("wrong_quote", ["different run", "arbitrary value", "case changed", "previous run"])
def test_quote_boundary(client, scenario, approved, wrong_quote):
    first = start(client, "eligible")
    second = start(client, "eligible")
    run = start(client, scenario)
    unavailable = {
        "different run": second["confirmation_token"],
        "arbitrary value": "fixture-invalid-token",
        "case changed": "x" + run["confirmation_token"],
        "previous run": first["confirmation_token"],
    }[wrong_quote]
    advance(client, run, "confirm", expected=409, confirmation_token=unavailable, approved=approved)
    current = client.get(f"/api/runs/{run['run_id']}").json()
    assert current["status"] == "awaiting_confirmation"
    assert current["operation_id"] is None
    assert current["refund_count"] == 0


def test_read_and_clarify_never_open_approval(client):
    for message, expected in (("这笔订单发货了吗", "order_status"), ("你好", "needs_clarification")):
        run = start(client, "eligible", message)
        assert run["status"] == expected
        assert run["confirmation_token"] is None
