"""Public node updates and NDJSON transport for the live workflow."""

import json
import logging
from asyncio import Queue, get_running_loop, to_thread
from collections.abc import AsyncIterator, Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore, Event

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from .models import RunEvent, RunView


logger = logging.getLogger(__name__)
StepObserver = Callable[[RunEvent, dict], None]
LiveAction = Callable[[StepObserver], RunView]
PUBLIC_STEP_FIELDS = {
    "capability_result",
    "context_packet",
    "evidence",
    "intent",
    "intent_source",
    "order",
    "policy",
    "policy_version",
    "read_tools",
    "responsibility",
    "status",
}


class StepProjection:
    def __init__(self, seed: Mapping[str, object], observe: StepObserver):
        self.state = {key: seed[key] for key in PUBLIC_STEP_FIELDS if key in seed}
        self.identity = {key: seed[key] for key in ("run_id", "request", "scenario")}
        self.observe = observe

    def update(self, updates: Mapping[str, object]) -> None:
        for node, changes in updates.items():
            if node.startswith("__") or not isinstance(changes, dict):
                continue
            self.state.update({key: changes[key] for key in PUBLIC_STEP_FIELDS if key in changes})
            events = changes.get("events")
            if not events:
                continue
            event = RunEvent.model_validate(events[-1])
            # Use the same nested models as the final response to prevent extra
            # private fields in a checkpoint from reaching the live transport.
            view = RunView.model_validate(
                {**self.identity, **self.state, "message": event.message, "refund_count": 0}
            )
            self.observe(event, view.model_dump(mode="json", include=PUBLIC_STEP_FIELDS))


def line(payload: dict) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


class NDJSONResponse(StreamingResponse):
    media_type = "application/x-ndjson"


class LiveStreams:
    def __init__(self):
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="orderflow-live")
        self.capacity = BoundedSemaphore(value=8)

    def response(self, run_id: str, action: LiveAction) -> NDJSONResponse:
        return NDJSONResponse(
            self._body(run_id, action),
            headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"},
        )

    async def close(self) -> None:
        # Finish any active action before its SQLite checkpointer closes.
        await to_thread(self.executor.shutdown, cancel_futures=True)

    async def _body(self, run_id: str, action: LiveAction) -> AsyncIterator[bytes]:
        loop = get_running_loop()
        messages: Queue[bytes | None] = Queue()
        disconnected = Event()
        started = line({"type": "started", "run_id": run_id})

        def publish(payload: dict | None) -> None:
            if disconnected.is_set() or loop.is_closed():
                return
            try:
                loop.call_soon_threadsafe(
                    messages.put_nowait, line(payload) if payload is not None else None
                )
            except RuntimeError:
                if not loop.is_closed():
                    raise

        def observe(event: RunEvent, state: dict) -> None:
            publish({"type": "step", "event": event.model_dump(mode="json"), "state": state})

        def produce() -> None:
            try:
                result = action(observe)
                publish({"type": "result", "run": result.model_dump(mode="json")})
            except HTTPException as error:
                message = error.detail if isinstance(error.detail, str) else "演示暂时无法继续。"
                publish({"type": "error", "status": error.status_code, "message": message})
            except Exception:
                logger.exception("Live OrderFlow run failed")
                publish({"type": "error", "status": 500, "message": "演示运行失败，可以重新查询任务。"})
            finally:
                publish(None)

        if not self.capacity.acquire(blocking=False):
            yield started
            yield line({"type": "error", "status": 503, "message": "当前演示任务较多，请稍后重试。"})
            return
        try:
            future = self.executor.submit(produce)
        except RuntimeError:
            self.capacity.release()
            yield started
            yield line({"type": "error", "status": 503, "message": "服务正在关闭，请稍后重试。"})
            return
        future.add_done_callback(lambda _: self.capacity.release())
        try:
            yield started
            while (message := await messages.get()) is not None:
                yield message
        finally:
            disconnected.set()
            # Cancel a queued action. An action already running safely retains
            # ownership of the workflow until it reaches its durable outcome.
            future.cancel()
