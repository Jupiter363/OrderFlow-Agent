const view = Object.fromEntries(
  [...document.querySelectorAll("[id]")].map((element) => [element.id, element]),
);
const panel = document.querySelector(".case-panel");
const scenarioNames = Object.fromEntries(
  [...view.scenario.options].map(({ value, text }) => [value, text]),
);
const scenarioNotes = {
  eligible: "普通商品已付款 72 小时，尚未发货。等你确认后才会退款。",
  response_timeout: "退款服务会收到请求并入账，Agent 需要另行查账才能确认结果。",
  response_timeout_uncommitted: "提交超时后，查账才能确认退款是否入账。",
  expired_approval: "尝试确认已过有效期的退款方案，观察写入前的核对结果。",
  already_refunded: "订单已有一笔历史退款。观察本轮演练是否会再次提交退款。",
  missing_evidence: "物流状态缺失。观察证据不足时流程停在哪里。",
  conflict_evidence: "订单与物流记录给出不同的发货状态，需要核实后才能决定。",
  permission_denied: "当前演练身份不拥有这笔订单。",
  threshold_boundary: "付款时间恰好 48 小时。R001 要求严格超过 48 小时。",
  preorder: "预售商品不适用普通商品规则 R001。",
  shipped: "物流记录显示已发货。请对照规则检查退款资格。",
};
const statuses = {
  awaiting_confirmation: ["等待人工确认", "attention"],
  pending_reconciliation: ["待对账", "attention"],
  settled: ["退款已核对", "success"],
  confirmed_not_committed: ["已核对，未入账", "stop"],
  needs_evidence: ["待补充证据", "attention"],
  permission_denied: ["权限不足", "stop"],
  ineligible: ["未达到退款条件", "stop"],
  rejected: ["退款已拒绝", "stop"],
  approval_expired: ["确认已过期", "stop"],
  already_refunded: ["退款已入账", "success"],
  order_status: ["查单完成", "success"],
  needs_clarification: ["待澄清请求", "attention"],
  processing: ["可继续运行", "attention"],
};
const currency = new Intl.NumberFormat("zh-CN", { style: "currency", currency: "CNY" });
const localTime = new Intl.DateTimeFormat("zh-CN", {
  dateStyle: "short",
  timeStyle: "medium",
});
let currentRun = null;
let busy = false;

function showScenario() {
  view["scenario-note"].textContent = scenarioNotes[view.scenario.value];
}

function makeListEntry({ heading, detail, metadata }) {
  const item = document.createElement("li");
  if (heading) {
    const label = document.createElement("strong");
    label.textContent = heading;
    item.append(label);
  }
  item.append(document.createTextNode(detail));
  if (metadata) {
    const caption = document.createElement("small");
    caption.textContent = metadata;
    item.append(caption);
  }
  return item;
}

function renderQuote(quote, changedRun) {
  view["quote-proof"].hidden = !quote;
  if (changedRun || !quote) view["quote-proof"].open = false;
  if (!quote) {
    view["quote-fields"].replaceChildren();
    return;
  }
  const expiry = Date.parse(quote.expires_at);
  const fields = [
    ["报价订单", quote.order_id],
    ["退款金额", currency.format(quote.amount_cents / 100)],
    ["订单版本", quote.order_version],
    ["规则版本", quote.rule_version],
    ["有效期至（本地时间）", Number.isNaN(expiry) ? quote.expires_at : localTime.format(expiry)],
    ["绑定的证据", quote.evidence_ids?.join("、")],
  ];
  view["quote-fields"].replaceChildren(...fields.flatMap(([label, value]) => {
    if (!value) return [];
    const term = document.createElement("dt");
    const detail = document.createElement("dd");
    term.textContent = label;
    detail.textContent = value;
    return [term, detail];
  }));
}

