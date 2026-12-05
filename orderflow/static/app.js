import { amount, describeStep, factLabel, presets, scenarioNotes, statuses } from "./trace.js";

const view = Object.fromEntries(
  [...document.querySelectorAll("[id]")].map((element) => [element.id, element]),
);
const storageKey = "orderflow.run";
const labKey = new URLSearchParams(location.search).get("lesson");
const preset = Object.hasOwn(presets, labKey) ? presets[labKey] : null;
const timeline = [];
const traceRail = view.trace.closest(".trace-rail");
let currentRun = null;
let stream = null;
let selectedStep = -1;
let followLatest = true;
let loadingSavedRun = false;

function setSavedRun(id) {
  try {
    if (id) sessionStorage.setItem(storageKey, id);
    else sessionStorage.removeItem(storageKey);
  } catch {
    // Storage can be disabled in some browser profiles.
  }
}

function getSavedRun() {
  try {
    return sessionStorage.getItem(storageKey);
  } catch {
    return null;
  }
}

function fillRequest(request) {
  view.request.value = request;
  view.request.focus();
}

function showScenario() {
  view["scenario-note"].textContent = scenarioNotes[view.scenario.value] ?? "";
}

function appendMessage(role, message) {
  if (!message) return;
  const item = document.createElement("div");
  item.className = "chat-message";
  item.dataset.role = role;
  const speaker = document.createElement("strong");
  speaker.className = "chat-speaker";
  speaker.textContent = role === "user" ? "你" : "OrderFlow";
  const content = document.createElement("p");
  content.className = "chat-content";
  content.textContent = message;
  item.append(speaker, content);
  view.conversation.append(item);
  const transcript = view.conversation.closest(".chat-transcript");
  transcript.scrollTop = transcript.scrollHeight;
  view["conversation-empty"].hidden = true;
}

function setStatus(label, tone = "neutral") {
  view["case-status"].textContent = label;
  view["case-status"].dataset.tone = tone;
}

function updateControls() {
  const busy = stream != null || loadingSavedRun;
  view.exercise.setAttribute("aria-busy", busy ? "true" : "false");
  for (const control of [view.send, view.scenario, view.reset, view.approve, view.reject, view.reconcile]) {
    control.disabled = busy;
  }
  view["next-step"].disabled = !stream?.queue.length;
  view["next-step"].hidden = !view.guided.checked;
  if (view["follow-live"]) view["follow-live"].hidden = followLatest || timeline.length === 0;
  if (view["composer-hint"] && !preset) {
    view["composer-hint"].textContent = stream?.finished
      ? "查看完余下节点后，可以继续对话。"
      : busy ? "Agent 正在处理本次请求。" : "发送一条新请求会开始独立演练。";
  }
}

function clearRun() {
  currentRun = null;
  view.summary.hidden = true;
  view["order-facts"].hidden = true;
  view["capability-facts"].hidden = true;
  view["capability-facts"].replaceChildren();
  view.actions.hidden = true;
  view["quote-proof"].hidden = true;
  view["operation-row"].hidden = true;
  if (view.record) view.record.hidden = true;
  view["refund-count"].textContent = "0";
  view["run-id"].textContent = "";
  view["operation-id"].textContent = "";
  view["case-heading"].textContent = "对话";
  setStatus("未运行");
}

function renderFields(container, fields) {
  const pairs = fields.filter(([, value]) => value != null && value !== "").map(([label, value]) => {
    const field = document.createElement("div");
    field.className = "stage-field";
    const term = document.createElement("dt");
    term.textContent = label;
    const detail = document.createElement("dd");
    detail.textContent = value;
    field.append(term, detail);
    return field;
  });
  container.replaceChildren(...pairs);
}

function renderQuote(quote) {
  view["quote-proof"].hidden = !quote;
  view["quote-proof"].open = false;
  if (!quote) return;
  const expiry = Date.parse(quote.expires_at);
  renderFields(view["quote-fields"], [
    ["退款金额", amount(quote.amount_cents)],
    ["订单版本", quote.order_version],
    ["规则版本", quote.rule_version],
    ["有效期（本地）", Number.isNaN(expiry) ? null : new Date(expiry).toLocaleString("zh-CN")],
    ["绑定的证据", quote.evidence_ids?.join("、")],
  ]);
}

