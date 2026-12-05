const capabilityNames = {
  clarify: "澄清问题",
  plan_evidence: "选择只读工具",
  read_order: "查订单",
  read_logistics: "查物流",
  read_refund_history: "查退款历史",
  lookup_refund_policy: "查规则版本",
  read_capability: "执行只读查询",
  read_tracking: "查包裹轨迹",
  read_refund_progress: "查退款进度",
  lookup_return_policy: "查退货条款",
  lookup_exchange_policy: "查换货条款",
  read_invoice_status: "查发票状态",
  lookup_delivery_change_policy: "查配送变更条款",
  lookup_cancellation_policy: "查取消订单条款",
  read_after_sales_ticket: "查售后工单",
};

export const intentNames = {
  refund: "退款申请",
  order_status: "订单查询",
  tracking: "包裹追踪",
  refund_status: "退款进度",
  return_policy: "退货条件",
  exchange_policy: "换货条件",
  invoice: "发票查询",
  delivery_change: "配送信息变更",
  cancel_order: "订单取消条件",
  after_sales_ticket: "售后工单查询",
  clarify: "需要澄清",
};

const sourceNames = {
  model: "已配置的模型",
  offline: "本地意图规则",
  offline_fallback: "模型不可用后的本地规则",
};

const facts = { not_shipped: "未发货", shipped: "已发货", standard: "普通商品", preorder: "预售" };
const logisticsStates = { confirmed: "发货事实已确认", missing: "缺少物流事实", conflicting: "来源之间有冲突" };
const currency = new Intl.NumberFormat("zh-CN", { style: "currency", currency: "CNY" });

export function amount(cents) {
  return Number.isFinite(cents) ? currency.format(cents / 100) : "待核实";
}

export function factLabel(value) {
  return facts[value] ?? value ?? "待核实";
}

export const presetRequest = "请帮我看看这笔订单能不能退款";
export const presets = {
  route: { request: "这笔订单发货了吗？", scenario: "eligible", hint: "先看意图路由。查询订单只需要读取订单和物流。" },
  context: { request: presetRequest, scenario: "eligible", hint: "展开「组装上下文」，找出订单、物流和规则各自的来源。" },
  approval: { request: presetRequest, scenario: "eligible", hint: "规则通过后观察入账次数，再用确认按钮推进退款。" },
  recovery: { request: presetRequest, scenario: "response_timeout", hint: "先确认，再查询原退款操作。比较对账前后的操作编号和入账次数。" },
  security: { request: presetRequest, scenario: "permission_denied", hint: "观察权限检查如何结束任务，并检查过程中展示了哪些证据。" },
  planning: { request: presetRequest, scenario: "conflict_evidence", hint: "在上下文中找出相互冲突的物流记录，再看规则为什么停在待补证。" },
};

export const scenarioNotes = {
  eligible: "普通商品，已付款 72 小时，未发货。",
  response_timeout: "退款已入账，提交响应丢失。",
  response_timeout_uncommitted: "提交响应丢失，退款尚未入账。",
  missing_evidence: "缺少发货记录。",
  conflict_evidence: "仓库与承运商的发货记录互相矛盾。",
  permission_denied: "当前身份无权读取这笔订单。",
  threshold_boundary: "付款恰好满 48 小时，R001 要求严格超过 48 小时。",
  preorder: "预售订单适用独立条款。",
  shipped: "物流记录显示已经发货。",
  already_refunded: "支付服务已有历史退款凭证。",
  expired_approval: "确认时凭证刚好过期。",
};

export const statuses = {
  awaiting_confirmation: ["等待人工确认", "attention"],
  pending_reconciliation: ["待对账", "attention"],
  settled: ["退款已核对", "success"],
  needs_evidence: ["待补充证据", "attention"],
  permission_denied: ["权限不足", "stop"],
  ineligible: ["未达到退款条件", "stop"],
  rejected: ["退款已拒绝", "stop"],
  order_status: ["查单完成", "success"],
  information_ready: ["查询完成", "success"],
  needs_clarification: ["待澄清请求", "attention"],
  processing: ["可继续运行", "attention"],
  confirmed_not_committed: ["已核对，未入账", "stop"],
  already_refunded: ["退款已入账", "success"],
  approval_expired: ["确认已过期", "stop"],
};

