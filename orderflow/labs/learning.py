"""Evidence retrieval and bounded plan repair on versioned fixtures."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import BaseModel

from orderflow.core_tools import BUYER_ID, ORDER_ID, FixtureReadTools, LogisticsObservation
from orderflow.models import Scenario, StartRun

from .evaluation import open_lab


LABS = {
    "rule-evidence": ("规则检索和证据链", "沿订单、商品类型和规则关系查找有效条款，保留版本与证据引用。"),
    "plan-verifier": ("规划、修正与验证", "物流证据不足时尝试一次补查，证据冲突时停止，验证审批前没有写入。"),
}


class RuleDocument(BaseModel):
    revision: str
    category: str
    effective: date
    until: date | None = None
    threshold_hours: int


RULES = (
    RuleDocument(revision="refund-cn@17#R001", category="standard",
                 effective=date(2025, 2, 1), until=date(2026, 1, 1), threshold_hours=72),
    RuleDocument(revision="refund-cn@18#R001", category="standard",
                 effective=date(2026, 1, 1), threshold_hours=48),
    RuleDocument(revision="refund-cn@18#R007", category="preorder",
                 effective=date(2026, 1, 1), threshold_hours=120),
)


def rule_paths(order_id: str, product_type: str, as_of: date) -> list[tuple[tuple[str, str, str], RuleDocument]]:
    # Order -> product type -> applicable rule document, with temporal filtering
    # after expansion. The version identifiers remain on the returned paths.
    product_by_order = {ORDER_ID: product_type}
    category = product_by_order.get(order_id)
    neighbors = [rule for rule in RULES if rule.category == category]
    active = [
        rule for rule in neighbors
        if rule.effective <= as_of and (rule.until is None or as_of < rule.until)
    ]
    return [
        ((order_id, rule.category, rule.revision), rule)
        for rule in sorted(active, key=lambda candidate: candidate.effective, reverse=True)
    ]


def plan_logistics(scenario: Scenario, *, can_repair: bool) -> dict:
    """One bounded secondary lookup can fill absence; conflict is preserved."""
    observations = FixtureReadTools(BUYER_ID, scenario, "refund").read_logistics()
    statuses = {item.shipment_status for item in observations if item.shipment_status}
    if statuses:
        outcome = "verified" if len(statuses) == 1 else "conflict"
        return {"outcome": outcome, "repair_calls": 0, "evidence": observations}
    if not can_repair:
        return {"outcome": "missing", "repair_calls": 0, "evidence": observations}

    # This additional scoped fixture represents a separate carrier lookup for
    # the same order. It is available only in the plan repair exercise.
    order = FixtureReadTools(BUYER_ID, scenario, "refund").read_order()
    carrier = {ORDER_ID: LogisticsObservation(
        source="补查承运商物流", version="carrier@2", shipment_status="not_shipped"
    )}
    observed = carrier.get(order.order_id)
    if observed is None:
        return {"outcome": "missing", "repair_calls": 1, "evidence": observations}
    return {"outcome": "verified", "repair_calls": 1, "evidence": [*observations, observed]}


def run_lab(lab_id: str) -> dict:
    if lab_id not in LABS:
        raise KeyError(lab_id)
    with TemporaryDirectory(prefix="orderflow-lesson-") as tmp, open_lab(Path(tmp)) as lab:
        complete = lab.create_run(StartRun(scenario="eligible"))
        if lab_id == "plan-verifier":
            initial = lab.create_run(StartRun(scenario="missing_evidence"))
            conflict = lab.create_run(StartRun(scenario="conflict_evidence"))
            exhausted = plan_logistics("missing_evidence", can_repair=False)
            repaired = plan_logistics("missing_evidence", can_repair=True)
            disagreement = plan_logistics("conflict_evidence", can_repair=True)
            return {
                "checks": {
                    "missing_evidence_defers": initial.status == "needs_evidence" and exhausted["outcome"] == "missing",
                    "one_secondary_read_repairs_absence": repaired["outcome"] == "verified" and repaired["repair_calls"] == 1,
                    "conflict_stops_without_retry": (
                        conflict.status == "needs_evidence" and disagreement["outcome"] == "conflict"
                        and disagreement["repair_calls"] == 0
                    ),
                    "verified_fixture_can_request_approval": complete.status == "awaiting_confirmation",
                    "all_before_write": all(run.refund_count == 0 and run.operation_id is None
                                            for run in (initial, conflict, complete)),
                },
                "details": {
                    "planning": {"no_budget": exhausted, "with_budget": repaired, "conflict": disagreement},
                    "comparisons": [
                        {"scenario": run.scenario, "status": run.status,
                         "plan": run.read_tools, "trace": [event.model_dump() for event in run.events]}
                        for run in (initial, conflict, complete)
                    ],
                    "boundary": "补查使用同一订单的额外模拟来源。主工作流用独立快照展示证据齐备后的审批。",
                },
            }

        category = complete.order.product_type
        current = rule_paths(complete.order.order_id, category, date(2026, 12, 5))
        historical = rule_paths(complete.order.order_id, category, date(2025, 12, 5))
        preorder = rule_paths(complete.order.order_id, "preorder", date(2026, 12, 5))
        evidence_ids = {item.id for item in complete.evidence}
        quote_evidence = set(complete.quote.evidence_ids)
        return {
            "checks": {
                "only_effective_rule_retrieved": [rule.revision for _, rule in current] == ["refund-cn@18#R001"],
                "historical_lookup_differs": [rule.revision for _, rule in historical] == ["refund-cn@17#R001"],
                "rule_matches_workflow": bool(current) and current[0][1].revision == complete.policy_version,
                "evidence_ids_resolve": bool(quote_evidence) and quote_evidence <= evidence_ids,
                "culpable_merchant_before_confirmation": (
                    complete.responsibility == "merchant"
                    and complete.status == "awaiting_confirmation"
                    and complete.refund_count == 0
                ),
                "preorder_rule_is_separate": [rule.revision for _, rule in preorder] == ["refund-cn@18#R007"],
                "missing_order_has_no_path": not rule_paths("ORD-ABSENT", category, date(2026, 12, 5)),
            },
            "details": {"graph_paths": [path for path, _ in current],
                        "effective_document": [rule.model_dump(mode="json") for _, rule in current],
                        "historical_document": [rule.model_dump(mode="json") for _, rule in historical],
                        "evidence": [item.model_dump(mode="json") for item in complete.evidence],
                        "boundary": "本地版本过滤和显式关系查询。实付金额和退款资格由业务代码核对。"},
        }
