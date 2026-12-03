export const labels = {contract: "特征契约", dataset: "冻结数据集", run: "训练运行", model: "模型制品", batch: "推理批次", queue_batch: "合批轮次", review: "评估报告"};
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
  // /api/score 的非 2xx 响应经 app.js 包成 {error, details: 票据结果}。
  const ticket = data?.details?.outcome ? data.details : data;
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

  if (ticket.outcome === "scored") {
    const score = node("dl");
    score.className = "facts";
    const cells = [
      ["发布通道", ticket.release?.lane ?? "—"],
      ["实际发布代", ticket.release?.epoch ?? "—"],
      ["模型制品", ticket.release?.model ? ticket.release.model.slice(-10) : "—"],
      ["概率", typeof ticket.probability === "number" ? ticket.probability.toFixed(5) : "—"],
      ["二元决定", ticket.decision ?? "—"],
      ["排队等待秒", typeof ticket.waited_seconds === "number" ? ticket.waited_seconds.toFixed(3) : "—"],
    ];
    for (const [label, value] of cells) {
      const box = node("div");
      box.append(node("dt", label), node("dd", String(value)));
      score.append(box);
    }
    target.append(score);
  } else if (ticket.outcome === "missing" && ticket.missing?.length) {
    const notice = node("p");
    notice.className = "hint";
    notice.textContent = `缺少通道：${ticket.missing.join("、")}；以下为已保留的特征来源证据。`;
    target.append(notice);
  } else if (ticket.outcome === "timeout") {
    const notice = node("p");
    notice.className = "hint";
    notice.textContent = `该单样本在预算 ${ticket.budget_seconds} 秒内未等到发车，结果为超时；同轮其他请求不受影响。`;
    target.append(notice);
  }

  const rows = ticket.rows ?? ticket.holdout?.rows ?? data.rows ?? data.holdout?.rows ?? data.details?.rows;
  if (rows?.length) {
    target.append(table(["设备", "取样刻度", "概率", "标签或缺失"], rows.slice(0, 12).map((r) =>
      [r.asset, r.tick, r.probability?.toFixed(5), r.label?.value ?? (r.missing?.join("、") || "—")])));
  } else if (ticket.evidence?.length) {
    target.append(table(["通道", "观测", "到达", "数值"], ticket.evidence.map((r) => [r.channel, r.observed, r.available, r.value])));
  }
  const details = node("details");
  details.open = target.childElementCount === 0;
  details.append(node("summary", "完整记录"), node("pre", JSON.stringify(data, null, 2)));
  target.append(details);
}

export function renderCatalog(target, catalog, stage, open) {
  const kinds = {signals: ["contract", "dataset"], training: ["run", "model"], serving: ["queue_batch", "batch", "review"]}[stage];
  const rows = kinds.flatMap((kind) => catalog[kind].map((item) => {
    const button = node("button", "打开");
    button.className = "quiet";
    button.setAttribute("aria-label", `打开${labels[kind]} ${item.id.slice(-8)}`);
    button.addEventListener("click", () => open(kind, item.id));
    let context = item.name ?? state[item.state] ?? (item.metrics ? `标签水位 ${item.label_cutoff}` : "—");
    if (kind === "queue_batch") {
      const counts = item.counts ?? {};
      context = `${item.lane} · ${item.size} 张票 · 评分 ${counts.scored ?? 0}`
        + ` / 缺值 ${counts.missing ?? 0} / 超时 ${counts.timeout ?? 0} · ${item.reason === "deadline" ? "预算发车" : "满批发车"}`;
    }
    if (item.release) context = `${item.release.lane} · 第 ${item.release.epoch} 代`;
    if (item.validation) context = `准确率 ${(item.validation.accuracy * 100).toFixed(1)}%`;
    return [labels[kind], item.id.slice(-12), context, button];
  }));
  target.replaceChildren(rows.length ? table(["类型", "记录后缀", "摘要", "查看"], rows) : node("p", "当前阶段还没有保存记录。"));
}
