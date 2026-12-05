"""SQLite ledger and a local payment-provider simulator."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Literal
from uuid import uuid4


class RefundLedger:
    """Keep a prepared operation separate from its payment-provider effect."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS refund_operations (
                    operation_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL UNIQUE,
                    order_id TEXT NOT NULL,
                    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
                    order_version TEXT NOT NULL,
                    rule_version TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    prepared_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS provider_refunds (
                    idempotency_key TEXT PRIMARY KEY,
                    settled_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (idempotency_key)
                        REFERENCES refund_operations (idempotency_key)
                );
                """
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path)
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            with connection:
                yield connection
        finally:
            connection.close()

    def prepare(
        self,
        run_id: str,
        order_id: str,
        amount_cents: int,
        *,
        order_version: str,
        rule_version: str,
    ) -> str:
        """Persist the approved quote and a server-generated idempotency key."""
        quote = (order_id, amount_cents, order_version, rule_version)
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO refund_operations (
                    operation_id, run_id, order_id, amount_cents,
                    order_version, rule_version, idempotency_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (run_id) DO NOTHING
                """,
                (uuid4().hex, run_id, *quote, uuid4().hex),
            )
            operation_id, *recorded_quote = connection.execute(
                """
                SELECT operation_id, order_id, amount_cents, order_version, rule_version
                FROM refund_operations WHERE run_id = ?
                """,
                (run_id,),
            ).fetchone()
            if tuple(recorded_quote) != quote:
                raise ValueError("The prepared refund belongs to a different quote")
        return operation_id

    def submit(
        self,
        operation_id: str,
        simulate_timeout: bool = False,
        *,
        simulate_uncommitted: bool = False,
    ) -> Literal["settled", "unknown"]:
        """Simulate a reply lost before or after the provider records a refund."""
        with self._connect() as connection:
            key = self._payment_key(connection, operation_id)
            if simulate_uncommitted:
                return "unknown"

            connection.execute(
                """
                INSERT INTO provider_refunds (idempotency_key) VALUES (?)
                ON CONFLICT (idempotency_key) DO NOTHING
                """,
                (key,),
            )
        return "unknown" if simulate_timeout else "settled"

    def reconcile(
        self, operation_id: str
    ) -> Literal["settled", "confirmed_not_committed"]:
        """Read the authoritative simulator record without making a payment."""
        with self._connect() as connection:
            key = self._payment_key(connection, operation_id)
            refund = connection.execute(
                "SELECT 1 FROM provider_refunds WHERE idempotency_key = ?",
                (key,),
            ).fetchone()
        return "settled" if refund is not None else "confirmed_not_committed"

    def count(self, run_id: str) -> int:
        """Count provider effects for this isolated fixture run."""
        with self._connect() as connection:
            (total,) = connection.execute(
                """
                SELECT COUNT(*)
                FROM provider_refunds JOIN refund_operations USING (idempotency_key)
                WHERE refund_operations.run_id = ?
                """,
                (run_id,),
            ).fetchone()
        return total

    def lookup(self, run_id: str) -> str | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT operation_id FROM refund_operations WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        return row[0] if row is not None else None

    @staticmethod
    def _payment_key(connection: sqlite3.Connection, operation_id: str) -> str:
        row = connection.execute(
            "SELECT idempotency_key FROM refund_operations WHERE operation_id = ?",
            (operation_id,),
        ).fetchone()
        if row is None:
            raise KeyError(operation_id)
        return row[0]
