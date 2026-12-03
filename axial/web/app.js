import {stages} from "/forms.js";
import {labels, renderCatalog, renderResult} from "/views.js";

const byId = (id) => document.getElementById(id);
const operation = byId("operation"), payload = byId("payload"), message = byId("message");
let stage = "signals", catalog = null, demo = null, vdemo = null, result = null;

async function request(path, input) {
  const options = input === undefined ? {} : {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(input)};
  const response = await fetch(`/api/${path}`, options);
  const data = await response.json();
  if (!response.ok) throw Object.assign(new Error(data.error), {data});
  return data;
}

function show(text, data, error = false) {
  message.textContent = text;
  message.classList.toggle("error", error);
  result = data;
  byId("copy").disabled = data === null;
  renderResult(byId("result"), data, open);
}

function fill() {
  const [label, description, example] = stages[stage][operation.value];
  byId("description").textContent = description;
  byId("submit").textContent = label;
  payload.value = JSON.stringify(example(demo, catalog, vdemo), null, 2);
}

async function open(kind, id) {
  try { show(labels[kind], await request(`artifact/${kind}/${id}`)); }
  catch (error) { show(error.message, error.data ?? null, true); }
}

function refreshView() {
  if (catalog === null) return;
  byId("lanes").textContent = catalog.lanes.map(({name, current}) =>
    `${name === "line" ? "生产通道" : "验证通道"} · ${current ? `第 ${current.epoch} 代` : "待发布"}`).join("　/　");
  renderCatalog(byId("history"), catalog, stage, open);
}

async function refresh() {
  catalog = await request("catalog");
  refreshView();
}

function selectStage(next) {
  stage = next;
  for (const button of document.querySelectorAll("[data-stage]")) {
    button.setAttribute("aria-pressed", String(button.dataset.stage === stage));
  }
  operation.replaceChildren(...Object.entries(stages[stage]).map(([value, [label]]) => new Option(label, value)));
  fill();
  refreshView();
}

byId("command").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = byId("submit");
  button.disabled = true;
  try {
    let input;
    try { input = JSON.parse(payload.value); }
    catch { throw new Error("请求内容需要是有效的 JSON。"); }
    const selected = operation.value;
    show(`${stages[stage][selected][0]}完成`, await request(selected, input));
    await refresh();
  } catch (error) { show(error.message, error.data ?? null, true); }
  finally { button.disabled = false; }
});

byId("demo").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    demo ??= await request("demo-inputs");
    const signals = await request("signals", {signals: demo.signals});
    const tags = await request("labels", {labels: demo.labels});
    const contract = await request("contracts", demo.contract);
    await refresh();
    selectStage("signals");
    operation.value = "datasets";
    fill();
    payload.value = JSON.stringify({...JSON.parse(payload.value), contract: contract.id}, null, 2);
    show("演示输入已就绪，可以冻结数据集。", {inserted: signals.inserted + tags.inserted});
  } catch (error) { show(error.message, error.data ?? null, true); }
  finally { button.disabled = false; }
});

byId("demo-validation").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    vdemo ??= await request("validation-demo");
    const signals = await request("signals", {signals: vdemo.signals});
    const tags = await request("labels", {labels: vdemo.labels});
    const contract = await request("contracts", vdemo.contract);
    await refresh();
    selectStage("validation");
    operation.value = "validation-plans";
    fill();
    payload.value = JSON.stringify({...vdemo.plan, contract: contract.id}, null, 2);
    show("验证演示已就绪：4 台主轴（含高采样量预留设备 spindle-4）与 3 个折边界已填入，可直接建立计划。",
      {inserted: signals.inserted + tags.inserted, folds: vdemo.plan.folds.length});
  } catch (error) { show(error.message, error.data ?? null, true); }
  finally { button.disabled = false; }
});

byId("copy").addEventListener("click", () => {
  const url = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2)], {type: "application/json"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = `axial-${result.id ?? "evidence"}.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
byId("refresh").addEventListener("click", () => refresh().catch((error) => show(error.message, null, true)));
byId("fill").addEventListener("click", fill);
operation.addEventListener("change", fill);
for (const button of document.querySelectorAll("[data-stage]")) button.addEventListener("click", () => selectStage(button.dataset.stage));
selectStage("signals");
Promise.all([refresh(), request("demo-inputs").then((input) => { demo = input; }),
  request("validation-demo").then((input) => { vdemo = input; })])
  .then(() => fill()).catch((error) => show(error.message, error.data ?? null, true));
