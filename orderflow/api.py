from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
import mimetypes
import logging
from os import environ
from pathlib import Path
from sqlite3 import Error as SQLiteError
from threading import Lock
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command, StateSnapshot

from .intent import IntentDecision, classify_intent
from .labs.routes import router as labs_router
from .ledger import RefundLedger
from .live import LiveStreams, NDJSONResponse, StepObserver, StepProjection
from .models import Confirmation, RefundQuote, RunView, StartRun
from .workflow import build_workflow, initial_state, token_matches


STATIC_DIR = Path(__file__).with_name("static")
logger = logging.getLogger(__name__)


class OrderFlowLab:
    def __init__(
        self,
        checkpointer: SqliteSaver,
        ledger: RefundLedger,
        *,
        intent_classifier: Callable[[str], IntentDecision] = classify_intent,
    ):
        self.ledger = ledger
        self.graph = build_workflow(checkpointer, ledger, intent_classifier=intent_classifier)
        # This local lab runs a single worker. Serialize access so that two
        # browser actions cannot advance the same thread concurrently.
        self.lock = Lock()

    def probe(self) -> None:
        with self.lock:
            self.graph.get_state(self._config("readiness-probe"))
            self.ledger.count("readiness-probe")

    def create_run(
        self,
        start: StartRun,
        *,
        run_id: str | None = None,
        observe: StepObserver | None = None,
    ) -> RunView:
        run_id = run_id or str(uuid4())
        config = self._config(run_id)
        with self.lock:
            state = initial_state(run_id, start.scenario, start.request)
            self._advance(state, config, state, observe)
            return self._view(self._get_snapshot(config))

    def get_run(self, run_id: str) -> RunView:
        with self.lock:
            return self._view(self._get_snapshot(self._config(run_id)))

    def confirm(
        self, run_id: str, confirmation: Confirmation, *, observe: StepObserver | None = None
    ) -> RunView:
        config = self._config(run_id)
        with self.lock:
            snapshot = self._get_snapshot(config)
            state = snapshot.values
            if previous := state.get("confirmation"):
                saved = Confirmation.model_validate(previous)
                if saved.approved == confirmation.approved and token_matches(
                    saved.confirmation_token, confirmation.confirmation_token
                ):
                    return self._view(snapshot)
                raise HTTPException(409, "这次演示已保存确认结果。")
            if state["status"] != "awaiting_confirmation":
                raise HTTPException(409, "当前状态无法确认退款。")
            quote = RefundQuote.model_validate(state["quote"])
            if not token_matches(quote.token, confirmation.confirmation_token):
                raise HTTPException(409, "确认凭据与当前退款方案不一致。请刷新方案后重试。")
            snapshot = self._ensure_pause(snapshot, config, observe)
            if self._paused_kind(snapshot) != "confirmation":
                raise HTTPException(409, "当前状态无法确认退款。")
            self._advance(
                Command(resume=confirmation.model_dump()), config, snapshot.values, observe
            )
            return self._view(self._get_snapshot(config))

    def reconcile(self, run_id: str, *, observe: StepObserver | None = None) -> RunView:
        config = self._config(run_id)
        with self.lock:
            snapshot = self._get_snapshot(config)
            status = snapshot.values["status"]
            if status in ("settled", "confirmed_not_committed"):
                return self._view(snapshot)
            if status not in ("pending_reconciliation", "processing"):
                raise HTTPException(409, "当前状态无需查询退款结果。")
            snapshot = self._ensure_pause(snapshot, config, observe)
            if self._paused_kind(snapshot) == "reconciliation":
                self._advance(Command(resume="reconcile"), config, snapshot.values, observe)
                snapshot = self._get_snapshot(config)
            return self._view(snapshot)

    def _advance(
        self,
        graph_input: Mapping[str, object] | Command | None,
        config: RunnableConfig,
        seed: Mapping[str, object],
        observe: StepObserver | None,
    ) -> None:
        if observe is None:
            self.graph.invoke(graph_input, config, durability="sync")
            return
        projection = StepProjection(seed, observe)
        for updates in self.graph.stream(
            graph_input, config, stream_mode="updates", durability="sync"
        ):
            projection.update(updates)

    def _ensure_pause(
        self, snapshot: StateSnapshot, config: RunnableConfig, observe: StepObserver | None
    ) -> StateSnapshot:
        if snapshot.next and self._paused_kind(snapshot) is None:
            # A process crash can leave a scheduled node that never reached an
            # interrupt. Resume from the latest checkpoint without injecting input.
            self._advance(None, config, snapshot.values, observe)
            return self._get_snapshot(config)
        return snapshot

    def _get_snapshot(self, config: RunnableConfig) -> StateSnapshot:
        snapshot = self.graph.get_state(config)
        if not snapshot.values.get("run_id"):
            raise HTTPException(404, "找不到这次演示。")
        return snapshot

    def _view(self, snapshot: StateSnapshot) -> RunView:
        state = snapshot.values.copy()
        state["confirmation_token"] = (
            RefundQuote.model_validate(state["quote"]).token
            if state["status"] == "awaiting_confirmation"
            else None
        )
        state["refund_count"] = self.ledger.count(state["run_id"])
        return RunView.model_validate(state)

    @staticmethod
    def _config(run_id: str) -> RunnableConfig:
        return {"configurable": {"thread_id": run_id}}

    @staticmethod
    def _paused_kind(snapshot: StateSnapshot) -> str | None:
        for task in snapshot.tasks:
            for stop in task.interrupts:
                return stop.value["kind"]
        return None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    data_dir = Path(environ.get("ORDERFLOW_DATA_DIR", ".orderflow")).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    ledger = RefundLedger(data_dir / "refund-ledger.sqlite3")
    with SqliteSaver.from_conn_string(str(data_dir / "checkpoints.sqlite3")) as checkpointer:
        app.state.lab = OrderFlowLab(checkpointer, ledger)
        app.state.live_streams = LiveStreams()
        try:
            yield
        finally:
            await app.state.live_streams.close()