function renderRun(run) {
  const changedRun = currentRun?.run_id !== run.run_id;
  currentRun = run;
  const { order, status } = run;
  const [statusLabel, tone] = statuses[status] ?? [status, "neutral"];

  view["case-heading"].textContent = order?.order_id ?? "订单任务";
  view["run-scenario"].textContent = scenarioNames[run.scenario] ?? "当前任务";
  view["case-status"].textContent = statusLabel;
  view["case-status"].dataset.tone = tone;
  view.summary.textContent = run.message;
  view["refund-count"].textContent = run.refund_count;
  view["run-id"].textContent = run.run_id;
  view["operation-id"].textContent = run.operation_id ?? "";
  view["operation-row"].hidden = !run.operation_id;
  view["order-facts"].hidden = !order;
  if (order) {
    view.amount.textContent = currency.format(order.amount_cents / 100);
    view.paid.textContent = order.paid_hours == null ? "待核实" : order.paid_hours + " 小时";
    view.product.textContent = { ordinary: "普通商品", standard: "普通商品", regular: "普通商品", preorder: "预售" }[order.product_type]
      ?? order.product_type ?? "待核实";
    view.shipping.textContent = { not_shipped: "未发货", shipped: "已发货" }[order.shipment_status]
      ?? order.shipment_status ?? "待核实";
  }

  const mayConfirm = status === "awaiting_confirmation" && Boolean(run.confirmation_token);
  const mayReconcile = ["pending_reconciliation", "processing"].includes(status);
  const quotedAmount = run.quote?.amount_cents ?? order?.amount_cents;
  view.approve.hidden = !mayConfirm;
  view.approve.textContent = mayConfirm && quotedAmount != null
    ? "确认退款 " + currency.format(quotedAmount / 100) : "确认退款";
  view.reject.hidden = !mayConfirm;
  view.reconcile.hidden = !mayReconcile;
  view.reconcile.textContent = status === "processing" ? "继续运行" : "查询退款状态";
  view.actions.hidden = !mayConfirm && !mayReconcile;
  renderQuote(run.quote, changedRun);
  const tools = run.read_tools ?? [];
  view["read-tools-row"].hidden = tools.length === 0;
  view["read-tools"].textContent = tools.join("、");
  view.record.hidden = false;
  view.trace.replaceChildren(...run.events.map(({ node, message }) => makeListEntry({ heading: node, detail: message })));
  const evidence = run.evidence.map(({ source, detail, id, version }) => makeListEntry({
    heading: source,
    detail,
    metadata: [id, version].filter(Boolean).join(" / "),
  }));
  view.evidence.replaceChildren(...(evidence.length ? evidence : [makeListEntry({ detail: "当前没有可展示的证据。" })]));
}

function revealResult() {
  const heading = view["case-heading"];
  const result = !view.error.hidden ? view.error : view.actions.hidden ? view.summary : view.actions;
  const panelTop = panel.getBoundingClientRect().top;
  const resultBottom = result.getBoundingClientRect().bottom;
  const margin = 12;
  heading.focus({ preventScroll: true });
  if (panelTop >= 0 && resultBottom <= window.innerHeight) return;

  // Keep the status and next action together when the viewport can fit both.
  if (resultBottom - panelTop + margin <= window.innerHeight) {
    window.scrollBy({ top: panelTop - margin, behavior: "instant" });
  } else {
    result.scrollIntoView({ block: "nearest", behavior: "instant" });
  }
}

async function requestRun(path, method = "GET", body) {
  if (busy) return;
  busy = true;
  panel.setAttribute("aria-busy", "true");
  const controls = [...document.querySelectorAll("button, textarea, select")];
  controls.forEach((control) => { control.disabled = true; });
  view.error.hidden = true;

  try {
    const params = { method };
    if (body !== undefined) {
      params.headers = { "Content-Type": "application/json" };
      params.body = JSON.stringify(body);
    }
    const response = await fetch(path, params);
    if (!response.ok) {
      const problem = await response.json().catch(() => ({}));
      if (method === "GET" && response.status === 404) sessionStorage.removeItem("orderflow.run");
      const detail = typeof problem.detail === "string" ? problem.detail : "请求未完成，请重试。";
      throw new Error(detail);
    }
    const run = await response.json();
    if (method === "GET") {
      view.scenario.value = run.scenario;
      view.request.value = run.request;
      showScenario();
    }
    renderRun(run);
    sessionStorage.setItem("orderflow.run", run.run_id);
  } catch (error) {
    view.error.textContent = error instanceof TypeError ? "暂时无法连接服务，请稍后重试。" : error.message;
    view.error.hidden = false;
  } finally {
    busy = false;
    panel.setAttribute("aria-busy", "false");
    controls.forEach((control) => { control.disabled = false; });
    if (method !== "GET") revealResult();
  }
}

function confirm(approved) {
  if (!currentRun?.confirmation_token) return;
  requestRun("/api/runs/" + currentRun.run_id + "/confirm", "POST", {
    confirmation_token: currentRun.confirmation_token,
    approved,
  });
}

view.scenario.addEventListener("change", showScenario);
view.exercise.addEventListener("submit", (event) => {
  event.preventDefault();
  requestRun("/api/runs", "POST", { scenario: view.scenario.value, request: view.request.value.trim() });
});
view.approve.addEventListener("click", () => confirm(true));
view.reject.addEventListener("click", () => confirm(false));
view.reconcile.addEventListener("click", () => {
  if (currentRun) requestRun("/api/runs/" + currentRun.run_id + "/reconcile", "POST");
});

showScenario();
const savedRun = sessionStorage.getItem("orderflow.run");
if (savedRun) requestRun("/api/runs/" + encodeURIComponent(savedRun));
