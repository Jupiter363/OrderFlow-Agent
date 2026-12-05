"""Run the MCP and A2A lessons with isolated teaching fixtures."""

import asyncio
from importlib.resources import files
import json
from secrets import token_urlsafe
import sys
from uuid import uuid4

from httpx import ASGITransport, AsyncBaseTransport, AsyncClient, ReadTimeout, Request, Response
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import AnyUrl

from orderflow.core_tools import ORDER_ID, RULE
from orderflow.models import OrderSnapshot, RefundPolicy

from .a2a_provider import (
    CARD_PATH,
    PROVIDER_URL,
    SKILL_ID,
    VERSION,
    PolicyEvidence,
    canonical_evidence,
    create_app,
)


LABS: dict[str, tuple[str, str]] = {
    "mcp-tools": ("MCP 与 Agent Skills", "启动本地只读 MCP 服务，激活订单履约 Skill，核对订单、物流和规则资源。"),
    "a2a-handoff": ("A2A 委派和恢复", "发现策略 Agent，提交只读证据任务，响应丢失后用同一委派恢复结果。"),
}


async def run_lab(lab_id: str) -> dict:
    if lab_id == "mcp-tools":
        async with asyncio.timeout(20):
            return await run_mcp()
    if lab_id == "a2a-handoff":
        return await run_a2a()
    raise KeyError(lab_id)


def require_tool_result(result) -> dict:
    if result.isError or result.structuredContent is None:
        raise RuntimeError("MCP 工具未返回结构化结果。")
    return result.structuredContent


def activate_refund_skill() -> dict:
    root = files("orderflow").joinpath("labs", "protocol_assets", "order-fulfillment")
    manifest = root.joinpath("SKILL.md").read_text(encoding="utf-8")
    reference_path = "references/refund-evidence.md"
    if "name: order-fulfillment" not in manifest or reference_path not in manifest:
        raise RuntimeError("订单履约 Skill 入口或参考资料未登记。")
    reference = root.joinpath("references", "refund-evidence.md").read_text(encoding="utf-8")
    return {
        "id": "order-fulfillment",
        "loaded": ["SKILL.md", reference_path],
        "reference": reference.strip(),
    }


async def run_mcp() -> dict:
    skill = activate_refund_skill()
    params = StdioServerParameters(command=sys.executable, args=["-m", "orderflow.labs.mcp_server"])
    order_uri = f"order://fixture/{ORDER_ID}"
    policy_uri = "policy://refund/R001"
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as client:
            identity = await client.initialize()
            advertised = {tool.name for tool in (await client.list_tools()).tools}
            order = OrderSnapshot.model_validate(
                require_tool_result(await client.call_tool("query_order", {"order_id": ORDER_ID}))
            )
            logistics = require_tool_result(
                await client.call_tool("query_logistics", {"order_id": ORDER_ID})
            )
            policy = RefundPolicy.model_validate(
                require_tool_result(await client.call_tool("search_policy", {"rule_id": "R001"}))
            )
            enumerated = {str(item.uri) for item in (await client.list_resources()).resources}
            stored_order = await client.read_resource(AnyUrl(order_uri))
            stored_policy = await client.read_resource(AnyUrl(policy_uri))
            denied = await client.call_tool("query_order", {"order_id": "ORD-OTHER-FIXTURE"})

    order_resource = OrderSnapshot.model_validate_json(stored_order.contents[0].text)
    policy_resource = RefundPolicy.model_validate_json(stored_policy.contents[0].text)
    return {
        "checks": {
            "stdio_handshake": identity.serverInfo.name == "orderflow-readonly",
            "skill_reference_loaded": len(skill["loaded"]) == 2 and bool(skill["reference"]),
            "only_read_capabilities": advertised == {"query_order", "query_logistics", "search_policy"},
            "order_scope": denied.isError,
            "fact_versions_match": order.order_id == logistics["order_id"]
            and order.version == logistics["fact_version"],
            "resources_match_tool_results": policy_uri in enumerated
            and order_resource == order
            and policy_resource == policy
            and policy.version == RULE.version,
        },
        "details": {
            "transport": "MCP stdio",
            "protocol_version": identity.protocolVersion,
            "server": identity.serverInfo.name,
            "skill": skill,
            "tools": sorted(advertised),
            "order": order.model_dump(),
            "logistics": logistics,
            "resources": [order_uri, policy_uri],
            "rule_version": policy.version,
        },
    }


