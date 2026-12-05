"""Check the live stream against the same durable workflow as the JSON API."""

import asyncio
import json
from threading import Event

import pytest
from fastapi.testclient import TestClient

from orderflow.api import app
from orderflow.models import Confirmation, StartRun


@pytest.fixture
def offline_data(monkeypatch, tmp_path):
    monkeypatch.setenv("ORDERFLOW_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ORDERFLOW_MODEL", raising=False)


@pytest.fixture
def client(offline_data):
    with TestClient(app) as test_client:
        yield test_client


def stream(client, suffix="", body=None):
    options = {"json": body} if body is not None else {}
    with client.stream("POST", f"/api/live/runs{suffix}", **options) as result:
        assert result.status_code == 200
        assert result.headers["content-type"].startswith("application/x-ndjson")
        assert "no-store" in result.headers["cache-control"]
        records = [json.loads(line) for line in result.iter_lines()]
    assert records[0]["type"] == "started"
    assert records[-1]["type"] in ("result", "error")
    assert all(record["type"] == "step" for record in records[1:-1])
    return records


def test_live_facts_appear_as_the_actual_nodes_complete(client):
    records = stream(client, body={"request": "请帮我核对退款条件", "scenario": "eligible"})
    result = records[-1]["run"]
    steps = records[1:-1]
    assert records[0]["run_id"] == result["run_id"]
    assert [step["event"] for step in steps] == result["events"]
    by_node = {step["event"]["node"]: step["state"] for step in steps}
    assert by_node["classify_intent"]["intent"] == "refund"
    assert by_node["classify_intent"]["order"] is None
    assert by_node["plan_evidence"]["read_tools"]
    assert by_node["read_order"]["order"]["order_id"] == "ORD-A1B2C3D4"
    assert by_node["read_order"]["policy"] is None
    assert by_node["retrieve_policy"]["order"] == by_node["read_order"]["order"]
    assert by_node["retrieve_policy"]["policy_version"] == "refund-cn@18#R001"
    assert by_node["assemble_context"]["context_packet"]["evidence_ids"]
    assert by_node["evaluate_policy"]["status"] == "awaiting_confirmation"
    assert result["confirmation_token"]
    serialized = json.dumps(steps)
    assert "confirmation_token" not in serialized and result["confirmation_token"] not in serialized
    assert "subject_id" not in serialized
    assert result["refund_count"] == 0
    assert client.get(f"/api/runs/{result['run_id']}").json() == result


def test_live_permission_denial_hides_all_business_facts(client):
    records = stream(client, body={"scenario": "permission_denied"})
    for record in records[1:]:
        view = record["state"] if record["type"] == "step" else record["run"]
        assert view["order"] is None
        assert view["policy"] is None
        assert view["context_packet"] is None
        assert view["evidence"] == []
    result = records[-1]["run"]
    assert result["status"] == "permission_denied"
    assert result["confirmation_token"] is None
    assert result["refund_count"] == 0


def test_live_approval_and_reconcile_share_json_authorization_and_idempotency(client):
    run = client.post("/api/runs", json={"scenario": "response_timeout"}).json()
    suffix = f"/{run['run_id']}"
    unauthorized = stream(
        client, suffix + "/confirm", {"confirmation_token": "wrong-quote", "approved": True}
    )
    assert [record["type"] for record in unauthorized] == ["started", "error"]
    assert unauthorized[-1]["status"] == 409
    assert client.get(f"/api/runs{suffix}").json() == run

    approval = {"confirmation_token": run["confirmation_token"], "approved": True}
    records = stream(client, suffix + "/confirm", approval)
    assert records[0]["run_id"] == run["run_id"]
    assert [step["event"]["node"] for step in records[1:-1]] == [
        "await_confirmation", "prepare_operation", "submit_refund"
    ]
    pending = records[-1]["run"]
    assert pending["status"] == "pending_reconciliation"
    assert pending["refund_count"] == 1
    replay = stream(client, suffix + "/confirm", approval)
    assert [record["type"] for record in replay] == ["started", "result"]
    assert replay[-1]["run"] == pending

    reconciled = stream(client, suffix + "/reconcile")
    assert reconciled[0]["run_id"] == run["run_id"]
    assert reconciled[-2]["event"]["node"] == "reconcile_refund"
    final = reconciled[-1]["run"]
    assert final["status"] == "settled"
    assert final["refund_count"] == 1
    assert final["operation_id"] == pending["operation_id"]
    assert client.post(f"/api/runs{suffix}/reconcile").json() == final


def test_live_schema_errors_are_regular_http_errors(client):
    result = client.post("/api/live/runs", json={"request": ""})
    assert result.status_code == 422
    assert result.headers["content-type"].startswith("application/json")


def test_node_delivered_before_effect_and_disconnect_does_not_abort_confirmation(
    offline_data, monkeypatch
):
    async def exercise():
        async with app.router.lifespan_context(app):
            lab = app.state.lab
            original_submit = lab.ledger.submit
            ready_to_submit, release_submit = Event(), Event()

            def gated_submit(*args, **kwargs):
                ready_to_submit.set()
                if not release_submit.wait(5):
                    raise TimeoutError("The test did not release the simulated provider.")
                return original_submit(*args, **kwargs)

            monkeypatch.setattr(lab.ledger, "submit", gated_submit)
            run = await asyncio.to_thread(lab.create_run, StartRun())
            approval = Confirmation(confirmation_token=run.confirmation_token, approved=True)
            response = app.state.live_streams.response(
                run.run_id, lambda observe: lab.confirm(run.run_id, approval, observe=observe)
            )
            body = response.body_iterator
            try:
                assert json.loads(await asyncio.wait_for(anext(body), 5)) == {
                    "type": "started", "run_id": run.run_id
                }
                step = json.loads(await asyncio.wait_for(anext(body), 5))
                assert step["type"] == "step" and step["event"]["node"] == "await_confirmation"
                assert await asyncio.to_thread(ready_to_submit.wait, 5)
                assert lab.ledger.count(run.run_id) == 0
            finally:
                await body.aclose()
                release_submit.set()
            final = await asyncio.to_thread(lab.get_run, run.run_id)
            assert final.status == "settled" and final.refund_count == 1

    asyncio.run(exercise())


@pytest.mark.parametrize("asset", ["app.js", "trace.js"])
def test_module_asset_has_javascript_content_type(client, asset):
    response = client.get(f"/static/{asset}")
    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0] == "text/javascript"
