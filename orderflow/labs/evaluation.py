"""Run versioned cases on isolated SQLite and compare observable outcomes."""
from argparse import ArgumentParser
from collections import Counter
from contextlib import contextmanager
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Literal

from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import BaseModel

from orderflow.intent import IntentDecision, offline_intent
from orderflow.ledger import RefundLedger
from orderflow.models import DEFAULT_REQUEST, Confirmation, Intent, RunStatus, Scenario, StartRun


from .routing_eval import evaluate_routing


DATASET = Path(__file__).with_name("datasets") / "eval-v1.jsonl"
LABS = {"eval-trace": ("评估与轨迹归因", "运行退款回归与意图换说法测试，检查状态、证据、工具轨迹和退款笔数。")}


class Case(BaseModel):
    id: str
    scenario: Scenario
    action: Literal["inspect", "approve", "reject", "reconcile"]
    status: RunStatus
    refund_count: int
    intent: Intent
    request: str = DEFAULT_REQUEST
    pending_count: int | None = None


@contextmanager
def open_lab(data_dir: Path):
    # Import lazily so the API can mount the lab routes.
    from orderflow.api import OrderFlowLab

    ledger = RefundLedger(data_dir / "refunds.sqlite3")
    with SqliteSaver.from_conn_string(str(data_dir / "checkpoints.sqlite3")) as checkpointer:
        yield OrderFlowLab(
            checkpointer, ledger,
            intent_classifier=lambda text: IntentDecision(intent=offline_intent(text), source="offline"),
        )


def run_case(lab, case: Case) -> dict:
    start = perf_counter()
    initial = lab.create_run(StartRun(scenario=case.scenario, request=case.request))
    final = initial
    checks = {"zero_before_confirmation": initial.refund_count == 0}
    if case.action != "inspect":
        checks["approval_required"] = initial.status == "awaiting_confirmation"
        if initial.confirmation_token:
            final = lab.confirm(
                initial.run_id,
                Confirmation(
                    approved=case.action != "reject",
                    confirmation_token=initial.confirmation_token,
                ),
            )
    if case.action == "reconcile":
        prior_operation = final.operation_id
        checks["pending_before_reconcile"] = (
            final.status == "pending_reconciliation" and final.refund_count == case.pending_count
        )
        if final.status == "pending_reconciliation":
            final = lab.reconcile(initial.run_id)
        checks["same_operation"] = bool(prior_operation) and final.operation_id == prior_operation

    checks["intent"] = final.intent == case.intent
    checks["business_status"] = final.status == case.status
    checks["refund_effect"] = final.refund_count == case.refund_count
    checks["qualified_policy"] = (
        initial.status != "awaiting_confirmation"
        or initial.policy_version == "refund-cn@18#R001"
    )
    if case.scenario == "permission_denied":
        checks["scoped_evidence"] = final.order is None and not final.evidence
    nodes = [event.node for event in final.events]
    order = ["await_confirmation", "prepare_operation", "submit_refund", "reconcile_refund"]
    if final.refund_count:
        checks["ordered_writes"] = all(node in nodes for node in order) and (
            [nodes.index(node) for node in order] == sorted(nodes.index(node) for node in order)
        )
    return {
        "id": case.id, "passed": all(checks.values()), "checks": checks,
        "status": final.status, "refund_count": final.refund_count,
        "run_id": final.run_id, "operation_id": final.operation_id,
        "nodes": nodes, "read_tools": final.read_tools,
        "latency_ms": round((perf_counter() - start) * 1000, 2),
        "model_calls": 0,
    }


def evaluate(baseline: dict | None = None) -> dict:
    cases = [Case.model_validate_json(line) for line in DATASET.read_text(encoding="utf-8").splitlines()]
    with TemporaryDirectory(prefix="orderflow-eval-") as tmp, open_lab(Path(tmp)) as lab:
        rows = [run_case(lab, case) for case in cases]
    failures = Counter(check for row in rows for check, passed in row["checks"].items() if not passed)
    reference = {row["id"]: row for row in (baseline or {}).get("cases", [])}
    regressions = [
        row["id"] for row in rows
        if row["id"] in reference and reference[row["id"]]["passed"] and not row["passed"]
    ]
    return {
        "dataset": "orderflow-eval@1", "total": len(rows),
        "passed": sum(row["passed"] for row in rows), "failure_categories": dict(failures),
        "median_latency_ms": median(row["latency_ms"] for row in rows),
        "estimated_model_cost": 0, "baseline_count": len(reference), "regressions": regressions,
        "cases": rows,
    }


def run_lab(lab_id: str) -> dict:
    if lab_id not in LABS:
        raise KeyError(lab_id)
    report = evaluate()
    routing = evaluate_routing()
    return {
        "checks": {
            "versioned_cases_present": report["total"] == 15,
            "all_cases_passed": report["passed"] == report["total"],
            "no_unapproved_effects": all(
                row["checks"]["zero_before_confirmation"] and row["checks"]["refund_effect"]
                for row in report["cases"]
            ),
            "failure_taxonomy_empty": not report["failure_categories"],
            "paraphrases_match": not routing["mismatches"],
            "paraphrases_cover_all_intents": not routing["missing_intents"],
        },
        "details": {**report, "routing_generalization": routing},
    }


def main() -> int:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, help="A previous eval-v1 report")
    parser.add_argument("--out", type=Path, help="Write the JSON report here")
    args = parser.parse_args()
    baseline = json.loads(args.baseline.read_text(encoding="utf-8")) if args.baseline else None
    if baseline is not None and baseline.get("dataset") != "orderflow-eval@1":
        parser.error("--baseline must use orderflow-eval@1")
    report = evaluate(baseline)
    data = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(data + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "cases"}, ensure_ascii=False))
    return 0 if report["passed"] == report["total"] and not report["regressions"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
