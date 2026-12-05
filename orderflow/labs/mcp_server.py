"""Stdio MCP server scoped to one OrderFlow teaching fixture."""

from mcp.server.fastmcp import FastMCP

from orderflow.core_tools import BUYER_ID, ORDER_ID, FixtureReadTools, LogisticsObservation
from orderflow.models import OrderSnapshot, RefundPolicy


server = FastMCP("orderflow-readonly")
tools = FixtureReadTools(BUYER_ID, "eligible", "refund")


class LogisticsEvidence(LogisticsObservation):
    order_id: str
    fact_version: str


def fixture_order(order_id: str) -> OrderSnapshot:
    if order_id != ORDER_ID:
        raise ValueError("当前教学身份无法读取该订单。")
    return tools.read_order()


@server.tool()
def query_order(order_id: str) -> OrderSnapshot:
    """读取当前教学身份可见的订单快照。"""
    return fixture_order(order_id)


@server.tool()
def query_logistics(order_id: str) -> LogisticsEvidence:
    """读取当前教学身份可见的物流快照。"""
    order = fixture_order(order_id)
    observation = tools.read_logistics()[0]
    return LogisticsEvidence(
        order_id=order.order_id, fact_version=order.version, **observation.model_dump()
    )


@server.tool()
def search_policy(rule_id: str) -> RefundPolicy:
    """查询已发布的教学退款规则。"""
    if rule_id != "R001":
        raise ValueError("此实验只公开 R001。")
    return tools.lookup_refund_policy()


@server.resource("order://fixture/{order_id}")
def order_resource(order_id: str) -> str:
    """以 JSON 返回订单快照，供学习者核对来源和版本。"""
    return fixture_order(order_id).model_dump_json()


@server.resource("policy://refund/R001")
def policy_resource() -> str:
    """返回 R001 的已发布版本及条件。"""
    return tools.lookup_refund_policy().model_dump_json()


if __name__ == "__main__":
    server.run(transport="stdio")
