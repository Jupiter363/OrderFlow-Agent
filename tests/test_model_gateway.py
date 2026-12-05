"""The optional model only classifies an ordinary request before the gate."""
import json

from fastapi.testclient import TestClient
import httpx
import pytest

from orderflow.api import app


@pytest.mark.parametrize(("content", "expected_source"), [
    ('{"intent":"refund"}', "model"),
    ('{"intent":"refund","confidence":0.9}', "offline_fallback"),
])
def test_compatibility_model_still_requires_quote(monkeypatch, tmp_path, content, expected_source):
    user_message = "请问能不能退款"
    config = {
        "ORDERFLOW_DATA_DIR": str(tmp_path),
        "ORDERFLOW_MODEL_BASE_URL": "http://127.0.0.1:8122/v1",
        "ORDERFLOW_MODEL": "orderflow-fixture",
        "ORDERFLOW_MODEL_API_KEY": "test-provider-key",
    }
    for key, value in config.items():
        monkeypatch.setenv(key, value)
    captured = []

    def fixture_provider(url, *, headers, json, timeout, follow_redirects):
        captured.append(json)
        assert url == "http://127.0.0.1:8122/v1/chat/completions"
        assert headers == {"Authorization": "Bearer test-provider-key"}
        assert not follow_redirects
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"message": {"content": content}}]},
        )

    monkeypatch.setattr(httpx, "post", fixture_provider)
    with TestClient(app) as client:
        run = client.post("/api/runs", json={"request": user_message}).json()
    assert len(captured) == 1
    assert captured[0]["messages"][-1] == {"role": "user", "content": user_message}
    outbound = json.dumps(captured[0])
    assert "ORD-A1B2C3D4" not in outbound and "12900" not in outbound
    assert run["intent_source"] == expected_source
    assert run["status"] == "awaiting_confirmation"
    assert run["operation_id"] is None and run["refund_count"] == 0


def test_health_reads_live_stores(monkeypatch, tmp_path):
    monkeypatch.setenv("ORDERFLOW_DATA_DIR", str(tmp_path))
    with TestClient(app) as client:
        assert client.get("/health/live").json() == {"status": "live"}
        ready = client.get("/health/ready")
        assert ready.status_code == 200
        assert ready.json() == {"status": "ready"}
