"""Versioned, read-only records for the simulated after-sales capabilities."""

from collections.abc import Callable

from .models import CapabilityFact, CapabilityResult, OrderSnapshot, ReadTool, Scenario


HISTORICAL_REFUND_RECEIPT_ID = "RF-DEMO-HISTORICAL"


def result(
    tool: ReadTool,
    source: str,
    version: str,
    summary: str,
    facts: dict[str, str],
) -> CapabilityResult:
    return CapabilityResult(
        tool=tool,
        source=source,
        version=version,
        summary=summary,
        facts=[CapabilityFact(label=label, value=value) for label, value in facts.items()],
    )


def tracking(order: OrderSnapshot, _scenario: Scenario) -> CapabilityResult:
    status = order.shipment_status
    if status == "shipped":
        summary = "模拟承运记录显示订单已揽收，可按运单查看后续轨迹。"
        facts = {"物流状态": "已揽收", "模拟运单": "TRACK-DEMO-001"}
    elif status == "not_shipped":
        summary = "该订单尚未发货，模拟承运服务没有生成运单。"
        facts = {"物流状态": "尚未发货", "运单": "待发货后生成"}
    else:
        summary = "目前无法确认发货状态，需要先核对仓库和承运记录。"
        facts = {"物流状态": "待核对", "运单": "暂无可核对记录"}
    return result("read_tracking", "模拟承运记录", "tracking@1", summary, facts)


def refund_progress(order: OrderSnapshot, scenario: Scenario) -> CapabilityResult:
    if scenario == "already_refunded":
        amount = f"{order.amount_cents // 100}.{order.amount_cents % 100:02d} 元"
        summary = "模拟支付服务已有一笔已入账的历史退款。"
        facts = {"付款状态": "退款已入账", "退款金额": amount, "历史凭证": HISTORICAL_REFUND_RECEIPT_ID}
    else:
        summary = "这笔订单的模拟历史记录里暂无已入账退款。"
        facts = {"退款历史": "暂无已入账凭证"}
    return result("read_refund_progress", "模拟支付服务历史", "provider@1", summary, facts)


def return_policy(order: OrderSnapshot, _scenario: Scenario) -> CapabilityResult:
    product = "预售商品" if order.product_type == "preorder" else "普通商品"
    return result(
        "lookup_return_policy",
        "教学退货规则",
        "return-cn@1",
        "普通商品可在签收后 7 天内申请退货。个案需要核对签收日期和商品状态。",
        {"商品类型": product, "普通商品申请期限": "签收后 7 天（教学规则）", "预售商品": "由售后人工审核"},
    )


def exchange_policy(_order: OrderSnapshot, _scenario: Scenario) -> CapabilityResult:
    return result(
        "lookup_exchange_policy",
        "教学换货规则",
        "exchange-cn@1",
        "换货需要核对签收、商品状态和目标规格的库存。",
        {"换货范围": "同商品可用规格", "申请所需信息": "商品状态、目标规格", "处理方式": "售后核对库存后审批"},
    )


def invoice_status(_order: OrderSnapshot, _scenario: Scenario) -> CapabilityResult:
    return result(
        "read_invoice_status",
        "模拟开票记录",
        "invoice@1",
        "该订单尚未开具电子发票，可以在模拟订单详情的开票入口申请。",
        {"开票状态": "尚未开具", "发票类型": "电子发票", "办理入口": "订单详情中的开票入口"},
    )


def delivery_change(order: OrderSnapshot, _scenario: Scenario) -> CapabilityResult:
    if order.shipment_status == "not_shipped":
        summary = "订单尚未发货，可联系商家核对收件信息并申请更改。"
        recommendation = "联系商家申请更改"
    elif order.shipment_status == "shipped":
        summary = "订单已进入承运流程，收件信息变更需要与承运方核对。"
        recommendation = "联系承运方核对"
    else:
        summary = "发货状态尚未核实，先补齐物流证据再判断变更渠道。"
        recommendation = "先核对物流状态"
    return result(
        "lookup_delivery_change_policy",
        "教学配送变更规则",
        "delivery-change-cn@1",
        summary,
        {"建议下一步": recommendation, "收件信息": "通过商家或承运方的安全渠道核对"},
    )


def cancellation(order: OrderSnapshot, _scenario: Scenario) -> CapabilityResult:
    if order.shipment_status == "not_shipped":
        summary = "订单尚未发货，可提出取消申请。已付金额需要走对应的退款流程。"
        recommendation = "提交取消申请并确认退款方案"
    elif order.shipment_status == "shipped":
        summary = "订单已发货，需通过拦截或收货后售后流程处理。"
        recommendation = "联系商家核对拦截或售后方式"
    else:
        summary = "发货状态尚未核实，补齐证据后才能确定取消方式。"
        recommendation = "先核对物流状态"
    return result(
        "lookup_cancellation_policy",
        "教学订单取消规则",
        "cancel-order-cn@1",
        summary,
        {"建议下一步": recommendation, "办理方式": "人工确认后进入相应流程"},
    )


def after_sales_ticket(_order: OrderSnapshot, _scenario: Scenario) -> CapabilityResult:
    return result(
        "read_after_sales_ticket",
        "模拟售后工单记录",
        "after-sales-ticket@1",
        "这笔订单已有一张售后工单，正在等待补充材料。",
        {"模拟工单": "AS-DEMO-001", "状态": "待补材料", "建议下一步": "在工单中补充商品情况"},
    )


CAPABILITY_FIXTURES: dict[ReadTool, Callable[[OrderSnapshot, Scenario], CapabilityResult]] = {
    "read_tracking": tracking,
    "read_refund_progress": refund_progress,
    "lookup_return_policy": return_policy,
    "lookup_exchange_policy": exchange_policy,
    "read_invoice_status": invoice_status,
    "lookup_delivery_change_policy": delivery_change,
    "lookup_cancellation_policy": cancellation,
    "read_after_sales_ticket": after_sales_ticket,
}