app = FastAPI(
    title="OrderFlow-Agent",
    description="Agent 大师之路的可执行退款练习。订单、身份、规则和退款均为虚构演示。",
    version="0.1.0",
    lifespan=lifespan,
)
# The Windows registry can map .js to text/plain. Browser modules require a JavaScript MIME type.
mimetypes.add_type("text/javascript", ".js")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.include_router(labs_router)


@app.get("/health/live", tags=["运行状态"])
def live() -> dict[str, str]:
    return {"status": "live"}


@app.get("/health/ready", tags=["运行状态"])
def ready(request: Request) -> dict[str, str]:
    try:
        request.app.state.lab.probe()
    except (AttributeError, SQLiteError):
        logger.exception("The OrderFlow stores did not pass the readiness probe")
        raise HTTPException(503, "任务检查点或退款账本暂不可用。") from None
    return {"status": "ready"}


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.post("/api/runs", response_model=RunView, status_code=201)
def start_run(start: StartRun, request: Request, response: Response) -> RunView:
    response.headers["Cache-Control"] = "no-store"
    return request.app.state.lab.create_run(start)


@app.get("/api/runs/{run_id}", response_model=RunView)
def get_run(run_id: UUID, request: Request, response: Response) -> RunView:
    response.headers["Cache-Control"] = "no-store"
    return request.app.state.lab.get_run(str(run_id))


@app.post("/api/runs/{run_id}/confirm", response_model=RunView)
def confirm_run(
    run_id: UUID, confirmation: Confirmation, request: Request, response: Response
) -> RunView:
    response.headers["Cache-Control"] = "no-store"
    return request.app.state.lab.confirm(str(run_id), confirmation)


@app.post("/api/runs/{run_id}/reconcile", response_model=RunView)
def reconcile_run(run_id: UUID, request: Request, response: Response) -> RunView:
    response.headers["Cache-Control"] = "no-store"
    return request.app.state.lab.reconcile(str(run_id))


@app.post("/api/live/runs", response_class=NDJSONResponse, tags=["实时运行"])
def start_live_run(start: StartRun, request: Request) -> NDJSONResponse:
    run_id = str(uuid4())
    lab = request.app.state.lab
    return request.app.state.live_streams.response(
        run_id, lambda observe: lab.create_run(start, run_id=run_id, observe=observe)
    )


@app.post("/api/live/runs/{run_id}/confirm", response_class=NDJSONResponse, tags=["实时运行"])
def confirm_live_run(
    run_id: UUID, confirmation: Confirmation, request: Request
) -> NDJSONResponse:
    key = str(run_id)
    lab = request.app.state.lab
    return request.app.state.live_streams.response(
        key, lambda observe: lab.confirm(key, confirmation, observe=observe)
    )


@app.post("/api/live/runs/{run_id}/reconcile", response_class=NDJSONResponse, tags=["实时运行"])
def reconcile_live_run(run_id: UUID, request: Request) -> NDJSONResponse:
    key = str(run_id)
    lab = request.app.state.lab
    return request.app.state.live_streams.response(
        key, lambda observe: lab.reconcile(key, observe=observe)
    )
