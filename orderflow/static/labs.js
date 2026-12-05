const view = Object.fromEntries(
  [...document.querySelectorAll("[id]")].map((element) => [element.id, element]),
);
const catalog = document.querySelector(".lab-catalog");
const labRows = new Map();
let currentLab = null;
let running = false;

const lessons = {
  "runtime-contract": {
    question: "Agent 什么时候可以从查单转到退款？",
    observe: "先看待确认时的 0 笔入账。再核对实验中另一任务的确认凭据是否被拒绝，以及重复转人工是否只生成一张单。",
    chat: { lesson: "approval", label: "在对话里观察确认" },
  },
  "prompt-contract": {
    question: "工具返回的备注可以直接当成退款依据吗？",
    observe: "对照实验里的可用建议和被拒建议。找出带订单与规则引用的方案，再看为什么来自普通备注的引用无法通过校验。",
  },
  paradigms: {
    question: "同一笔订单，直接回答、调用工具和走流程有什么差别？",
    observe: "比较三种做法留下的证据，并核对为什么刚好付款 48 小时与超过 48 小时会得到不同结论。",
    chat: { lesson: "route", label: "先试只读查单" },
  },
  "mcp-tools": {
    question: "只读 MCP 服务能做什么，需要把什么权限留在外面？",
    observe: "在真实的本地 stdio 会话中，比较工具返回与资源内容。核对可用工具列表，试读夹具范围外的订单会被拒绝。",
  },
  memory: {
    question: "历史记忆和当前物流冲突时，Agent 应该信谁？",
    observe: "观察独立夹具选出的物流状态。再看记忆修订、删除和过期后保留了什么，以及字符预算优先留下哪些证据。",
  },
  "rule-evidence": {
    question: "退款结论到底引用了哪一版规则？",
    observe: "在对话里找订单与规则引用。实验再比对新旧规则版本和预售的独立条款，核对报价中的证据编号能否找回。",
    chat: { lesson: "context", label: "在对话里查引用" },
  },
  "plan-verifier": {
    question: "物流证据缺失与两份证据冲突，应该同样处理吗？",
    observe: "先在对话中看冲突为什么停住。独立实验对比缺失时的一次补查、补查预算耗尽和冲突时停止三种结果。",
    chat: { lesson: "planning", label: "在对话里看证据冲突" },
  },
  "a2a-handoff": {
    question: "策略 Agent 已处理委派，回执却丢了，怎样找回原任务？",
    observe: "核对恢复前后的委派、任务与产物编号。再比较本地基线与本地 A2A 分工的规则证据是否一致。",
  },
  "tool-sft": {
    question: "小模型能不能通过训练更会选只读工具？",
    observe: "在合成样本上比较基线与低秩更新后的留出集结果。工具准确率之外，也看无权限时是否选了越界工具。",
  },
  "eval-trace": {
    question: "Agent 说退款完成，怎样用证据判断它做对了？",
    observe: "查看版本化用例如何把状态、执行轨迹和账本合在一起验收。重点对照确认前的零写入和超时后的单笔入账。",
  },
  "release-recovery": {
    question: "回滚以后，已开始的退款还能按原操作对账吗？",
    observe: "对话先演示单次对账。独立实验比较新任务和旧任务的发布版本，再核对恢复后是否沿用原退款操作。",
    chat: { lesson: "recovery", label: "先看超时对账" },
  },
};

async function requestJson(path, method = "GET") {
  const response = await fetch(path, { method });
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}));
    throw new Error(typeof problem.detail === "string" ? problem.detail : "服务暂时无法完成请求。");
  }
  return response.json();
}

function errorMessage(error) {
  return error instanceof TypeError || error instanceof SyntaxError
    ? "暂时无法读取实验服务，请重试。" : error.message;
}

function makeLabEntry(lab) {
  const lesson = lessons[lab.id];
  const entry = document.createElement("li");
  entry.className = "lab-entry";

  const overview = document.createElement("div");
  overview.className = "lab-overview";
  const stages = document.createElement("p");
  stages.className = "lab-stage";
  stages.textContent = "阶段 " + lab.stages.join("、") + " · " + lab.title;
  const question = document.createElement("h3");
  question.textContent = lesson?.question ?? lab.title;
  const target = document.createElement("p");
  target.className = "lab-observation";
  target.textContent = lesson?.observe ?? lab.summary;
  overview.append(stages, question, target);

  const actions = document.createElement("div");
  actions.className = "lab-entry-action";
  if (lesson?.chat) {
    const anchor = document.createElement("a");
    anchor.className = "lesson-link";
    anchor.href = "/?lesson=" + encodeURIComponent(lesson.chat.lesson);
    anchor.textContent = lesson.chat.label;
    actions.append(anchor);
  }

  const button = document.createElement("button");
  button.className = "secondary";
  button.type = "button";
  button.textContent = "运行实验";
  button.dataset.labId = lab.id;
  button.setAttribute("aria-label", "运行实验 " + lab.title);
  button.addEventListener("click", () => runLab(lab));
  const status = document.createElement("p");
  status.className = "lab-entry-state";
  status.hidden = true;
  actions.append(button, status);
  entry.append(overview, actions);
  labRows.set(lab.id, { entry, button, status });
  return entry;
}