class LostReplyTransport(AsyncBaseTransport):
    """Drop a processed reply at the teaching client boundary."""

    def __init__(self, target: ASGITransport):
        self.target = target
        self.original_task_id: str | None = None

    async def handle_async_request(self, request: Request) -> Response:
        response = await self.target.handle_async_request(request)
        # Record the server's task ID for the exercise assertion only. The
        # coordinator receives a timeout, not this observation.
        data = json.loads(await response.aread())
        self.original_task_id = data["result"]["task"]["id"]
        await response.aclose()
        raise ReadTimeout("模拟委派响应丢失。", request=request)

    async def aclose(self) -> None:
        await self.target.aclose()


def dispatch_params(dispatch_id: str, fact_ref: str) -> dict:
    return {
        "message": {
            "messageId": str(uuid4()),
            "role": "ROLE_USER",
            "parts": [
                {
                    "data": {
                        "operation": "refund_policy_evidence",
                        "dispatchId": dispatch_id,
                        "factRef": fact_ref,
                    },
                    "mediaType": "application/json",
                }
            ],
        }
    }


def request_payload(method: str, params: dict) -> dict:
    return {"jsonrpc": "2.0", "id": str(uuid4()), "method": method, "params": params}


async def run_a2a() -> dict:
    token = token_urlsafe(24)
    provider = create_app(token)
    headers = {"Authorization": f"Bearer {token}", "A2A-Version": VERSION}
    endpoint = f"{PROVIDER_URL}/a2a"
    expected = canonical_evidence()
    dispatch_id = str(uuid4())

    async with AsyncClient(transport=ASGITransport(app=provider), base_url=PROVIDER_URL) as client:
        response = await client.get(CARD_PATH)
        response.raise_for_status()
        card = response.json()
        if card["supportedInterfaces"] != [
            {"url": endpoint, "protocolBinding": "JSONRPC", "protocolVersion": VERSION}
        ] or [skill["id"] for skill in card["skills"]] != [SKILL_ID]:
            raise RuntimeError("策略 Agent 卡不在本地课程信任范围。")
        unauthorized = await client.post(
            endpoint, json=request_payload("SendMessage", dispatch_params(dispatch_id, expected.fact_ref))
        )

    lost_reply = LostReplyTransport(ASGITransport(app=provider))
    timed_out = False
    async with AsyncClient(transport=lost_reply, base_url=PROVIDER_URL, headers=headers) as client:
        try:
            await client.post(
                endpoint, json=request_payload("SendMessage", dispatch_params(dispatch_id, expected.fact_ref))
            )
        except ReadTimeout:
            timed_out = True

    async with AsyncClient(
        transport=ASGITransport(app=provider), base_url=PROVIDER_URL, headers=headers
    ) as client:
        request = request_payload("SendMessage", dispatch_params(dispatch_id, expected.fact_ref))
        retry = await client.post(endpoint, json=request)
        retry.raise_for_status()
        replayed = retry.json()
        task_id = replayed["result"]["task"]["id"]
        get_request = request_payload("GetTask", {"id": task_id})
        lookup = await client.post(endpoint, json=get_request)
        lookup.raise_for_status()
        queried = lookup.json()
        task = queried["result"]
        changed = await client.post(
            endpoint,
            json=request_payload("SendMessage", dispatch_params(dispatch_id, expected.fact_ref + "-stale")),
        )
        unsupported = await client.post(endpoint, json=request_payload("CreateRefund", {}))

    artifact = task["artifacts"][0]
    evidence = PolicyEvidence.model_validate(artifact["parts"][0]["data"])
    return {
        "checks": {
            "approved_card": card["name"] == "OrderFlow Policy Agent",
            "delegated_authorization": unauthorized.status_code == 401,
            "response_was_lost": timed_out and lost_reply.original_task_id is not None,
            "same_dispatch_same_task": task_id == lost_reply.original_task_id == task["id"]
            and replayed["id"] == request["id"]
            and queried["id"] == get_request["id"],
            "completed_from_get_task": task["status"]["state"] == "TASK_STATE_COMPLETED",
            "changed_fact_rejected": changed.json().get("error", {}).get("code") == -32602,
            "read_only_evidence": evidence == expected and evidence.capability == "read-only"
            and unsupported.json().get("error", {}).get("code") == -32601,
        },
        "details": {
            "transport": "本地 ASGI HTTP JSON-RPC",
            "a2a_version": VERSION,
            "agent_card": card,
            "dispatch_id": dispatch_id,
            "task_id": task_id,
            "artifact_id": artifact["artifactId"],
            "policy_evidence": evidence.model_dump(),
            "persistence": "同一次实验内在内存保存任务。独立网络进程可通过 uvicorn 启动。",
        },
    }