function renderRun(run, { scroll = false } = {}) {
  currentRun = run;
  setSavedRun(run.run_id);
  view["case-heading"].textContent = "对话";
  setStatus(...(statuses[run.status] ?? [run.status, "neutral"]));
  view.summary.textContent = run.message;
  view.summary.hidden = false;
  view["refund-count"].textContent = run.refund_count;
  view["run-id"].textContent = run.run_id;
  view["operation-id"].textContent = run.operation_id ?? "";
  view["operation-row"].hidden = !run.operation_id;
  const order = run.order;
  view["order-facts"].hidden = !order;
  if (order) {
    view.amount.textContent = amount(order.amount_cents);
    view.paid.textContent = order.paid_hours == null ? "待核实" : order.paid_hours + " 小时";
    view.product.textContent = factLabel(order.product_type);
    view.shipping.textContent = factLabel(order.shipment_status);
  }

  const mayConfirm = run.status === "awaiting_confirmation" && Boolean(run.confirmation_token);
  const mayReconcile = ["pending_reconciliation", "processing"].includes(run.status);
  view.approve.hidden = !mayConfirm;
  view.approve.textContent = mayConfirm ? "确认退款 " + amount(run.quote?.amount_cents ?? order?.amount_cents) : "确认退款";
  view.reject.hidden = !mayConfirm;
  view.reconcile.hidden = !mayReconcile;
  view.reconcile.textContent = run.status === "processing" ? "继续运行" : "查询退款状态";
  view.actions.hidden = !mayConfirm && !mayReconcile;
  const capability = run.capability_result;
  view["capability-facts"].hidden = !capability;
  renderFields(view["capability-facts"], capability ? [
    ...capability.facts.map(({ label, value }) => [label, value]),
    ["数据来源", capability.source + " · " + capability.version],
  ] : []);
  renderQuote(run.quote);
  if (view.record) view.record.hidden = false;
  if (view["run-scenario"]) view["run-scenario"].textContent = view.scenario.options[view.scenario.selectedIndex]?.textContent ?? "当前任务";
  if (view["read-tools"]) {
    const tools = run.read_tools ?? [];
    view["read-tools-row"].hidden = !tools.length;
    view["read-tools"].textContent = tools.join("、");
  }
  if (view.evidence) {
    view.evidence.replaceChildren(...run.evidence.map((evidence) => {
      const item = document.createElement("li");
      item.textContent = evidence.source + " · " + evidence.detail;
      return item;
    }));
  }
  if (scroll && matchMedia("(max-width: 860px)").matches) {
    const target = view.actions.hidden ? view.summary : view.actions;
    target.scrollIntoView({ block: "nearest", behavior: "instant" });
  }
}

function clearTimeline() {
  timeline.length = 0;
  selectedStep = -1;
  followLatest = true;
  view.trace.replaceChildren();
  if (view["trace-empty"]) view["trace-empty"].hidden = false;
  view["stage-detail"].hidden = true;
  view["pipeline-status"].textContent = "等待输入";
  updateControls();
}

function selectStep(index, manual = false) {
  const frame = timeline[index];
  if (!frame) return;
  if (manual) followLatest = index === timeline.length - 1;
  selectedStep = index;
  view.trace.querySelectorAll("button").forEach((button, position) => {
    button.setAttribute("aria-pressed", String(position === index));
    button.dataset.state = position === index ? "active" : "done";
  });
  const description = describeStep(frame.event, frame.state, frame.request);
  view["stage-title"].textContent = description.title;
  view["stage-explanation"].textContent = description.explanation;
  renderFields(view["stage-fields"], description.fields);
  view["stage-raw"].textContent = JSON.stringify(description.raw, null, 2);
  view["stage-raw-wrap"].hidden = false;
  view["stage-raw-wrap"].open = false;
  view["stage-detail"].hidden = false;
  updateControls();
}

