export const labels = {contract: "特征契约", dataset: "冻结数据集", plan: "验证计划", run: "训练运行", model: "模型制品", batch: "推理批次", review: "评估报告"};
const names = {inserted: "新增记录", cursor: "训练游标", steps: "计划步数", size: "评分行数", epoch: "发布代", coverage: "标签覆盖率", accuracy: "准确率", known: "已知标签", log_loss: "对数损失", train: "训练区", holdout: "留出区", excluded: "排除"};
const state = {ready: "待训练", training: "训练中", complete: "已完成"};
const statusText = {ready: "可训练", single_class: "单一类别", no_train_rows: "无训练标签", insufficient_validation: "验证不足"};
const reasonText = {
  label_not_visible: "标签截止时不可见", feature_channels_missing: "通道未齐备",
  reserved_device_isolated: "预留设备隔离", reserved_outside_validation_interval: "不在验证区间",
  after_train_cutoff: "晚于训练截止",
};

function node(tag, text) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  return element;
}

function button(label, onClick, className = "quiet") {
  const element = node("button", label);
  element.type = "button";
  element.className = className;
  element.addEventListener("click", onClick);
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

function fmt(value, digits = 4) {
  return typeof value === "number" && Number.isFinite(value) ? Number(value.toFixed(digits)).toString() : "—";
}

function pct(value) { return typeof value === "number" ? `${(value * 100).toFixed(1)}%` : "—"; }

function statusBadge(status) {
  const badge = node("span", statusText[status] ?? status ?? "—");
  badge.className = `badge ${status === "ready" ? "ready" : status === "single_class" || status === "no_train_rows" ? "blocked" : "warn"}`;
  return badge;
}

function openButton(open, kind, id, text = "打开") {
  if (!id || !open) return "—";
  return button(text, () => open(kind, id));
}

function renderPlan(target, data, open) {
  target.append(node("p", `计划 ${data.name} · 策略 ${data.policy ?? "rolling-validation-1"} · 预留设备 ${(data.reserved ?? []).join("、")}`));
  target.append(table(
    ["折", "状态", "训练截止", "标签截止", "验证区间", "训练 0/1", "验证", "排除", "冻结数据集"],
    data.folds.map((f) => [
      `${f.key} ${f.name}`, statusBadge(f.status), f.train_cutoff, f.label_cutoff,
      `[${f.validation.start},${f.validation.end})`,
      `${f.train_class_counts?.["0"] ?? 0}/${f.train_class_counts?.["1"] ?? 0}`,
      f.counts.holdout, f.counts.excluded,
      openButton(open, "dataset", f.dataset, f.dataset.slice(-8)),
    ])));
  const note = node("p");
  note.className = "note";
  note.textContent = "每折数据集与 /api/datasets 同形，可直接交给 /api/train；被策略排除的预留样本保留向量与标签证据但 usable=false，既有训练入口不会纳入。逐样本纳入/排除依据见各折台账。";
  target.append(note);
  for (const f of data.folds) {
    const details = node("details");
    details.className = "ledger";
    details.append(node("summary", `纳入/排除台账 · ${f.key}（${f.ledger.length} 个清单样本）`));
    details.append(table(
      ["设备", "刻度", "预留", "训练窗", "验证窗", "向量", "所选标签（水位）", "处置", "依据"],
      f.ledger.map((e) => [
        e.asset, e.tick, e.reserved ? "是" : "—", e.in_train_window ? "是" : "—",
        e.in_validation_window ? "是" : "—",
        e.vector_complete ? "齐" : `缺 ${e.missing_channels.join("、")}`,
        e.label ? `${e.label.value}@${e.label.available} ${e.label.id.slice(-10)}` : "不可见",
        e.target === "train" ? "训练" : e.target === "validation" ? "验证" : "排除",
        e.reason ? reasonText[e.reason] ?? e.reason : "—",
      ])));
    target.append(details);
  }
}

function renderCompare(target, data, open) {
  target.append(node("p", `计划 ${data.name} 的各折比较（运行取每折最近一次，模型取其登记制品）`));
  target.append(table(
    ["折", "状态", "训练行", "验证行", "振动 center/scale", "运行", "模型", "验证准确率", "对数损失"],
    data.folds.map((f) => [
      `${f.key} ${f.name}`, statusBadge(f.status), f.counts.train, f.counts.holdout,
      f.run?.stats ? `${fmt(f.run.stats.centers[0], 3)} / ${fmt(f.run.stats.scales[0], 3)}` : "—",
      f.run ? `${f.run.state} ${f.run.id.slice(-8)}${f.run_count > 1 ? `（共${f.run_count}次）` : ""}` : "未训练",
      openButton(open, "model", f.model?.id, f.model ? f.model.id.slice(-8) : "—"),
      pct(f.run?.metrics?.accuracy), fmt(f.run?.metrics?.log_loss, 3),
    ])));
  if (data.overlap?.length) {
    target.append(node("p", "跨折训练样本键 (asset,tick) 重叠："));
    target.append(table(["折对", "共享训练样本数"], data.overlap.map((o) => [`${o.a} ∩ ${o.b}`, o.shared_train_rows])));
  }
  const note = node("p");
  note.className = "note";
  note.textContent = data.guidance ?? "各折归一化只来自本折训练区；比较指标前先核对边界与标签水位。";
  target.append(note);
}

function renderCost(target, data) {
  const c = data.cost;
  target.append(node("p", `候选折 ${data.candidate.key} ${data.candidate.name}：状态 ${data.status_label}，` +
    `训练 ${c.train_rows}、验证 ${c.validation_rows}、排除 ${c.excluded_rows}`));
  target.append(table(
    ["已有折", "已有训练行", "与候选共享", "候选训练行"],
    data.overlap.map((o) => [o.key, o.existing_train_rows, o.shared_train_rows, o.candidate_train_rows])));
  const facts = node("dl");
  facts.className = "facts";
  for (const [key, label] of [
    ["total_feature_cells", "总特征格运算"], ["gradient_feature_cells", "梯度更新格"],
    ["fit_feature_cells", "归一化拟合格"], ["materialize_feature_cells", "时点物化格"],
    ["score_feature_cells", "验证打分格"], ["planned_updates", "计划更新次数"]]) {
    const box = node("div");
    box.append(node("dt", label), node("dd", String(c[key])));
    facts.append(box);
  }
  target.append(facts);
  const note = node("p");
  note.className = "note";
  note.textContent = data.rerun.note + (data.rerun.replaces_existing?.identity_changed
    ? `（旧数据集 ${data.rerun.replaces_existing.old_dataset.slice(-10)} → 候选 ${data.rerun.replaces_existing.candidate_dataset.slice(-10)}）` : "");
  target.append(note);
}

export function renderResult(target, data, open) {
  target.replaceChildren();
  if (data === null) return;
  if (data.folds && data.folds[0]?.ledger) return renderPlan(target, data, open);
  if (data.kind === "validation-compare" || (data.folds && data.folds[0]?.run !== undefined)) {
    return renderCompare(target, data, open);
  }
  if (data.kind === "validation-cost" || data.cost) return renderCost(target, data);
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
  const kinds = {signals: ["contract", "dataset"], validation: ["plan"], training: ["run", "model"], serving: ["batch", "review"]}[stage];
  const rows = kinds.flatMap((kind) => catalog[kind].map((item) => {
    const button = node("button", "打开");
    button.className = "quiet";
    button.setAttribute("aria-label", `打开${labels[kind]} ${item.id.slice(-8)}`);
    button.addEventListener("click", () => open(kind, item.id));
    let context = item.name ?? state[item.state] ?? (item.metrics ? `标签水位 ${item.label_cutoff}` : "—");
    if (kind === "plan" && item.fold_count) {
      context = `${item.name} · ${item.fold_count} 折（${(item.statuses ?? []).map((s) => statusText[s] ?? s).join("/")}）`;
    }
    if (item.release) context = `${item.release.lane} · 第 ${item.release.epoch} 代`;
    if (item.validation) context = `准确率 ${(item.validation.accuracy * 100).toFixed(1)}%`;
    return [labels[kind], item.id.slice(-12), context, button];
  }));
  target.replaceChildren(rows.length ? table(["类型", "记录后缀", "摘要", "查看"], rows) : node("p", "当前阶段还没有保存记录。"));
}
