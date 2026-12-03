export const labels = {contract: "特征契约", dataset: "冻结数据集", run: "训练运行", model: "模型制品", batch: "推理批次", review: "评估报告"};
const names = {inserted: "新增记录", cursor: "训练游标", steps: "计划步数", size: "评分行数",
  scored: "实际评分", rejected: "拒绝行数", epoch: "发布代", coverage: "标签覆盖率",
  accuracy: "准确率", known: "已知标签", log_loss: "对数损失", train: "训练区", holdout: "留出区", excluded: "排除"};
const state = {ready: "待训练", training: "训练中", complete: "已完成"};
const routeNames = {legacy: "旧版", switched: "新版", fallback: "回落旧版"};

function node(tag, text) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  return element;
}

function missingText(missing) {
  if (missing === undefined || missing === null) return "";
  if (typeof missing === "string") return missing;
  return missing.map((item) => (typeof item === "string" ? item : `${item.channel}（${item.reason}）`)).join("、");
}

function routeText(row) {
  if (row.status === "rejected") return `拒绝 · ${row.reason ?? ""}`;
  if (!row.route) return "";
  const base = routeNames[row.route.mode] ?? row.route.mode;
  return `${base} · 第 ${row.route.epoch} 代`;
}

function table(headers, rows) {
  const scroll = node("div");
  scroll.className = "scroll";
  const output = node("table"), head = output.createTHead().insertRow(), body = output.createTBody();
  for (const label of headers) head.append(node("th", label));
  for (const values of rows) {
    const row = body.insertRow();
    for (const value of values) {
      const cell = row.insertCell();
      if (value instanceof Node) cell.append(value);
      else cell.textContent = value ?? "—";
    }
  }
  scroll.append(output);
  return scroll;
}

export function renderResult(target, data) {
  target.replaceChildren();
  if (data === null) return;
  const metrics = data.metrics ?? data.holdout?.metrics ?? data.validation ?? {};
  const fields = {...data, ...data.counts, ...metrics};
  const facts = node("dl");
  facts.className = "facts";
  for (const [key, label] of Object.entries(names)) {
    const value = fields[key];
    if (typeof value !== "number") continue;
    const display = ["coverage", "accuracy"].includes(key) ? `${(value * 100).toFixed(1)}%` : Number(value.toFixed(4));
    const box = node("div");
    box.append(node("dt", label), node("dd", display));
    facts.append(box);
  }
  if (facts.childElementCount) target.append(facts);
  const rows = data.rows ?? data.holdout?.rows ?? data.details?.rows;
  if (rows?.length) {
    target.append(table(["设备", "取样刻度", "概率", "标签或缺失", "路由"], rows.slice(0, 12).map((r) =>
      [r.asset, r.tick, r.probability?.toFixed(5),
       r.label?.value ?? (missingText(r.missing) || "—"), routeText(r)])));
  } else if (data.evidence?.length) {
    target.append(table(["通道", "观测", "到达", "数值"], data.evidence.map((r) => [
      r.channel, r.observed, r.available ?? "—", r.value ?? (r.binding ? "绑定转换" : "—")])));
  }
  const details = node("details");
  details.open = target.childElementCount === 0;
  details.append(node("summary", "完整记录"), node("pre", JSON.stringify(data, null, 2)));
  target.append(details);
}

export function renderCatalog(target, catalog, stage, open) {
  const kinds = {signals: ["contract", "dataset"], training: ["run", "model"], serving: ["batch", "review"]}[stage];
  const rows = kinds.flatMap((kind) => catalog[kind].map((item) => {
    const button = node("button", "打开");
    button.className = "quiet";
    button.setAttribute("aria-label", `打开${labels[kind]} ${item.id.slice(-8)}`);
    button.addEventListener("click", () => open(kind, item.id));
    let context = item.name ?? state[item.state] ?? (item.metrics ? `标签水位 ${item.label_cutoff}` : "—");
    if (item.release) context = `${item.release.lane} · 第 ${item.release.epoch} 代`;
    if (item.validation) context = `准确率 ${(item.validation.accuracy * 100).toFixed(1)}%`;
    if (item.scored !== undefined) context = `评分 ${item.scored} · 拒绝 ${item.rejected}`;
    return [labels[kind], item.id.slice(-12), context, button];
  }));
  if (stage === "training") {
    for (const item of catalog.migrations ?? []) {
      const status = item.withdrawn_epoch === null ? `切换中（第 ${item.generation} 代）` : `已撤回于第 ${item.withdrawn_epoch} 代`;
      rows.push(["设备切换", `${item.lane} · ${item.asset}`, status, "—"]);
    }
  }
  target.replaceChildren(rows.length ? table(["类型", "记录后缀", "摘要", "查看"], rows) : node("p", "当前阶段还没有保存记录。"));
}
