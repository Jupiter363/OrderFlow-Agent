"""Exercise a deterministic canary and durable recovery with isolated data."""
from hashlib import sha256
from pathlib import Path
from sqlite3 import connect
from tempfile import TemporaryDirectory

from orderflow.models import Confirmation, StartRun

from .evaluation import open_lab


LABS = {"release-recovery": ("灰度、回滚和任务恢复", "回滚新任务的发布指针，再用原任务 ID 对账。")}


class Releases:
    """The release registry models deployment routing, not an external deployer."""

    def __init__(self, path: Path):
        self.path = path
        with self.connection() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS target (slot INTEGER PRIMARY KEY CHECK (slot=1), "
                "stable TEXT NOT NULL, candidate TEXT NOT NULL, percent INTEGER NOT NULL "
                "CHECK (percent BETWEEN 0 AND 100))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS pins (run_id TEXT PRIMARY KEY, revision TEXT NOT NULL)"
            )
            db.execute("INSERT OR IGNORE INTO target VALUES (1, 'stable', 'candidate', 0)")

    def connection(self):
        from contextlib import closing, contextmanager

        @contextmanager
        def session():
            with closing(connect(self.path)) as db, db:
                yield db

        return session()

    def release(self, percent: int) -> None:
        with self.connection() as db:
            db.execute("UPDATE target SET percent = ? WHERE slot = 1", (percent,))

    def pin(self, run_id: str) -> str:
        with self.connection() as db:
            stable, candidate, percent = db.execute(
                "SELECT stable, candidate, percent FROM target WHERE slot = 1"
            ).fetchone()
            bucket = int.from_bytes(sha256(run_id.encode()).digest()[:4], "big") % 100
            revision = candidate if bucket < percent else stable
            db.execute("INSERT OR IGNORE INTO pins VALUES (?, ?)", (run_id, revision))
            return db.execute("SELECT revision FROM pins WHERE run_id = ?", (run_id,)).fetchone()[0]


def run_lab(lab_id: str) -> dict:
    if lab_id not in LABS:
        raise KeyError(lab_id)
    with TemporaryDirectory(prefix="orderflow-release-") as tmp:
        data_dir = Path(tmp)
        release_path = data_dir / "releases.sqlite3"
        releases = Releases(release_path)
        releases.release(100)
        with open_lab(data_dir) as lab:
            start = lab.create_run(StartRun(scenario="response_timeout"))
            candidate = releases.pin(start.run_id)
            pending = lab.confirm(
                start.run_id, Confirmation(approved=True, confirmation_token=start.confirmation_token)
            )

        restarted_releases = Releases(release_path)
        restarted_releases.release(0)
        with open_lab(data_dir) as restarted_lab:
            original = restarted_lab.get_run(start.run_id)
            pinned = restarted_releases.pin(start.run_id)
            retry = restarted_lab.reconcile(start.run_id)
            new = restarted_lab.create_run(StartRun(scenario="eligible"))
            current = restarted_releases.pin(new.run_id)

        checks = {
            "candidate_run_pinned": candidate == "candidate" and pinned == candidate,
            "rollback_routes_new_runs_to_stable": current == "stable",
            "unresolved_run_restored": pending == original and original.status == "pending_reconciliation",
            "same_operation_reconciled_once": (
                retry.status == "settled" and retry.refund_count == 1
                and retry.operation_id == pending.operation_id
            ),
        }
        return {
            "checks": checks,
            "details": {
                "release": {"original_run": pinned, "new_run": current, "candidate_percent_after_rollback": 0},
                "recovery": {"run_id": retry.run_id, "operation_id": retry.operation_id,
                             "before": pending.status, "after": retry.status, "refund_count": retry.refund_count},
                "trace": [event.model_dump() for event in retry.events],
                "boundary": "真实 SQLite 检查点与对账，发布流量为本地实验。",
            },
        }
