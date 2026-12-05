"""A local, read-only policy provider for the A2A teaching exercise."""

from os import environ
from secrets import compare_digest, token_urlsafe
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from orderflow.core_tools import BUYER_ID, ORDER_ID, FixtureReadTools


VERSION = "1.0"
CARD_PATH = "/.well-known/agent-card.json"
PROVIDER_URL = "http://127.0.0.1:8117"
SKILL_ID = "refund-policy-evidence"


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RpcRequest(Contract):
    jsonrpc: Literal["2.0"]
    id: str | int
    method: str
    params: dict


class EvidenceDispatch(Contract):
    operation: Literal["refund_policy_evidence"]
    dispatchId: str = Field(min_length=1, max_length=80)
    factRef: str = Field(min_length=1, max_length=100)


class DataPart(Contract):
    data: EvidenceDispatch
    mediaType: Literal["application/json"]


class PolicyMessage(Contract):
    messageId: str = Field(min_length=1, max_length=80)
    role: Literal["ROLE_USER"]
    parts: list[DataPart] = Field(min_length=1, max_length=1)


class SendParams(Contract):
    message: PolicyMessage


class GetTaskParams(Contract):
    id: str = Field(min_length=1, max_length=80)


class PolicyEvidence(Contract):
    fact_ref: str
    order_version: str
    rule_version: str
    rule_uri: Literal["policy://refund/R001"]
    detail: str
    capability: Literal["read-only"] = "read-only"


def canonical_evidence() -> PolicyEvidence:
    tools = FixtureReadTools(BUYER_ID, "eligible", "refund")
    order = tools.read_order()
    rule = tools.lookup_refund_policy()
    return PolicyEvidence(
        fact_ref=f"order://{ORDER_ID}?version={order.version}",
        order_version=order.version,
        rule_version=rule.version,
        rule_uri="policy://refund/R001",
        detail=rule.description,
    )


def create_app(bearer_token: str, base_url: str = PROVIDER_URL) -> FastAPI:
    app = FastAPI(title="OrderFlow Policy Agent (A2A exercise)")
    dispatches: dict[str, tuple[EvidenceDispatch, str]] = {}
    tasks: dict[str, dict] = {}

    @app.get(CARD_PATH)
    async def card() -> dict:
        return {
            "name": "OrderFlow Policy Agent",
            "description": "演示向独立策略 Agent 委派只读证据任务。",
            "version": "0.1.0",
            "supportedInterfaces": [
                {"url": f"{base_url}/a2a", "protocolBinding": "JSONRPC", "protocolVersion": VERSION}
            ],
            "capabilities": {"streaming": False, "pushNotifications": False},
            "securitySchemes": {"bearer": {"httpAuthSecurityScheme": {"scheme": "bearer"}}},
            "securityRequirements": [{"schemes": {"bearer": {}}}],
            "defaultInputModes": ["application/json"],
            "defaultOutputModes": ["application/json"],
            "skills": [
                {
                    "id": SKILL_ID,
                    "name": "核对退款规则证据",
                    "description": "为已授权的教学订单返回有版本的规则证据。",
                    "tags": ["readonly", "policy"],
                }
            ],
        }

    @app.post("/a2a")
    async def rpc(
        request: RpcRequest,
        authorization: str = Header(default=""),
        a2a_version: str = Header(default=""),
    ) -> JSONResponse:
        if not compare_digest(authorization.encode(), f"Bearer {bearer_token}".encode()):
            raise HTTPException(status_code=401, detail="缺少策略 Agent 的教学授权。")
        if a2a_version != VERSION:
            return rpc_error(request.id, -32009, "不支持的 A2A 版本。")

        try:
            if request.method == "GetTask":
                params = GetTaskParams.model_validate(request.params)
                task = tasks.get(params.id)
                if task is None:
                    return rpc_error(request.id, -32001, "任务不存在。")
                return rpc_result(request.id, task)
            if request.method != "SendMessage":
                return rpc_error(request.id, -32601, "此只读 Agent 不支持该方法。")
            dispatch = SendParams.model_validate(request.params).message.parts[0].data
        except ValidationError:
            return rpc_error(request.id, -32602, "任务参数不符合教学契约。")

        previous = dispatches.get(dispatch.dispatchId)
        if previous:
            saved_dispatch, task_id = previous
            if dispatch != saved_dispatch:
                return rpc_error(request.id, -32602, "委派编号已有不同的事实引用。")
            return rpc_result(request.id, {"task": tasks[task_id]})

        evidence = canonical_evidence()
        if dispatch.factRef != evidence.fact_ref:
            return rpc_error(request.id, -32602, "该事实引用未授权或已过期。")
        task_id = str(uuid4())
        task = {
            "id": task_id,
            "contextId": str(uuid4()),
            "status": {"state": "TASK_STATE_COMPLETED"},
            "artifacts": [
                {
                    "artifactId": str(uuid4()),
                    "name": "refund-policy-evidence",
                    "parts": [{"data": evidence.model_dump(), "mediaType": "application/json"}],
                }
            ],
        }
        tasks[task_id] = task
        dispatches[dispatch.dispatchId] = (dispatch, task_id)
        return rpc_result(request.id, {"task": task})

    return app


def rpc_error(request_id: str | int, code: int, message: str) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}})


def rpc_result(request_id: str | int, result: dict) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": request_id, "result": result})


app = create_app(environ.get("ORDERFLOW_POLICY_DEMO_TOKEN") or token_urlsafe(24))