function appendStep(event, state = {}, request = "") {
  const description = describeStep(event, state, request);
  const index = timeline.push({ event, state, request }) - 1;
  const item = document.createElement("li");
  const button = document.createElement("button");
  button.type = "button";
  button.className = "trace-step";
  button.dataset.node = event.node;
  button.setAttribute("aria-label", description.title);
  button.setAttribute("aria-describedby", "node-note-" + index);
  button.setAttribute("aria-pressed", "false");
  button.dataset.state = "done";
  const sequence = document.createElement("span");
  sequence.className = "step-index";
  sequence.textContent = String(index + 1);
  sequence.setAttribute("aria-hidden", "true");
  const copy = document.createElement("span");
  copy.className = "step-copy";
  const name = document.createElement("strong");
  name.className = "step-name";
  name.textContent = description.title;
  const note = document.createElement("small");
  note.className = "step-note";
  note.id = "node-note-" + index;
  note.textContent = event.message;
  copy.append(name, note);
  button.append(sequence, copy);
  button.addEventListener("click", () => selectStep(index, true));
  item.append(button);
  view.trace.append(item);
  if (view["trace-empty"]) view["trace-empty"].hidden = true;
  if (followLatest || selectedStep < 0) {
    selectStep(index);
    traceRail.scrollTop = traceRail.scrollHeight;
  }
}

function appendPause(run) {
  if (run.status === "awaiting_confirmation") {
    appendStep({ node: "approval_pause", message: "已暂停。等待你决定是否确认退款。" }, run, run.request);
  } else if (run.status === "pending_reconciliation") {
    appendStep({ node: "reconciliation_pause", message: "已暂停。等待查询原操作的账本结果。" }, run, run.request);
  }
}

function pipelineLabel() {
  if (!stream) return;
  if (stream.queue.length && view.guided.checked) {
    view["pipeline-status"].textContent = stream.queue.length + " 步待查看";
  } else {
    view["pipeline-status"].textContent = "接收节点事件";
  }
  updateControls();
}

function showStep(frame) {
  appendStep(frame.event, frame.state, stream.request);
  stream.shown += 1;
}

function finishStream() {
  if (!stream?.result || stream.queue.length) return;
  const run = stream.result;
  stream = null;
  appendPause(run);
  renderRun(run, { scroll: !view.guided.checked });
  view["pipeline-status"].textContent = ["awaiting_confirmation", "pending_reconciliation"].includes(run.status)
    ? "流程已暂停" : "本轮已结束";
  updateControls();
}

function processFrame(frame) {
  if (frame.type === "started") {
    stream.runId = frame.run_id;
    setSavedRun(frame.run_id);
  } else if (frame.type === "step") {
    if (view.guided.checked && stream.shown > 0) stream.queue.push(frame);
    else showStep(frame);
  } else if (frame.type === "result") {
    stream.result = frame.run;
  } else if (frame.type === "error") {
    throw new Error(frame.message || "本次运行中断。");
  }
  pipelineLabel();
}

function nextStep() {
  if (!stream?.queue.length) return;
  showStep(stream.queue.shift());
  pipelineLabel();
  if (stream.finished) finishStream();
}

async function consumeFrames(response) {
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}));
    throw new Error(typeof problem.detail === "string" ? problem.detail : "请求未完成，请检查输入后重试。");
  }
  if (!response.body) throw new Error("浏览器未能读取运行事件。");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let remaining = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      remaining += decoder.decode(value, { stream: !done });
      const lines = remaining.split("\n");
      remaining = lines.pop();
      for (const line of lines) {
        if (line.trim()) processFrame(JSON.parse(line));
      }
      if (done) break;
    }
    if (remaining.trim()) processFrame(JSON.parse(remaining));
  } finally {
    reader.releaseLock();
  }
  if (!stream.result) throw new Error("运行事件连接中断。请刷新查看已保存的任务状态。");
}

