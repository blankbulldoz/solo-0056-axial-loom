const sample = {asset: "spindle-1", tick: 20};
const lane = "line";

export const stages = {
  signals: {
    signals: ["导入信号", "同时记录采集刻度和到达刻度。相同编号只允许重送相同内容。", (d) => ({signals: d?.signals.slice(0, 3) ?? []})],
    labels: ["导入标签修订", "修订按到达刻度生效，既有评分仍保留当时的概率。", (d) => ({labels: d?.labels.slice(0, 2) ?? []})],
    contracts: ["登记特征契约", "按请求顺序登记特征。时点取数只在各自窗口中查找。", (d) => d?.contract ?? {name: "spindle-baseline", channels: [{name: "vibration", window: 4}]}],
    probe: ["探查时点向量", "比较取样刻度与知晓刻度，可列出实际使用的观测。", (_, c) => ({contract: latest(c, "contract"), sample})],
    datasets: ["冻结训练数据集", "切分刻度划分训练和留出区，先从样例填入显式样本列表。", (d, c) => ({name: "spindle-trial", contract: latest(c, "contract"), split: d?.split ?? 130, label_cutoff: d?.label_cutoff ?? 200, samples: d?.samples ?? []})],
  },
  training: {
    train: ["建立训练计划", "使用已冻结数据的训练区计算归一化参数；可选 schedule 安排多段学习率。", (_, c) => ({dataset: latest(c, "dataset"), steps: 120, rate: 0.15, threshold: 0.5})],
    advance: ["推进训练", "用当前游标推进。多次推进或一次完成的结果一致。", (_, c) => {const run = c?.run.find((row) => row.state !== "complete"); return {run: run?.id ?? "", expected_cursor: run?.cursor ?? 0, count: 120};}],
    fork: ["派生分叉运行", "从已完成父运行指定已走过的步数分叉；省略 rate 沿用父学习率安排，携带 rate 则从分叉步起换学习率。", (_, c) => {const run = c?.run.find((row) => row.state === "complete"); return {parent: run?.id ?? "", at: 40, steps: 80};}],
    replay: ["重建训练前缀", "确定性重算已走过步数的权重，并返回逐段血缘依据；祖先缺失时说明证据不足。", (_, c) => ({run: latest(c, "run"), step: 40})],
    models: ["登记模型", "登记完成训练的运行，保留留出评估、编码参数和可追查的训练前缀。", (_, c) => ({run: c?.run.find((row) => row.state === "complete")?.id ?? ""})],
    publish: ["发布模型", "通道准确率要求与本次预期发布代同时生效。", (_, c) => ({lane, expected: epoch(c), model: latest(c, "model")})],
    restore: ["回退发布", "使用通道历史中的某一代创建新的发布代。", (_, c) => ({lane, expected: epoch(c), epoch: 1})],
  },
  serving: {
    infer: ["发出一批评分", "全批使用同一发布代。任一行缺少必需通道时整批拒绝。", (d, c) => ({lane, expected: epoch(c), samples: d?.evidence_samples ?? [sample]})],
    review: ["按标签水位评估", "只读取原评分，按指定水位选择当时可见的标签修订。", (_, c) => ({batch: latest(c, "batch"), label_cutoff: 183})],
  },
};

function latest(catalog, kind) { return catalog?.[kind][0]?.id ?? ""; }
function epoch(catalog) { return catalog?.lanes.find((item) => item.name === lane)?.current?.epoch ?? 0; }