async function loadCatalog() {
  catalog.setAttribute("aria-busy", "true");
  view["lab-list-message"].dataset.error = "false";
  view["lab-list-message"].textContent = "正在加载实验列表…";
  view["lab-list-message"].hidden = false;
  view["lab-list-retry"].hidden = true;
  try {
    const labs = await requestJson("/api/labs");
    labRows.clear();
    view["lab-list"].replaceChildren(...labs.map(makeLabEntry));
    view["lab-list-message"].hidden = labs.length > 0;
    view["lab-list-message"].textContent = "当前没有可运行的实验。";
  } catch (error) {
    view["lab-list-message"].dataset.error = "true";
    view["lab-list-message"].textContent = errorMessage(error);
    view["lab-list-retry"].hidden = false;
  } finally {
    catalog.setAttribute("aria-busy", "false");
  }
}

function setStatus(label, tone = "neutral") {
  view["lab-status"].textContent = label;
  view["lab-status"].dataset.tone = tone;
  const row = labRows.get(currentLab?.id);
  if (row) {
    row.status.textContent = label;
    row.status.dataset.tone = tone;
    row.status.hidden = false;
  }
}

function focusResult() {
  const heading = view["lab-result-title"];
  heading.focus({ preventScroll: true });
  const bounds = heading.getBoundingClientRect();
  if (bounds.top < 0 || bounds.bottom > window.innerHeight) {
    view["lab-result"].scrollIntoView({ block: "start", behavior: "instant" });
  }
}

function renderChecks(result) {
  const checks = Object.entries(result.checks);
  const passedCount = checks.filter(([, passed]) => passed).length;
  view["lab-result-note"].textContent = checks.length
    ? passedCount + " / " + checks.length + " 项检查通过。"
    : "本次实验没有返回检查项。";
  view["lab-result-note"].hidden = false;
  view["lab-checks"].hidden = checks.length === 0;
  view["lab-checks"].replaceChildren(...checks.map(([name, passed]) => {
    const item = document.createElement("li");
    item.dataset.passed = String(passed);
    const label = document.createElement("span");
    label.textContent = name.replace(/[_-]+/g, " ");
    const status = document.createElement("span");
    status.textContent = passed ? "通过" : "未通过";
    item.append(label, status);
    return item;
  }));
  view["lab-output"].textContent = JSON.stringify(result.details, null, 2);
  view["lab-details"].hidden = false;
  setStatus(result.passed ? "通过" : "未通过", result.passed ? "success" : "stop");
}

async function runLab(lab) {
  if (running) return;
  running = true;
  currentLab = lab;

  const resultPanel = view["lab-result"];
  labRows.get(lab.id).entry.append(resultPanel);
  resultPanel.hidden = false;
  resultPanel.setAttribute("aria-busy", "true");
  view["lab-result-title"].textContent = lab.title;
  view["lab-result-note"].textContent = "正在执行本节检查…";
  view["lab-result-note"].hidden = false;
  view["lab-result-actions"].hidden = true;
  view["lab-error"].hidden = true;
  view["lab-checks"].hidden = true;
  view["lab-details"].hidden = true;
  view["lab-details"].open = false;
  setStatus("运行中", "attention");
  focusResult();
  labRows.forEach(({ button }) => { button.disabled = true; });

  try {
    const result = await requestJson("/api/labs/" + encodeURIComponent(lab.id) + "/run", "POST");
    renderChecks(result);
  } catch (error) {
    view["lab-error"].textContent = errorMessage(error);
    view["lab-error"].hidden = false;
    view["lab-result-note"].hidden = true;
    setStatus("请求失败", "stop");
  } finally {
    running = false;
    resultPanel.setAttribute("aria-busy", "false");
    view["lab-result-actions"].hidden = false;
    labRows.forEach(({ button }) => { button.disabled = false; });
  }
}

view["lab-list-retry"].addEventListener("click", loadCatalog);
view["lab-retry"].addEventListener("click", () => {
  if (currentLab) runLab(currentLab);
});
view["lab-back"].addEventListener("click", () => {
  const target = labRows.get(currentLab?.id)?.button ?? view["lab-list-title"];
  target.focus({ preventScroll: true });
  target.scrollIntoView({ block: "nearest", behavior: "instant" });
});

loadCatalog();
