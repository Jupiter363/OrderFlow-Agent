const view = Object.fromEntries(
  [...document.querySelectorAll("[id]")].map((element) => [element.id, element]),
);
const catalog = document.querySelector(".lab-catalog");
const labRows = new Map();
let currentLab = null;
let running = false;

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
  const entry = document.createElement("li");
  entry.className = "lab-entry";
  const description = document.createElement("div");
  const title = document.createElement("h3");
  const summary = document.createElement("p");
  const stages = document.createElement("p");
  stages.className = "lab-stage";
  title.textContent = lab.title;
  summary.textContent = lab.summary;
  stages.textContent = "路线图阶段 " + lab.stages.join("、");
  description.append(title, summary, stages);

  const actions = document.createElement("div");
  actions.className = "lab-entry-action";
  const button = document.createElement("button");
  button.className = "primary";
  button.type = "button";
  button.textContent = "运行实验";
  button.dataset.labId = lab.id;
  button.setAttribute("aria-label", "运行实验 " + lab.title);
  button.addEventListener("click", () => runLab(lab));
  const status = document.createElement("p");
  status.className = "lab-entry-state";
  status.hidden = true;
  actions.append(button, status);
  entry.append(description, actions);
  labRows.set(lab.id, { button, status });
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
  view["lab-result"].setAttribute("aria-busy", "true");
  view["lab-result-title"].textContent = lab.title;
  view["lab-result-note"].textContent = "正在执行检查…";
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
    view["lab-result"].setAttribute("aria-busy", "false");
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
  target.focus();
  target.scrollIntoView({ block: "nearest", behavior: "instant" });
});

loadCatalog();
