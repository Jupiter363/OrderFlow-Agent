"""HTTP entry points for the independently runnable curriculum exercises."""
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import inspect
import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import evaluation, foundations, learning, operations, protocols, runtime_contract, training


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/labs", tags=["课程实验"])
LabRunner = Callable[[str], dict | Awaitable[dict]]


class LabInfo(BaseModel):
    id: str
    title: str
    summary: str
    stages: list[int]


class LabReport(BaseModel):
    id: str
    title: str
    passed: bool
    checks: dict[str, bool] = Field(min_length=1)
    details: dict[str, Any]


@dataclass(frozen=True)
class Experiment:
    info: LabInfo
    run: LabRunner


def lesson(lab_id: str, module, *stages: int) -> Experiment:
    title, summary = module.LABS[lab_id]
    return Experiment(LabInfo(id=lab_id, title=title, summary=summary, stages=list(stages)), module.run_lab)


EXPERIMENTS = {
    item.info.id: item for item in (
        lesson("runtime-contract", runtime_contract, 0, 3, 10),
        lesson("prompt-contract", foundations, 1, 10),
        lesson("paradigms", foundations, 2),
        lesson("mcp-tools", protocols, 4),
        lesson("memory", foundations, 5),
        lesson("rule-evidence", learning, 6),
        lesson("plan-verifier", learning, 7),
        lesson("a2a-handoff", protocols, 8),
        lesson("tool-sft", training, 9),
        lesson("eval-trace", evaluation, 11),
        lesson("release-recovery", operations, 12),
    )
}


@router.get("", response_model=list[LabInfo])
def list_labs() -> list[LabInfo]:
    return [experiment.info for experiment in EXPERIMENTS.values()]


async def execute_lab(experiment: Experiment) -> LabReport:
    lab_id = experiment.info.id
    if inspect.iscoroutinefunction(experiment.run):
        result = await experiment.run(lab_id)
    else:
        result = await run_in_threadpool(experiment.run, lab_id)
    checks = result["checks"]
    return LabReport(
        id=lab_id, title=experiment.info.title, passed=bool(checks) and all(checks.values()),
        checks=checks, details=result["details"],
    )


@router.post("/{lab_id}/run", response_model=LabReport)
async def run(lab_id: str) -> LabReport:
    experiment = EXPERIMENTS.get(lab_id)
    if experiment is None:
        raise HTTPException(404, "找不到这个课程实验。")
    try:
        return await execute_lab(experiment)
    except TimeoutError as error:
        logger.warning("Lab timed out: %s", lab_id)
        raise HTTPException(504, "实验超时。请重试并查看服务日志。") from error
    except Exception as error:
        logger.exception("Lab failed to run: %s", lab_id)
        raise HTTPException(500, "实验未能运行。请查看服务日志后重试。") from error
