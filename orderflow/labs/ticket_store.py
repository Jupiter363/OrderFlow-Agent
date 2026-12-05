"""A scoped handoff sink for the disposable runtime contract lab."""

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from orderflow.core_tools import FixtureReadTools
from orderflow.models import RunView


class CaseNotReady(ValueError):
    """The workflow has no unresolved evidence to hand off."""


@dataclass(frozen=True)
class CaseTicket:
    ticket_id: str
    order_id: str
    evidence_ids: tuple[str, ...]


class TicketStore:
    def __init__(self, path: Path):
        self.path = path
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS case_tickets (
                    ticket_id TEXT PRIMARY KEY,
                    run_id TEXT UNIQUE NOT NULL,
                    buyer_id TEXT NOT NULL,
                    order_id TEXT NOT NULL,
                    evidence_ids TEXT NOT NULL
                )
                """
            )

    def open_case(self, *, buyer_id: str, order_id: str, run: RunView) -> CaseTicket:
        """Receive a trusted runtime snapshot and recheck the caller's order scope."""
        permitted_order = FixtureReadTools(buyer_id, run.scenario, "order_status").read_order()
        if run.order is None or run.order.order_id != order_id or permitted_order.order_id != order_id:
            raise PermissionError("Case handoff requires a matching order in the caller's scope.")
        if run.status != "needs_evidence":
            raise CaseNotReady("Only runs with unresolved evidence can be handed off.")
        evidence_ids = tuple(item.id for item in run.evidence if item.id)
        if not evidence_ids:
            raise CaseNotReady("The handoff needs evidence references.")
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute(
                """
                INSERT INTO case_tickets (ticket_id, run_id, buyer_id, order_id, evidence_ids)
                VALUES (?, ?, ?, ?, ?) ON CONFLICT (run_id) DO NOTHING
                """,
                (f"CASE-{uuid4().hex}", run.run_id, buyer_id, order_id, json.dumps(evidence_ids)),
            )
            row = connection.execute(
                """
                SELECT ticket_id, order_id, evidence_ids FROM case_tickets
                WHERE run_id = ? AND buyer_id = ? AND order_id = ?
                """,
                (run.run_id, buyer_id, order_id),
            ).fetchone()
            if row is None:
                raise PermissionError("An existing case belongs to another scope.")
            return CaseTicket(ticket_id=row[0], order_id=row[1], evidence_ids=tuple(json.loads(row[2])))

    def count(self) -> int:
        with closing(sqlite3.connect(self.path)) as connection:
            (total,) = connection.execute("SELECT COUNT(*) FROM case_tickets").fetchone()
            return total