const stageCopy = {
  classify_intent: ["判断意图", "先判断用户的目标，再决定后面可以调用哪些能力。模型接入时也只负责这一分类。"],
  clarify: ["请求澄清", "当前输入不足以选定能力。流程先停下，让你用更明确的问题重新发起。"],
  plan_evidence: ["选择能力", "路由结果限定可用的只读工具。每种意图只会选择完成当前任务所需的工具。"],
  read_order: ["读取订单与物流", "业务工具先检查订单权限，再返回事实。这里展示的是工具结果及其来源。"],
  read_capability: ["执行只读查询", "工具读取业务状态或规则，并保留来源和版本。这个节点没有写入权限。"],
  read_refund_history: ["读取退款历史", "先向模拟支付服务核对是否已有退款凭证，已有入账就结束这次申请。"],
  retrieve_policy: ["检索规则版本", "从规则资料取得当前条款及版本，下一步还会核对它是否适用于订单。"],
  assemble_context: ["组装上下文", "把订单事实、物流观察、规则版本和证据编号整理成结构化核验材料。规则节点直接读取这份材料。"],
  evaluate_policy: ["核验退款条件", "按商品类型、付款时长和发货证据逐项核对。满足规则时生成带证据引用、金额和有效期的退款方案。"],
  approval_pause: ["等待人工确认", "工作流已保存进度。只有明确点击确认并提交本次方案的有效凭据，后端才会推进退款。"],
  await_confirmation: ["核对确认凭据", "将人工决定和本次退款方案对应起来，校验订单、规则和有效期。"],
  prepare_operation: ["保存退款操作", "先持久化操作编号和幂等键，后续恢复可以查询同一笔操作。"],
  submit_refund: ["提交模拟退款", "写入能力只在确认后启用。响应丢失时，需要查询权威账本来判断是否真的入账。"],
  reconciliation_pause: ["等待对账", "工作流暂停，等你查询原操作。模拟账本可以已经入账，Agent 此时仍应报告结果未知。"],
  await_reconciliation: ["恢复对账流程", "使用已有操作编号继续执行，保留同一次任务的上下文。"],
  reconcile_refund: ["核对权威账本", "查同一笔退款的实际结果。账本已入账或确认未入账会得到不同的结束状态。"],
};

const capabilityNodeNotes = {
  read_tracking: "这个节点通过物流工具读取包裹轨迹和最新进度。",
  read_refund_progress: "这个节点从模拟支付服务读取退款进度。",
  lookup_return_policy: "这个节点检索适用于订单的退货条款。",
  lookup_exchange_policy: "这个节点查找当前订单对应的换货条件。",
  read_invoice_status: "这个节点读取开票状态和可用凭据。",
  lookup_delivery_change_policy: "这个节点核对修改配送信息的条件。",
  lookup_cancellation_policy: "这个节点读取订单在当前状态下可否取消的规则。",
  read_after_sales_ticket: "这个节点读取售后工单的处置进度和记录。",
};

