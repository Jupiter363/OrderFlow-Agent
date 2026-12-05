const view = Object.fromEntries(
  [...document.querySelectorAll("[id]")].map((element) => [element.id, element]),
);
const panel = document.querySelector(".case-panel");
const scenarioNotes = {
  eligible: "普通商品已付款 72 小时，尚未发货。等你确认后才会退款。",
  response_timeout: "退款服务会收到请求并入账，Agent 需要另行查账才能确认结果。",
  missing_evidence: "物流状态缺失。观察证据不足时流程停在哪里。",
  permission_denied: "当前演练身份不拥有这笔订单。",
  threshold_boundary: "付款时间恰好 48 小时。R001 要求严格超过 48 小时。",
  preorder: "预售商品不适用普通商品规则 R001。",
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
  order_status: ["查单完成", "success"],
  needs_clarification: ["待澄清请求", "attention"],
  processing: ["可继续运行", "attention"],
};
const currency = new Intl.NumberFormat("zh-CN", { style: "currency", currency: "CNY" });
let currentRun = null;
let busy = false;

function showScenario() {
  view["scenario-note"].textContent = scenarioNotes[view.scenario.value];
}

function makeListEntry({ heading, detail }) {
  const item = document.createElement("li");
  if (heading) {
    const label = document.createElement("strong");
    label.textContent = heading;
    item.append(label);
  }
  item.append(document.createTextNode(detail));
  return item;
}

function renderRun(run) {
  currentRun = run;
  const { order, status } = run;
  const [statusLabel, tone] = statuses[status] ?? [status, "neutral"];

  view["case-heading"].textContent = order?.order_id ?? "订单任务";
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

  const quote = status === "awaiting_confirmation" && Boolean(run.confirmation_token);
  const mayReconcile = ["pending_reconciliation", "processing"].includes(status);
  view.approve.hidden = !quote;
  view.approve.textContent = quote && order ? "确认退款 " + currency.format(order.amount_cents / 100) : "确认退款";
  view.reject.hidden = !quote;
  view.reconcile.hidden = !mayReconcile;
  view.reconcile.textContent = status === "processing" ? "继续运行" : "查询退款状态";
  view.actions.hidden = !quote && !mayReconcile;
  view.record.hidden = false;
  view.trace.replaceChildren(...run.events.map(({ node, message }) => makeListEntry({ heading: node, detail: message })));
  const evidence = run.evidence.map(({ source, detail }) => makeListEntry({ heading: source, detail }));
  view.evidence.replaceChildren(...(evidence.length ? evidence : [makeListEntry({ detail: "当前没有可展示的证据。" })]));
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
