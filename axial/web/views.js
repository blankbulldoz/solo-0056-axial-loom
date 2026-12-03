export const labels = {contract: "特征契约", dataset: "冻结数据集", run: "训练运行", model: "模型制品", batch: "推理批次", review: "评估报告", evidence: "配对证据"};
const names = {inserted: "新增记录", cursor: "训练游标", steps: "计划步数", size: "评分行数", epoch: "发布代", coverage: "标签覆盖率", accuracy: "准确率", known: "已知标签", log_loss: "对数损失", train: "训练区", holdout: "留出区", evaluation: "评估区", excluded: "排除", paired: "共同可评分", active_only: "仅现行可评分", candidate_only: "仅候选可评分", both_unscored: "两侧都缺", labeled: "有标签", correct_lost: "丢失正确行", coverage_loss: "覆盖损失"};
const state = {ready: "待训练", training: "训练中", complete: "已完成"};

function node(tag, text) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  return element;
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
  const metrics = data.metrics?.candidate ?? data.metrics ?? data.holdout?.metrics ?? data.validation ?? {};
  const fields = {...data, ...data.counts, ...metrics};
  if (data.approved !== undefined) fields.approved = data.approved ? 1 : 0;
  const facts = node("dl");
  facts.className = "facts";
  for (const [key, label] of Object.entries(names)) {
    const value = fields[key];
    if (typeof value !== "number") continue;
    const display = ["coverage", "accuracy", "approved", "coverage_loss"].includes(key) ? `${(value * 100).toFixed(1)}%` : Number(value.toFixed(4));
    const box = node("div");
    box.append(node("dt", label), node("dd", display));
    facts.append(box);
  }
  if (facts.childElementCount) target.append(facts);
  if (data.checks?.length) {
    target.append(table(["检查", "实测", "边界", "结果"], data.checks.map((c) => {
      const value = typeof c.value === "number" ? Number(c.value.toFixed(4)) : c.value;
      return [c.code, value, c.limit, c.passed ? "通过" : "未通过"];
    }));
  }
  const rows = data.rows ?? data.holdout?.rows ?? data.details?.rows;
  if (rows?.length) {
    const columns = rows[0]?.active ? ["设备", "取样刻度", "标签", "现行概率", "候选概率"] : ["设备", "取样刻度", "概率", "标签或缺失"];
    target.append(table(columns, rows.slice(0, 16).map((r) => r.active
      ? [r.asset, r.tick, r.label?.value ?? "—", r.active.scored ? r.active.probability?.toFixed(5) : `缺 ${r.active.missing.join("、")}`,
         r.candidate.scored ? r.candidate.probability?.toFixed(5) : `缺 ${r.candidate.missing.join("、")}`]
      : [r.asset, r.tick, r.probability?.toFixed(5), r.label?.value ?? (r.missing?.join("、") || "—")])));
  } else if (data.evidence?.length) {
    target.append(table(["通道", "观测", "到达", "数值"], data.evidence.map((r) => [r.channel, r.observed, r.available, r.value])));
  }
  const details = node("details");
  details.open = target.childElementCount === 0;
  details.append(node("summary", "完整记录"), node("pre", JSON.stringify(data, null, 2)));
  target.append(details);
}

export function renderCatalog(target, catalog, stage, open) {
  const kinds = {signals: ["contract", "dataset"], training: ["run", "model", "evidence"], serving: ["batch", "review"]}[stage];
  const rows = kinds.flatMap((kind) => catalog[kind].map((item) => {
    const button = node("button", "打开");
    button.className = "quiet";
    button.setAttribute("aria-label", `打开${labels[kind]} ${item.id.slice(-8)}`);
    button.addEventListener("click", () => open(kind, item.id));
    let context = item.name ?? state[item.state] ?? (item.metrics ? `标签水位 ${item.label_cutoff}` : "—");
    if (item.release) context = `${item.release.lane} · 第 ${item.release.epoch} 代`;
    if (item.validation) context = `准确率 ${(item.validation.accuracy * 100).toFixed(1)}%`;
    if (item.approved !== undefined) context = `${item.approved ? "通过" : "拦下"} · ${item.lane} · 覆盖损失 ${(item.coverage_loss * 100).toFixed(1)}%`;
    return [labels[kind], item.id.slice(-12), context, button];
  }));
  target.replaceChildren(rows.length ? table(["类型", "记录后缀", "摘要", "查看"], rows) : node("p", "当前阶段还没有保存记录。"));
}
