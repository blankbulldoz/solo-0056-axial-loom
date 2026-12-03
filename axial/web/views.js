export const labels = {contract: "特征契约", dataset: "冻结数据集", run: "训练运行", model: "模型制品", batch: "推理批次", review: "评估报告"};
const names = {inserted: "新增记录", cursor: "训练游标", steps: "计划步数", size: "评分行数", epoch: "发布代", coverage: "标签覆盖率", accuracy: "准确率", known: "已知标签", log_loss: "对数损失", train: "训练区", holdout: "留出区", excluded: "排除", rows_scanned: "本轮扫描评分行", rows_touched: "实际受影响评分行", rows_untouched: "沿用封存的评分行", revisions_visible: "可见标签修订", distinct_revisions: "涉及不同标签编号", cutoff_before: "上一版水位", cutoff_after: "本轮水位"};
const state = {ready: "待训练", training: "训练中", complete: "已完成"};
const changeNames = {first_known: "未知→首现", revised: "修订胜出", withdrawn: "标签撤回"};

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
  if (data.advance) {
    const advance = data.advance;
    target.append(node("h3", "本轮推进证据"));
    const facts = node("dl");
    facts.className = "facts";
    for (const [key, label] of Object.entries(names)) {
      const value = advance[key];
      if (typeof value !== "number") continue;
      const box = node("div");
      box.append(node("dt", label), node("dd", value));
      facts.append(box);
    }
    target.append(facts);
    if (advance.changes.length) {
      target.append(table(["设备", "刻度", "变动", "旧标签", "新标签", "说明"], advance.changes.map((change) =>
        [change.asset, change.tick, `${changeNames[change.kind]}${change.flipped ? "（翻转）" : ""}${change.late ? "（迟到修订）" : ""}`,
         change.old ? `${change.old.id}=${change.old.value}` : "未知",
         change.new ? `${change.new.id}=${change.new.value}` : "未知", change.note])));
    }
    if (advance.unapplied_revisions.length) {
      target.append(node("h3", "写入但未生效的标签修订"));
      target.append(table(["设备", "刻度", "落败修订", "现行标签", "原因"], advance.unapplied_revisions.map((item) =>
        [item.asset, item.tick, `${item.revision.id}（时点 ${item.revision.available}）`,
         `${item.winner.id}（时点 ${item.winner.available}）`, item.reason])));
    }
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
    return [labels[kind], item.id.slice(-12), context, button];
  }));
  target.replaceChildren(rows.length ? table(["类型", "记录后缀", "摘要", "查看"], rows) : node("p", "当前阶段还没有保存记录。"));
}