export function describeStep(event, state, request) {
  const isCapabilityNode = Object.hasOwn(capabilityNodeNotes, event.node);
  const [title, explanation] = isCapabilityNode
    ? [capabilityNames[event.node], capabilityNodeNotes[event.node]]
    : stageCopy[event.node] ?? ["执行节点", "对照这一节点的实际输入、状态和输出。"];
  const order = state.order ?? {};
  const packet = state.context_packet;
  const route = event.routing;
  const fields = [];
  let raw = { node: event.node, message: event.message };
  if (event.node === "classify_intent") {
    fields.push(["输入", request], ["识别结果", intentNames[state.intent] ?? state.intent],
      ["分类来源", sourceNames[state.intent_source] ?? state.intent_source],
      ["下一步", capabilityNames[route?.next_node] ?? "查看随后执行的节点"],
      ["判断依据", route?.reason]);
    raw = { ...raw, input: request, routing: route ?? { intent: state.intent, source: state.intent_source } };
  } else if (event.node === "plan_evidence") {
    fields.push(["意图", intentNames[state.intent]], ["本次允许的工具", (state.read_tools ?? []).map((key) => capabilityNames[key] ?? key).join("、")]);
    raw = { ...raw, intent: state.intent, allowed_tools: state.read_tools };
  } else if (isCapabilityNode || event.node === "read_capability") {
    const result = event.node === "read_capability" || state.capability_result?.tool === event.node
      ? state.capability_result : null;
    fields.push(["工具节点", event.node], ["操作范围", "只读查询"]);
    if (result) {
      fields.push(["工具", capabilityNames[result.tool] ?? result.tool],
        ...result.facts.map(({ label, value }) => [label, value]),
        ["数据来源", result.source], ["数据版本", result.version]);
      if (result.summary !== event.message) fields.push(["查询结果", result.summary]);
    }
    raw = { ...raw, capability_result: result ?? null };
  } else if (event.node === "read_order" || event.node === "read_refund_history") {
    const kind = event.node === "read_order" ? ["order", "logistics"] : ["refund_history"];
    const evidence = (state.evidence ?? []).filter((item) => kind.includes(item.kind));
    if (event.node === "read_order" && order.order_id) {
      fields.push(["订单", order.order_id], ["实付", amount(order.amount_cents)],
        ["已付款", order.paid_hours == null ? "待核实" : order.paid_hours + " 小时"],
        ["发货", factLabel(order.shipment_status)]);
    }
    fields.push(["证据来源", evidence.map((item) => item.source).join("、") || "本次未返回证据"]);
    raw = { ...raw, ...(event.node === "read_order" && order.order_id ? { order } : {}), evidence };
  } else if (event.node === "retrieve_policy") {
    fields.push(["规则版本", state.policy_version], ["条款", state.policy?.description]);
    raw = { ...raw, policy: state.policy, evidence: (state.evidence ?? []).filter((item) => item.kind === "rule") };
  } else if (event.node === "assemble_context" && packet) {
    fields.push(["用途", "核对退款资格"], ["订单版本", packet.order?.version],
      ["物流情况", logisticsStates[packet.logistics_state]],
      ["物流观察", (packet.logistics_observations ?? []).map((item) => item.source + " · " + factLabel(item.shipment_status)).join("；")],
      ["规则版本", packet.policy?.version], ["证据编号", (packet.evidence_ids ?? []).join("、")]);
    raw = { ...raw, context_packet: packet };
  } else if (event.node === "evaluate_policy") {
    fields.push(["规则", state.policy_version], ["来源", packet ? "已组装的核验材料" : "此任务的历史记录"],
      ["责任方", state.responsibility === "merchant" ? "商家" : null]);
    raw = { ...raw, policy_version: state.policy_version, evidence_ids: packet?.evidence_ids, responsibility: state.responsibility };
  } else if (event.node === "approval_pause") {
    fields.push(["订单", order.order_id], ["批准前退款笔数", "0"], ["确认金额", amount(state.quote?.amount_cents)]);
    raw = { ...raw, order_id: order.order_id, quote: state.quote, refund_count: state.refund_count };
  } else if (event.node === "reconciliation_pause" || event.node === "reconcile_refund") {
    fields.push(["操作编号", state.operation_id],
      ["账本记录", state.refund_count == null ? null : state.refund_count + " 笔"]);
    raw = { ...raw, operation_id: state.operation_id, evidence: (state.evidence ?? []).filter((item) => item.kind === "refund_ledger") };
  }
  fields.push(["本步输出", event.message]);
  return { title, explanation, fields: fields.filter(([, value]) => value != null && value !== ""), raw };
}
