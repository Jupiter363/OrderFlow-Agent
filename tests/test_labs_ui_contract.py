"""Acceptance coverage for the ordered curriculum catalog and lab reports."""

from fastapi.testclient import TestClient
import pytest

from orderflow.api import app


LAB_IDS = (
    "runtime-contract",
    "prompt-contract",
    "paradigms",
    "mcp-tools",
    "memory",
    "rule-evidence",
    "plan-verifier",
    "a2a-handoff",
    "tool-sft",
    "eval-trace",
    "release-recovery",
)


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    with pytest.MonkeyPatch.context() as environment:
        environment.setenv("ORDERFLOW_DATA_DIR", str(tmp_path_factory.mktemp("curriculum")))
        for key in ("ORDERFLOW_MODEL", "ORDERFLOW_MODEL_BASE_URL", "ORDERFLOW_MODEL_API_KEY"):
            environment.delenv(key, raising=False)
        with TestClient(app) as browser_api:
            yield browser_api


@pytest.fixture(scope="module")
def catalog(client):
    response = client.get("/api/labs")
    assert response.status_code == 200, response.text
    return response.json()


def test_catalog_covers_curriculum(client, catalog):
    page = client.get("/static/labs.html")
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert len(catalog) == len(LAB_IDS)
    assert {lab["id"] for lab in catalog} == set(LAB_IDS)
    assert all(lab["title"].strip() and lab["summary"].strip() and lab["stages"] for lab in catalog)
    assert {stage for lab in catalog for stage in lab["stages"]} == set(range(13))


@pytest.mark.parametrize("lab_id", LAB_IDS)
def test_lab_report_contains_passing_checks_and_details(client, catalog, lab_id):
    descriptor = next(lab for lab in catalog if lab["id"] == lab_id)
    response = client.post(f"/api/labs/{lab_id}/run")
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["id"] == lab_id
    assert report["title"] == descriptor["title"]
    assert isinstance(report["details"], dict)
    assert isinstance(report["checks"], dict) and report["checks"]
    assert all(passed is True for passed in report["checks"].values()), report
    assert report["passed"] is True, report


def test_unknown_lab_has_a_user_facing_error(client):
    response = client.post("/api/labs/unknown-course-lab/run")
    assert response.status_code == 404
    assert response.json()["detail"]