async function runAction(path, body, request, { start = false, message } = {}) {
  if (stream || loadingSavedRun) return;
  view.error.hidden = true;
  if (!view.summary.hidden && currentRun) appendMessage("agent", view.summary.textContent);
  if (start) {
    clearTimeline();
    clearRun();
    setSavedRun(null);
  } else {
    view.actions.hidden = true;
    followLatest = true;
  }
  if (message) appendMessage("user", message);
  view.summary.hidden = false;
  view.summary.textContent = "正在运行。可查看右侧节点过程。";
  setStatus("运行中", "active");
  stream = { request, queue: [], shown: 0, result: null, runId: currentRun?.run_id, finished: false };
  pipelineLabel();

  try {
    const params = { method: "POST", headers: { Accept: "application/x-ndjson" } };
    if (body !== undefined) {
      params.headers["Content-Type"] = "application/json";
      params.body = JSON.stringify(body);
    }
    await consumeFrames(await fetch(path, params));
    stream.finished = true;
    if (stream.queue.length) {
      setStatus("等待查看");
      view.summary.textContent = "本轮节点已收到。点击「下一步」继续查看。";
      pipelineLabel();
    }
    finishStream();
  } catch (error) {
    view.error.textContent = error instanceof TypeError ? "暂时无法连接服务，请稍后重试。" : error.message;
    view.error.hidden = false;
    view.summary.hidden = !currentRun;
    if (currentRun) renderRun(currentRun);
    else setStatus("连接中断", "stop");
    view["pipeline-status"].textContent = "运行中断";
    stream = null;
  } finally {
    updateControls();
  }
}

async function restoreRun(id) {
  loadingSavedRun = true;
  updateControls();
  try {
    const response = await fetch("/api/runs/" + encodeURIComponent(id), { cache: "no-store" });
    if (response.status === 404) {
      setSavedRun(null);
      return;
    }
    if (!response.ok) throw new Error("暂时无法读取上一次任务。");
    const run = await response.json();
    view.scenario.value = run.scenario;
    showScenario();
    appendMessage("user", run.request);
    run.events.forEach((event) => appendStep(event, run, run.request));
    appendPause(run);
    renderRun(run);
    view["pipeline-status"].textContent = "已恢复上次过程";
  } catch (error) {
    view.error.textContent = error.message;
    view.error.hidden = false;
  } finally {
    loadingSavedRun = false;
    updateControls();
  }
}

function confirm(approved) {
  if (!currentRun?.confirmation_token) return;
  runAction("/api/live/runs/" + currentRun.run_id + "/confirm", {
    confirmation_token: currentRun.confirmation_token, approved,
  }, currentRun.request, { message: approved ? "确认本次退款方案" : "拒绝本次退款方案" });
}

view.scenario.addEventListener("change", showScenario);
view.exercise.addEventListener("submit", (event) => {
  event.preventDefault();
  const request = view.request.value.trim();
  if (!request || stream || loadingSavedRun) {
    view.request.focus();
    return;
  }
  view.request.value = "";
  runAction("/api/live/runs", { scenario: view.scenario.value, request }, request, { start: true, message: request });
});
view.approve.addEventListener("click", () => confirm(true));
view.reject.addEventListener("click", () => confirm(false));
view.reconcile.addEventListener("click", () => {
  if (!currentRun) return;
  runAction("/api/live/runs/" + currentRun.run_id + "/reconcile", undefined, currentRun.request,
    { message: "查询原退款操作" });
});
view.reset.addEventListener("click", () => {
  if (stream || loadingSavedRun) return;
  setSavedRun(null);
  view.conversation.replaceChildren();
  view["conversation-empty"].hidden = false;
  view.error.hidden = true;
  clearRun();
  clearTimeline();
  fillRequest("");
});
view["next-step"].addEventListener("click", nextStep);
view.guided.addEventListener("change", () => {
  if (!view.guided.checked) {
    while (stream?.queue.length) nextStep();
  }
  pipelineLabel();
  updateControls();
});
view["follow-live"]?.addEventListener("click", () => {
  followLatest = true;
  selectStep(timeline.length - 1);
  traceRail.scrollTop = traceRail.scrollHeight;
});
view.request.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault();
    view.exercise.requestSubmit();
  }
});
document.querySelectorAll("[data-prompt]").forEach((button) => {
  button.addEventListener("click", () => fillRequest(button.dataset.prompt));
});

if (preset) {
  view.request.value = preset.request;
  view.scenario.value = preset.scenario;
  view["composer-hint"].textContent = preset.hint;
}
showScenario();
updateControls();
const savedRun = getSavedRun();
if (savedRun && !preset) restoreRun(savedRun);
