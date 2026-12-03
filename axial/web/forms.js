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
  validation: {
    "validation-plans": ["建立前向验证计划", "一次样本清单、贯穿全计划隔离的预留设备，以及各折训练截止/标签截止/验证区间；每折生成可直接训练的冻结数据集和纳入排除台账。", (_, c, v) => v?.plan ? {...v.plan, contract: latest(c, "contract") || v.plan.contract} : {
      name: "spindle-forward-validation", contract: latest(c, "contract"), reserved: ["spindle-4"],
      samples: [{asset: "spindle-1", tick: 20}, {asset: "spindle-4", tick: 120}],
      folds: [{key: "f1", name: "早折", train_cutoff: 100, label_cutoff: 200, validation: {start: 120, end: 180}}]
    }],
    "validation-compare": ["比较各折结果", "汇总计划各折的状态、归一化统计、训练运行、登记模型与预留验证指标，并给出跨折训练集重叠。", (_, c) => ({plan: latest(c, "plan")})],
    "validation-cost": ["估算重叠折重跑成本", "预览新增一个重叠折的纳入排除、与现有折的样本重叠和确定性运算量；不写任何制品。", (_, c, v) => ({plan: latest(c, "plan"), steps: v?.candidate?.steps ?? 160, fold: v?.candidate?.fold ?? {key: "f4", name: "扩展折", train_cutoff: 240, label_cutoff: 360, validation: {start: 300, end: 360}}})],
  },
  training: {
    train: ["建立训练计划", "使用已冻结数据的训练区计算归一化参数。", (_, c) => ({dataset: latest(c, "dataset"), steps: 120, rate: 0.15, threshold: 0.5})],
    advance: ["推进训练", "用当前游标推进。多次推进或一次完成的结果一致。", (_, c) => {const run = c?.run.find((row) => row.state !== "complete"); return {run: run?.id ?? "", expected_cursor: run?.cursor ?? 0, count: 120};}],
    models: ["登记模型", "登记完成训练的运行，保留留出评估和编码参数。", (_, c) => ({run: c?.run.find((row) => row.state === "complete")?.id ?? ""})],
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
