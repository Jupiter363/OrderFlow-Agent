"""Exercise the runtime contracts on a temporary LangGraph and refund ledger."""

from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError

from orderflow.core_tools import BUYER_ID, ORDER_ID
from orderflow.models import Confirmation, RunView, StartRun

from .evaluation import open_lab
from .ticket_store import CaseNotReady, TicketStore


LABS = {
    "runtime-contract": (
        "运行时契约与退款边界",
        "用隔离的 SQLite 练习请求校验、订单权限、逐次确认凭据和证据不足时的工单转交。",
    )
}


def validation_errors(model: type[BaseModel], payload: dict) -> list[dict]:
    try:
        model.model_validate(payload)
    except ValidationError as error:
        return [
            {"field": ".".join(map(str, entry["loc"])), "reason": entry["type"]}
            for entry in error.errors(include_input=False, include_context=False, include_url=False)
        ]
    return []


def handoff_result(store: TicketStore, buyer_id: str, order_id: str, run: RunView) -> str:
    try:
        store.open_case(buyer_id=buyer_id, order_id=order_id, run=run)
    except PermissionError:
        return "scope_denied"
    except CaseNotReady:
        return "not_ready"
    return "opened"


def run_lab(lab_id: str) -> dict:
    if lab_id not in LABS:
        raise KeyError(lab_id)

    start_errors = validation_errors(StartRun, {"scenario": "eligible", "request": "  "})
    confirmation_errors = validation_errors(
        Confirmation, {"confirmation_token": "demo-quote", "approved": "true"}
    )
    with TemporaryDirectory(prefix="orderflow-runtime-contract-") as directory:
        with open_lab(Path(directory)) as lab:
            denied = lab.create_run(StartRun(scenario="permission_denied"))
            first = lab.create_run(StartRun())
            second = lab.create_run(StartRun())
            readonly = lab.create_run(StartRun(request="这笔订单发货了吗"))
            unresolved = lab.create_run(StartRun(scenario="missing_evidence"))

            conflict_code = None
            if second.confirmation_token:
                try:
                    lab.confirm(
                        first.run_id,
                        Confirmation(approved=True, confirmation_token=second.confirmation_token),
                    )
                except HTTPException as error:
                    conflict_code = error.status_code
            after = lab.get_run(first.run_id)
            other_after = lab.get_run(second.run_id)
            ticket_path = Path(directory) / "mock-tickets.sqlite3"
            tickets = TicketStore(ticket_path)
            denials = {
                "unauthorized_buyer": handoff_result(tickets, "demo-other-buyer", ORDER_ID, unresolved),
                "unrelated_order": handoff_result(tickets, BUYER_ID, "ORD-OTHER", unresolved),
                "eligible_run": handoff_result(tickets, BUYER_ID, ORDER_ID, after),
                "permission_denied_run": handoff_result(tickets, BUYER_ID, ORDER_ID, denied),
            }
            initial_ticket_count = tickets.count()
            ticket = tickets.open_case(buyer_id=BUYER_ID, order_id=ORDER_ID, run=unresolved)
            retry = TicketStore(ticket_path).open_case(
                buyer_id=BUYER_ID, order_id=ORDER_ID, run=unresolved
            )
            ticket_count = tickets.count()
            unresolved_after = lab.get_run(unresolved.run_id)
            runs = (denied, after, other_after, readonly, unresolved_after)
            ledger_empty = all(
                lab.ledger.lookup(run.run_id) is None and lab.ledger.count(run.run_id) == 0
                for run in runs
            )

    same_quote_scope = (
        first.quote is not None
        and second.quote is not None
        and first.quote.order_id == second.quote.order_id
        and first.quote.amount_cents == second.quote.amount_cents
        and first.quote.order_version == second.quote.order_version
        and first.quote.rule_version == second.quote.rule_version
    )
    checks = {
        "blank_request_rejected": {"field": "request", "reason": "string_too_short"} in start_errors,
        "confirmation_boolean_is_strict": (
            {"field": "approved", "reason": "bool_type"} in confirmation_errors
        ),
        "scoped_read_reveals_no_facts": (
            denied.status == "permission_denied"
            and denied.order is None
            and not denied.evidence
            and denied.policy_version is None
            and denied.quote is None
            and denied.confirmation_token is None
        ),
        "same_refund_has_distinct_quotes": (
            same_quote_scope
            and first.run_id != second.run_id
            and first.request == second.request
            and first.status == second.status == "awaiting_confirmation"
            and bool(first.confirmation_token and second.confirmation_token)
            and first.confirmation_token != second.confirmation_token
            and first.refund_count == second.refund_count == 0
        ),
        "other_runs_quote_is_rejected": (
            conflict_code == 409
            and after.status == other_after.status == "awaiting_confirmation"
            and after.confirmation_token == first.confirmation_token
            and other_after.confirmation_token == second.confirmation_token
        ),
        "order_status_uses_the_read_only_lane": (
            readonly.intent == "order_status"
            and readonly.status == "order_status"
            and readonly.order is not None
            and bool(readonly.evidence)
            and readonly.read_tools == ["read_order", "read_logistics"]
            and readonly.quote is None
            and readonly.confirmation_token is None
        ),
        "case_handoff_is_scoped": initial_ticket_count == 0 and denials == {
            "unauthorized_buyer": "scope_denied",
            "unrelated_order": "scope_denied",
            "eligible_run": "not_ready",
            "permission_denied_run": "scope_denied",
        },
        "case_handoff_keeps_evidence": (
            unresolved_after.status == "needs_evidence"
            and ticket.order_id == ORDER_ID
            and bool(ticket.evidence_ids)
            and ticket.evidence_ids == tuple(item.id for item in unresolved.evidence if item.id)
        ),
        "repeated_handoff_uses_one_ticket": ticket == retry and ticket_count == 1,
        "no_ledger_operation_or_effect": ledger_empty and all(
            run.operation_id is None and run.refund_count == 0 for run in runs
        ),
    }
    return {
        "checks": checks,
        "details": {
            "validation": {"start_run": start_errors, "confirmation": confirmation_errors},
            "denied_scope": {
                "status": denied.status,
                "order_present": denied.order is not None,
                "evidence_count": len(denied.evidence),
            },
            "quote_binding": {
                "same_order_amount_and_versions": same_quote_scope,
                "other_run_quote_rejection": conflict_code,
                "initial_status": first.status,
                "status_after_rejection": after.status,
                "effect_count": after.refund_count,
            },
            "order_status": {
                "status": readonly.status,
                "read_tools": readonly.read_tools,
                "trace": [event.node for event in readonly.events],
            },
            "case_handoff": {
                "ticket_id": ticket.ticket_id,
                "repeat_ticket_id": retry.ticket_id,
                "order_id": ticket.order_id,
                "source_run_status": unresolved_after.status,
                "evidence_ids": list(ticket.evidence_ids),
                "ticket_count": ticket_count,
                "refund_effect_count": unresolved_after.refund_count,
                "rejected_handoffs": denials,
            },
            "harness": [
                "Pydantic 请求校验",
                "LangGraph 意图路由",
                "订单范围与只读工具校验",
                "按运行实例保存退款方案并等待确认",
                "确认后才有权准备账本操作",
                "事实不足时可显式转交模拟工单并保留证据引用",
            ],
            "scope": "使用临时 SQLite 和本地虚构订单，报告的是运行时服务层结果。",
        },
    }
