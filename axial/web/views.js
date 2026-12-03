export const labels = {contract: "特征契约", dataset: "冻结数据集", run: "训练运行", model: "模型制品", batch: "推理批次", review: "评估报告", preview: "更正预览"};
const kindLabels = {"evidence-changed": "观测证据变化", "probability-changed": "概率变化", "decision-flipped": "决策翻转", "became-missing": "变为缺输入"};
const names = {inserted: "新增记录", cursor: "训练游标", steps: "计划步数", size: "评分行数", epoch: "发布代", coverage: "标签覆盖率", accuracy: "准确率", known: "已知标签", log_loss: "对数损失", train: "训练区", holdout: "留出区", excluded: "排除"};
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
  if (data.scope?.candidate_batches && data.conclusion) {
    renderPreview(target, data);
    return;
  }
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
    target.append(table(["设备", "取样刻度", "概率", "标签或缺失"], rows.slice(0, 12).map((r) =>
      [r.asset, r.tick, r.probability?.toFixed(5), r.label?.value ?? (r.missing?.join("、") || "—")])));
  } else if (data.evidence?.length) {
    target.append(table(["通道", "观测", "到达", "数值"], data.evidence.map((r) => [r.channel, r.observed, r.available, r.value])));
  }
  const details = node("details");
  details.open = target.childElementCount === 0;
  details.append(node("summary", "完整记录"), node("pre", JSON.stringify(data, null, 2)));
  target.append(details);
}

export function renderCatalog(target, catalog, stage, open) {
  const kinds = {signals: ["contract", "dataset"], training: ["run", "model"], serving: ["batch", "review", "preview"]}[stage];
  const rows = kinds.flatMap((kind) => catalog[kind].map((item) => {
    const button = node("button", "打开");
    button.className = "quiet";
    button.setAttribute("aria-label", `打开${labels[kind]} ${item.id.slice(-8)}`);
    button.addEventListener("click", () => open(kind, item.id));
    let context = item.name ?? state[item.state] ?? (item.metrics ? `标签水位 ${item.label_cutoff}` : "—");
    if (item.release) context = `${item.release.lane} · 第 ${item.release.epoch} 代`;
    if (item.validation) context = `准确率 ${(item.validation.accuracy * 100).toFixed(1)}%`;
    if (item.scope) context = `候选 ${item.scope.candidate_rows} 行 · 受影响 ${item.scope.affected_rows} 行`;
    return [labels[kind], item.id.slice(-12), context, button];
  }));
  target.replaceChildren(rows.length ? table(["类型", "记录后缀", "摘要", "查看"], rows) : node("p", "当前阶段还没有保存记录。"));
}

function renderPreview(target, data) {
  const {correction, scope, conclusion, rows} = data;
  target.append(table(
    ["扫描批次", "候选批次", "重编码行", "受影响行", "未知结论行"],
    [[scope.batches_scanned, scope.candidate_batches.length, scope.reencoded_rows, scope.affected_rows, scope.unknown_rows]],
  ));
  target.append(node("p", `观测 ${correction.signal.id} 的到达时间 ${correction.available_before} → ${correction.available_after}`));
  if (rows.length) {
    target.append(table(["批次", "设备/刻度", "原证据", "反事实证据", "概率", "决定", "结论"], rows.map((r) => {
      const before = r.original.evidence.find((e) => e.channel === correction.signal.channel)?.id ?? "缺失";
      const after = r.counterfactual.evidence.find((e) => e?.channel === correction.signal.channel)?.id ?? "缺失";
      const kinds = r.change_kinds.map((kind) => kindLabels[kind] ?? kind).join("、") || "无变化";
      return [r.batch.slice(-8), `${r.asset}/${r.tick}`, before, after,
        `${r.original.probability?.toFixed(4) ?? "—"} → ${r.counterfactual.probability?.toFixed(4) ?? "缺输入"}`,
        `${r.original.decision ?? "—"} → ${r.counterfactual.decision ?? "缺输入"}`,
        r.confidence === "unknown" ? `未知：${r.unknown_reasons.join("；")}` : kinds];
    })));
  }
  if (conclusion.decision_flips.length) {
    target.append(node("p", `决策翻转 ${conclusion.decision_flips.length} 条；分类计数：${JSON.stringify(conclusion.kind_counts)}`));
  }
  const details = node("details");
  details.append(node("summary", "完整预览记录（含候选范围与逐行依据）"), node("pre", JSON.stringify(data, null, 2)));
  target.append(details);
}
