"""Evidence retrieval and bounded plan repair on versioned fixtures."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import BaseModel

from orderflow.models import StartRun

from .evaluation import open_lab


LABS = {
    "rule-evidence": ("规则检索和证据链", "沿订单、商品类型和规则关系查找有效条款，保留版本与证据引用。"),
    "plan-verifier": ("规划、修正与验证", "比较缺少物流、证据冲突和补齐证据的结果，检查写入边界。"),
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


def effective_rules(category: str, as_of: date) -> list[RuleDocument]:
    return sorted(
        [rule for rule in RULES
         if rule.category == category and rule.effective <= as_of
         and (rule.until is None or as_of < rule.until)],
        key=lambda rule: rule.effective, reverse=True,
    )


def run_lab(lab_id: str) -> dict:
    with TemporaryDirectory(prefix="orderflow-lesson-") as tmp, open_lab(Path(tmp)) as lab:
        complete = lab.create_run(StartRun(scenario="eligible"))
        if lab_id == "plan-verifier":
            initial = lab.create_run(StartRun(scenario="missing_evidence"))
            conflict = lab.create_run(StartRun(scenario="conflict_evidence"))
            return {
                "checks": {
                    "missing_evidence_defers": initial.status == "needs_evidence",
                    "conflict_defers": conflict.status == "needs_evidence",
                    "verified_fixture_can_request_approval": complete.status == "awaiting_confirmation",
                    "all_before_write": all(run.refund_count == 0 and run.operation_id is None
                                            for run in (initial, conflict, complete)),
                },
                "details": {"comparisons": [
                    {"scenario": run.scenario, "status": run.status,
                     "plan": run.read_tools, "trace": [event.model_dump() for event in run.events]}
                    for run in (initial, conflict, complete)
                ], "boundary": "补齐证据用独立模拟快照演示，三个运行都未提交退款。"},
            }
        if lab_id != "rule-evidence":
            raise KeyError(lab_id)
        category = complete.order.product_type
        current = effective_rules(category, date(2026, 12, 5))
        historical = effective_rules(category, date(2025, 12, 5))
        evidence_ids = {item.id for item in complete.evidence}
        quote_evidence = set(complete.quote.evidence_ids)
        return {
            "checks": {
                "only_effective_rule_retrieved": [item.revision for item in current] == ["refund-cn@18#R001"],
                "historical_lookup_differs": [item.revision for item in historical] == ["refund-cn@17#R001"],
                "rule_matches_workflow": bool(current) and current[0].revision == complete.policy_version,
                "evidence_ids_resolve": bool(quote_evidence) and quote_evidence <= evidence_ids,
                "preorder_rule_is_separate": effective_rules("preorder", date(2026, 12, 5))[0].revision.endswith("#R007"),
            },
            "details": {"graph_path": [complete.order.order_id, category, complete.policy_version],
                        "effective_document": [item.model_dump(mode="json") for item in current],
                        "historical_document": [item.model_dump(mode="json") for item in historical],
                        "evidence": [item.model_dump(mode="json") for item in complete.evidence],
                        "boundary": "本地版本过滤和显式关系查询。实付金额和退款资格由业务代码核对。"},
        }
