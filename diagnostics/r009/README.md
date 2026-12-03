# R009 · 短窗口模型上线诊断：窗口与阈值的归因（可复查）

本目录是任务 `task/r009-run-z232ed39` 的交付物：基于仓库自带的**演示主轴数据**
（`axial.demo_data.inputs()`，即浏览器「导入演示输入」与 `examples.walkthrough`
使用的同一份确定性数据），登记两个**只在单个通道窗口长度上不同**的契约，
用管线真实训练并登记的**两个制品**，对一份固定评分清单做可复查诊断。

所有结论都由 `run.sh` 一键重建，并由 `verify.py` 的 23 项断言核验；
原始 HTTP 响应、逐请求证据、汇总 JSON/CSV 均在 `evidence/`。

- 复现入口：`bash diagnostics/r009/run.sh`（需要 Python ≥ 3.12；见下文环境说明）
- 断言复查：`python3.12 diagnostics/r009/verify.py`（读取已落盘证据，不依赖服务）
- 本轮运行时间：2026-12-03；`verify: ALL CHECKS PASSED (23 项)`

---

## 1. 一页结论

团队的分歧是「告警变少、评分失败变多，各有多少来自阈值、多少来自窗口」。
在本诊断固定清单（10 条、每条带知识水位）和两个真实制品上，答案可以拆成三个互不混淆的口径：

1. **窗口的覆盖代价是独立且确定的：10 条清单中 2 条（R01、R02）在短契约
   `vibration W=4→2` 下缺 vibration 通道，长契约下均可评分**（覆盖损失 2/10）。
   更关键的是平台批量入口的**整批拒绝语义**：把同一份 10 条清单 POST 到短通道
   `bench`，服务返回 `422 有请求缺少可见通道，全批未发出评分`，**没有任何批次落库，
   该入口对这份清单的最终可用评分为 0**——尽管其中 8 条在特征层本来可评分。
   长通道 `line` 回放同一清单则 `200` 提交全部 10 行。

2. **缩短窗口并没有改变共同可评分请求上的取数结果**：8 条共同集请求在两个契约下
   三个通道选中的观测 `id/observed/available/value` **逐通道完全相同**（0 条变化）。
   这不是巧合，而是选择规则的必然：取数按 `observed DESC, available DESC, id DESC`
   取首项，短窗区间是长窗区间的嵌套子集且下界含端点；短窗内只要有合格行，
   其最高排序行必然也是长窗的最高排序行（证明见 §4）。因此「共同集分数不同」
   不能归因于推理时取到了不同观测；本实验里 8/8 共同请求概率不同，是因为
   **两个制品本身是不同的训练产物**——短契约冻结集把 3 条「最新振动落在
   W4 带状区间 `[tick-4,tick-2)`」的锚定训练行排除，归一化统计量与权重随之不同。

3. **告警变化必须在共同集上用 2×2 对照归因，且归因确实受切换顺序影响**。
   四个格子的告警数（阈值 `t0=0.5` 为两制品封存阈值，`t1=0.6` 为固定对照阈值）：

   | 模型/契约链 \ 阈值 | t0=0.5 | t1=0.6 |
   | --- | ---: | ---: |
   | 长制品 ML + 长契约取数（现行基线 L） | **5** | 2 |
   | 短制品 MS + 短契约取数（试算链 S） | **6** | **4** |

   联合试算配置 `(S,t1)` 对现行 `(L,t0)` 的共同集净变化是 **5→4（−1）**，
   但逐步归因依赖顺序：

   - **先切模型、后切阈值**：模型切换在 0.5 阈值上 `5→6（+1）`；
     阈值升到 0.6 在短模型上 `6→4（−2）`。
   - **先切阈值、后切模型**：阈值升级在长模型上 `5→2（−3）`；
     模型切换在 0.6 阈值上 `2→4（+2）`。
   - 两序平均（两因子 Shapley 精确值）：**模型/窗口因子 +1.5，阈值因子 −2.5**
     （合计 −1）；模型×阈值交互项为 **+1**（R06、R10 型请求在长模型上被 0.6
     翻转、在短模型上不翻转）。

   对团队争议的直接含义：**在这份固定清单上，「告警变少」主要由阈值上调解释
   （单独把长模型阈值 0.5→0.6 就去掉 3 条告警）；短窗口/短模型在同一阈值下
   不仅没有减少共同集告警，反而因制品概率面变化净增 1 条（R07）。窗口的真实
   副作用集中在覆盖与整批拒绝，而不是共同集取数改变。** 但「阈值贡献 −2 还是
   −3、模型贡献 +1 还是 +2」没有唯一答案，取决于切换顺序；严谨汇报必须同时
   给出 2×2 全格子、顺序或 Shapley/交互项（§5）。

> 边界提醒：本清单是为覆盖三类机制而**固定构造的诊断夹具**（含刻意放在概率
> 边界附近的请求），所有计数是机制坐标，不是生产流量的效果估计。上线决策应把
> 同一套脚本换到团队真实固定清单与真实知识水位上重跑（脚本只依赖
> `manifest.json` 与构建配置）。标签未到齐时，§1–§6 的结论全部不依赖标签；
> 质量类判断的边界见 §7。

---

## 2. 复现方式与产物

### 2.1 环境

项目基线要求 Python ≥ 3.12（`axial/storage.py` 使用 3.12 才支持的
`sqlite3.connect(..., autocommit=True)`；本机默认 `python3` 是 3.11，直接启动会报
`TypeError: 'autocommit' is an invalid keyword argument`）。本轮使用用户态 uv 安装的
独立解释器：

```
/home/node/.local/share/uv/python/cpython-3.12-linux-aarch64-gnu/bin/python3.12  (3.12.16)
```

`run.sh` 会依次探测 `PYTHON` 环境变量、`python3.12`、上述 uv 路径、`python3`。
官方基线在同一解释器下全绿：`python3.12 -m examples.walkthrough all`
（12 个工作流全部通过）。

### 2.2 一条命令重建全部证据

```bash
cd /workspace
bash diagnostics/r009/run.sh
```

`run.sh` 依次执行：

1. `python -m compileall` 编译 `axial/ examples/ diagnostics/r009/`；
2. `build.py`：在 `diagnostics/r009/work/r009.sqlite3` **从零建库**，经真实 HTTP
   栈（`examples.connection.endpoint` 启动 `AxialServer`）完成：导入演示输入 →
   导入 `inputs/anchors.json` 锚点 → 登记两个契约 → 各冻结一个数据集 →
   各训练 120 步（rate 0.15，threshold 0.5）至 complete → 登记两个不可变制品 →
   发布到 `line`（长模型，预期代 0→1）与 `bench`（短模型，0→1）；
3. 以独立进程启动 `python -m axial --port 8761 --db .../r009.sqlite3`；
4. `diagnose.py`：双契约逐请求 `POST /api/probe`、同清单 `POST /api/infer`
   回放（长通道 200 / 短通道 422）、共同子集短批次、三次 `POST /api/review`、
   离线 2×2 归因与交叉核对，写出全部证据；
5. `replay_manifest.py` 以**独立客户端进程**再次回放同一份清单，保存原始响应；
6. `verify.py` 跑 23 项断言并写 `evidence/checks.json`；
7. 保存独立服务日志到 `evidence/server-standalone.log`，停止服务。

### 2.3 分步手工命令（复查者也可只跑这些）

```bash
PY312=/home/node/.local/share/uv/python/cpython-3.12-linux-aarch64-gnu/bin/python3.12
cd /workspace

# 建库（产物 work/r009.sqlite3 与 work/state.json、evidence/setup-log.json）
$PY312 diagnostics/r009/build.py

# 启动真实服务（保持终端）
$PY312 -m axial --port 8761 --db diagnostics/r009/work/r009.sqlite3

# 另开终端：主诊断
$PY312 diagnostics/r009/diagnose.py --base-url http://127.0.0.1:8761

# 独立批量入口回放（同一份 manifest.json）
$PY312 diagnostics/r009/replay_manifest.py --base-url http://127.0.0.1:8761 \
  --lane line  --epoch 1 --expect 200 \
  --out diagnostics/r009/evidence/cli-replay-long.json
$PY312 diagnostics/r009/replay_manifest.py --base-url http://127.0.0.1:8761 \
  --lane bench --epoch 1 --expect 422 \
  --out diagnostics/r009/evidence/cli-replay-short.json

# 断言复查（只读 evidence/）
$PY312 diagnostics/r009/verify.py
```

也可以直接用 curl 回放（请求体由 `manifest.json` 的 `requests[*]` 投影为
`{asset,tick,knowledge}` 数组）：

```bash
curl -s -X POST http://127.0.0.1:8761/api/infer \
  -H 'Content-Type: application/json' \
  -d '{"lane":"line","expected":1,"samples":[{"asset":"spindle-2","tick":230,"knowledge":230}, ...]}'
```

### 2.4 目录与证据索引

| 路径 | 内容 |
| --- | --- |
| `manifest.json` | **固定评分请求清单**（10 条，含每条 `knowledge`、场景标签与说明）；清单 of record |
| `experiment.json` | 两契约规格、训练参数、`t0/t1`、通道/代、复核水位、设计覆盖断言 |
| `inputs/anchors.json` | 在演示主轴数据之外追加的确定性锚定信号（40 条）与标签（14 条） |
| `lib_r009.py` | 路径、HTTP 客户端、2×2 顺序/Shapley 归因、判定规则 |
| `build.py` | 一键建库与全部登记/训练/发布动作（走真实 HTTP 派发栈） |
| `diagnose.py` | probe、批量回放、review、对照评分、归因与证据生成 |
| `replay_manifest.py` | 独立真实批量入口回放 CLI |
| `verify.py` | 23 项可复查断言 |
| `run.sh` | 一键复现 |
| `evidence/setup-log.json` | 建库每步响应：契约/数据集计数/训练游标/权重/留出指标/发布代 |
| `evidence/contract-{long,short}.json` | 两个契约制品文档 |
| `evidence/artifact-model-{long,short}.json` | **两个实际训练制品**的封存内容（stats/weights/bias/threshold/validation） |
| `evidence/probe-results.json` | 10 请求 × 2 契约的全部 `/api/probe` 原始响应 |
| `evidence/supplementary-probes.json` | R02 在知识水位 240 的补充探针 |
| `evidence/selection-evidence.csv` | 逐请求 × 契约 × 通道的选中观测长表 |
| `evidence/per-request-evidence.json` | 逐请求完整证据 + 双制品评分 + 逐通道比对 |
| `evidence/score-attribution.csv` | 每请求两个概率与四个阈值格子的判定 |
| `evidence/batch-long-manifest.json` | 长通道全量清单真实提交批次（10 行，含证据/归一化/分值/概率/决定） |
| `evidence/replay-short-manifest-rejected.json` | 短通道全量回放的 422 错误信封（含两条缺失行的已有通道证据） |
| `evidence/catalog-replay-check.json` | 拒绝前后批次目录比对（证明无批次落库） |
| `evidence/batch-short-common.json` | 共同 8 条在短通道的真实提交批次（交叉核对用） |
| `evidence/cli-replay-{long,short}.json` | 独立 CLI 进程对同清单的两次原始回放 |
| `evidence/review-long-water273.json` / `review-long-water330.json` | 长批次在两个标签水位的真实复核报告 |
| `evidence/review-short-common-water330.json` | 短共同批次 @330 复核 |
| `evidence/analysis.json` | 集合划分、选择不变式、2×2、顺序归因、批量影响、交叉核对、复核摘要 |
| `evidence/summary.json` | 汇总数字（`verify.py` 的核对对象） |
| `evidence/generated-tables.md` | 由证据自动生成的 Markdown 表格 |
| `evidence/checks.json` | 23 项断言逐项结果 |
| `evidence/server-standalone.log` | 独立服务进程的访问日志（含 200/422 记录） |
| `work/r009.sqlite3` | 构建出的 SQLite 数据库（被 `.gitignore` 忽略，可由 `build.py` 重建） |

---

## 3. 实验登记：两个契约与两个真实制品

### 3.1 数据基础与锚定输入

- 主轴数据直接来自仓库自带演示：18 个样本（`spindle-1..3`，tick 20..190 步长 10，
  `truth = index % 2`），每样本三通道（vibration/temperature/rpm）常规观测位于
  `observed=tick-2, available=tick-1`，标签 `available=tick+3`；另有
  `late-tilt`、`revision-a/b` 同刻并列行与 `tag-14-recheck`（tick 160，
  available 204，0→1 翻标）。冻结切分 `split=130`、冻结标签水位 200，
  与官方 walkthrough 完全一致（11 训练 / 7 留出）。
- 为让「窗口长度」这一个变量真正可观测、并满足任务要求的三类清单覆盖，
  在**不修改 `axial/` 任何代码、不改动演示数据**的前提下，经同一
  `POST /api/signals`、`POST /api/labels` 入口追加 `inputs/anchors.json`：
  - **3 条锚定训练样本**（tick 105/115/125，均在训练区）：其 vibration 只有一条
    位于 `observed=tick-3`（落在 W4 区间 `[tick-4,tick]`、W2 区间 `[tick-2,tick]`
    之外）的观测，温度/转速仍在两窗内。它们使短契约冻结集客观排除这 3 行，
    从而两个制品来自不同的冻结语料，而不是仅换个契约名字。
  - **10 条清单请求的场景观测**（tick 230..320，间隔 10；最大通道窗 5，
    跨请求时间区间不重叠，已核对无串扰）与 14 条标签修订（含 R05 的
    `tag-r05-v1` available=273 value=0 与 `tag-r05-v2` available=296 value=1 翻标）。

### 3.2 两个契约：差异严格只有一个通道的窗口

| 通道（顺序固定） | 长契约 `r009-spindle-vibw4` | 短契约 `r009-spindle-vibw2` |
| --- | ---: | ---: |
| vibration | **window = 4** | **window = 2** |
| temperature | window = 5 | window = 5 |
| rpm | window = 5 | window = 5 |

契约文档 id（内容身份，含名称与通道规格）：

- 长：`contract-40c30e6cf3d65e5c43ced1264e6dcb8f4329356c742ddf2bd223180f3c1ec09b`
- 短：`contract-165e91514f52d6e9246edae70b62dfe497ed4f0eb20c7d6851576694c1aab32e`

`verify.py` 第 1–2 项断言逐字段 diff：通道名称与顺序 `[vibration, temperature, rpm]`
一致，窗口三元组恰为 `(4,5,5)` vs `(2,5,5)`。契约 `name` 是文档标签（参与内容哈希），
不是通道规格；两契约除该数值外无其他规格差异。

### 3.3 两个实际训练出的制品（均经真实训练—登记—发布）

训练参数两契约完全相同：`steps=120, rate=0.15, threshold=0.5`，确定性 SGD
（零权重起步、按冻结行轮转；运行文档里的 `seed` 是 uuid 但不参与计算）。

| 项 | 长制品 ML（发布 `line#1`） | 短制品 MS（发布 `bench#1`） |
| --- | --- | --- |
| model id | `model-f4647b45…4e7baf` | `model-5d7b259c…111792` |
| dataset counts | train 14 / holdout 7 / excluded 0 | train 11 / holdout 7 / **excluded 3**（E1–E3 缺 vibration） |
| 归一化中心 | `[4.9643, 41.0714, 1400]` | `[4.4727, 40.4545, 1400]` |
| 归一化尺度 | `[2.7401, 5.0669, 1]`（rpm 常量列尺度 1） | `[2.4573, 4.9426, 1]` |
| 权重 `[vib, temp, rpm]` | `[1.75370, 1.81690, 0]` | `[1.789996, 1.74702, 0]` |
| bias | `+0.026516` | `−0.240876` |
| 封存阈值 | 0.5 | 0.5 |
| 留出（7 行） | accuracy 1.0（tp4/tn3），log_loss 0.03435 | accuracy 1.0（tp4/tn3），log_loss 0.02755 |
| 准入 | `line` 下限 0.75 通过 | `bench` 下限 0.5 通过 |

短制品的参数与「只用演示 11 条训练行、基线契约」训练出的规范模型逐字段相同
（E1–E3 被短契约排除后，训练准备行回到同一组 11 行）；长制品则因多 3 条
类一致的锚定训练行而有不同统计量与权重。两个制品都能从
`GET /api/artifact/model/<id>` 取回完整可执行文档（见
`evidence/artifact-model-*.json`），诊断中的对照评分直接调用仓库自身的
`axial.prediction.compute`，与服务内评分同一函数。

### 3.4 固定清单与水位（`manifest.json`）

10 条请求顺序即批量输入顺序；每条都显式给出 `knowledge`（特征知晓水位，
约束 `0 ≤ knowledge ≤ tick`，缺省才等于 tick）：

| id | asset / tick | knowledge | 场景 | 设计覆盖 |
| --- | --- | ---: | --- | --- |
| R01 | spindle-2 / 230 | 230 | `short-missing-band` | 短窗缺 vibration（唯一振动在 observed 227=tick−3） |
| R02 | spindle-1 / 240 | **239** | `short-missing-knowledge-lag` | 知识水位滞后：tick−1 的新振动 available=240 尚不可见 |
| R03 | spindle-3 / 250 | 250 | 稳定负例 | 共同可评分、双模型低概率 |
| R04 | spindle-1 / 260 | 260 | 稳定负例 2 | 同上 |
| R05 | spindle-2 / 270 | 270 | **threshold-only-flip** | 固定 ML：p=0.5188，0.5 告警 / 0.6 不告警 |
| R06 | spindle-3 / 280 | 280 | `interaction-cross` | ML 在阈值间翻转、MS 在 0.6 以上保持 |
| R07 | spindle-1 / 290 | 290 | `model-switch-adds-alert` | 同向量下 ML p=0.4422 不告警、MS p=0.5112 告警 |
| R08 | spindle-2 / 300 | 300 | 稳定正例 | 四格子全告警 |
| R09 | spindle-3 / 310 | 310 | 稳定正例 2 | 四格子全告警 |
| R10 | spindle-1 / 320 | 320 | `interaction-cross-2` | 与 R06 同型的第二条交互证据 |

标签水位是独立时间线：清单标签的入站时间分布在 233..323，R05 另有 273/296
两个修订。复核使用 `label_cutoff=273`（见到 R01–R05 的早期标签，R05 为 v1=0）
与 `330`（10 条全到，R05 取到 296 的翻标 v2=1）。

---

## 4. 逐请求取数比对：缩短窗口能否改变共同集选数？

对每条请求、每个契约调用真实 `POST /api/probe`（`axial.features.inspect` →
`features.vector` → `signals.latest`，与推理取数同一路径），逐通道比较选中行。
完整长表见 `evidence/selection-evidence.csv`，结构化证据见
`evidence/per-request-evidence.json`，自动表格见
`evidence/generated-tables.md`。

**结果：**

- **R01**：长契约 vibration 选中 `m-r01-vib-band`
  （observed 227 / available 228 / value 5.2，落在 W4 `[226,230]`）；
  短契约 W2 区间 `[228,230]` 不含 observed 227，且无其他 vibration 行 →
  `missing=["vibration"]`，但响应保留 temperature `m-r01-temp` 与 rpm
  `m-r01-rpm` 的证据（`vector=null`）。
- **R02**：knowledge=239 时，`m-r02-vib-new`（observed 239，available 240）
  因 `available <= knowledge` 不成立而对两契约都不可见；长契约 W4 选中
  `m-r02-vib-old`（observed 237 / available 238 / 3.1）；短契约 W2
  `[238,240]` 排除 observed 237，新行又未到达 → 同样缺 vibration。
  补充探针把同一键的 knowledge 推到 240（`evidence/supplementary-probes.json`）：
  两契约**都**选中 `m-r02-vib-new`（9.4），向量与证据完全一致——说明知识
  时间线决定「哪些行可见」，窗口决定「可见行里的观测年龄范围」，两者是独立轴。
- **R03–R10（共同集 8 条）**：每个通道在两个契约下选中同一 id（典型为
  `m-rXX-{channel}`，observed=tick−2 恰为 W2 下界、闭区间包含），
  `selected_id_same=true` 共 24/24 通道；`selection_changed_on_common=[]`。

**不变式证明（为什么这是规则的必然，而不只是本批数据的巧合）：**

设长窗 `W_L > W_S`，短窗观测区间 `[T-W_S, T] ⊂ [T-W_L, T]`，两者共用同一
knowledge 过滤与同一条 `ORDER BY observed DESC, available DESC, id DESC`。
短窗合格集合非空时，其中最大 observed 至少为下界 `T-W_S`；长窗额外加入的
带状行 observed 严格小于 `T-W_S`。因此全局最高 observed 必来自短窗集合；
在该 observed 上的并列行也全部位于短窗内，后续 available/id 决胜相同，
**两契约选出的首行必然相同**。缩短窗口在推理期对共同可评分请求只有
「选同一行」或「短窗无合格行 → 缺通道」两种结果，不存在「共同可评分但
选中不同观测」的第三种情况。`verify.py` 第 9 项用 10×2×3 的实际证据实证了
该不变式。

> 推论：若团队试算中观察到共同请求的输入向量变化，在本系统语义下其来源只能是
> (a) 请求的 knowledge/数据到达状态不同（不同批次的回放水位不一致），或
> (b) 模型制品不同（不同契约冻结出的训练语料 → 不同 stats/weights），
> 而不是同一请求、同一水位下窗口缩短改了选数。本实验的 8 条共同请求正是
> 情形 (b)：取数相同，两个制品概率全部不同（`score_differ_on_common_count=8`），
> 且诊断重算概率与两通道真实提交批次逐行相等（最大偏差 `0.0`）。

---

## 5. 覆盖损失与共同集告警变化：分开计数

两个口径在 `evidence/analysis.json` 的 `sets` 与 `batch_replay` 中严格分离：

| 口径 | 集合 | 计数 | 说明 |
| --- | --- | ---: | --- |
| 清单总量 | R01–R10 | 10 | 固定清单 |
| 长契约可评分 | R01–R10 | 10 | 三条通道在各自 knowledge 下齐全 |
| 短契约可评分 | R03–R10 | 8 | 嵌套性保证短可评分 ⊆ 长可评分 |
| **覆盖损失（特征层）** | **R01, R02** | **2** | 短契约缺 vibration；与阈值、模型无关 |
| **共同可评分集合** | R03–R10 | **8** | 两个制品都能评分，归因只在这 8 条上做 |
| 共同集取数变化 | — | 0 | §4 不变式 |
| 共同集分数不同 | R03–R10 | 8 | 来自两个不同制品 |

批量入口层的失败还要再计一层（§6）：短通道把含 R01/R02 的整份清单作为
**一个批次**提交时，平台在任何评分前发现缺行并整体拒绝，于是入口层
「最终可用评分」为 0/10，而不是特征层的 8/10。**因此「评分失败变多」有两个
可分的计量层次：特征覆盖损失 2 行；批量事务拒绝导致 10 行全部没有服务记录。**
把这两层与共同集上的告警增减混在一起，正是团队目前分歧的统计根源。

---

## 6. 共同集上的模型 × 阈值对照与切换顺序

在共同 8 条上，对每条请求取两个真实制品在**同一组选中向量**上的概率
（`p_L = ML.compute(v)`，`p_S = MS.compute(v)`；共同集 `v_L=v_S`），
再用与生产相同的规则 `decision = int(p >= t)` 分别在 `t0=0.5`（两制品封存
阈值）与 `t1=0.6`（固定对照）下判定。逐请求数值见
`evidence/score-attribution.csv`，四格计数由 `lib_r009.shapley_and_orders`
计算并写入 `evidence/analysis.json` / `summary.json`。

### 6.1 逐请求关键格子（概率保留 4 位）

| 请求 | p_L | L@.5 | L@.6 | p_S | S@.5 | S@.6 | 机制 |
| --- | ---: | :-: | :-: | ---: | :-: | :-: | --- |
| R03 | 0.1248 | 0 | 0 | 0.1488 | 0 | 0 | 稳定负 |
| R04 | 0.3001 | 0 | 0 | 0.3543 | 0 | 0 | 稳定负 |
| R05 | **0.5188** | **1** | **0** | 0.5907 | 1 | **0** | **固定模型只改阈值即翻转**（两模型在 0.6 下都翻） |
| R06 | 0.5379 | 1 | **0** | 0.6181 | 1 | **1** | 交互：阈值只在长模型上翻转 |
| R07 | 0.4422 | 0 | 0 | **0.5112** | **1** | **0** | 固定 t=.5 切模型新增告警；t=.6 又被阈值去掉 |
| R08 | 0.8457 | 1 | 1 | 0.8943 | 1 | 1 | 稳定正 |
| R09 | 0.9523 | 1 | 1 | 0.9706 | 1 | 1 | 稳定正 |
| R10 | 0.5757 | 1 | **0** | 0.6706 | 1 | **1** | 交互：同 R06 |

`verify.py` 断言：固定长制品 ML 下 0.5→0.6 的翻转请求为 R05、R06、R10
（其中 R05 是任务要求的最小例证：`p=0.51875` 距 0.5 仅 0.019、距 0.6 有 0.081，
向量与制品字节均未变）。

### 6.2 聚合 2×2 与两种切换顺序

告警总数：`L_t0=5, L_t1=2, S_t0=6, S_t1=4`。

**顺序 A —— 先把模型/契约链 L→S（阈值保持 0.5），再在短模型上 0.5→0.6：**

| 步骤 | 计数变化 | delta | 涉及请求 |
| --- | ---: | ---: | --- |
| 切模型 @0.5 | 5 → 6 | **+1** | R07 由 0→1（R05/R06/R10 在 0.5 下两模型均告警） |
| 切阈值 @短模型 | 6 → 4 | **−2** | R05（p_S=.5907）、R07（p_S=.5112）离开 |

**顺序 B —— 先在长模型上 0.5→0.6，再在 0.6 下切模型 L→S：**

| 步骤 | 计数变化 | delta | 涉及请求 |
| --- | ---: | ---: | --- |
| 切阈值 @长模型 | 5 → 2 | **−3** | R05、R06、R10 离开（剩余 R08/R09） |
| 切模型 @0.6 | 2 → 4 | **+2** | R06（p_S=.6181）、R10（p_S=.6706）回到告警 |

两条路径的净变化都等于 `S_t1 − L_t0 = −1`（脚本内有 assert 守恒）。
两因子的精确 Shapley 平均归因（两种顺序的均值）：

- 模型/窗口因子 `φ_M = ½[(S_t0−L_t0)+(S_t1−L_t1)] = ½[(+1)+(+2)] = +1.5`
- 阈值因子 `φ_T = ½[(L_t1−L_t0)+(S_t1−S_t0)] = ½[(−3)+(−2)] = −2.5`
- `φ_M + φ_T = −1` ✓；交互项
  `I = (S_t1−S_t0)−(L_t1−L_t0) = (−2)−(−3) = +1`。

**回答任务的问题「归因是否受切换顺序影响」：是。** 同一个联合改动
（换短制品 + 阈值升到 0.6），按「先窗口后阈值」叙述会得到
「窗口/模型 +1、阈值 −2」；按「先阈值后窗口」叙述会得到「阈值 −3、
窗口/模型 +2」；单看任一顺序都会把交互行（R06/R10）的反复横跳记到先切换的
因子上。原因是这些请求的概率落在两个阈值之间、且两个制品的概率面不同。
可复查的汇报方式是：给出完整 2×2 格子 + 两种顺序 + Shapley/交互，
并把「覆盖损失」放在共同集之外单独计数，而不是报一个单一归因数字。

> 注意因子命名：本实验的「模型切换」同时携带契约链差异（取数契约 + 该契约
> 语料训出的制品）。在共同集上取数向量相同，所以 `φ_M` 的数值差异完全来自
> 两个制品的权重/统计量差异（训练期覆盖不同所致）；推理期窗口选数本身的
> 效应已在 §4 证明为零。若要进一步把「训练语料差异」与「权重数值差异」
> 分开，可用同一向量交叉喂两个制品做补充对照（`prediction.compute` 支持），
> 但那不是任何线上通道的真实路径，本报告不把它计入生产归因。

---

## 7. 真实批量入口回放：整批拒绝对最终可用评分的影响

`diagnose.py` 与独立 CLI 都对**正在运行的 `python -m axial` 服务**发真实
`POST /api/infer`（HTTP 经 `axial.httpd.Handler → api.act → serving.infer`，
与浏览器、自动化客户端同一入口），请求体就是 `manifest.json` 投影出的
10 个 `{asset,tick,knowledge}`，顺序不变。

| 回放 | 入口 | 结果 | 批次 | 最终可用评分 |
| --- | --- | --- | ---: | --- |
| 同清单 → 长通道 `line`（expected=1，ML） | diagnose + 独立 CLI 各一次 | `200` | `batch-f27b976a…8e55`（两次内容寻址同一 id，`INSERT OR IGNORE` 幂等） | **10/10 已提交**，每行含实际证据、归一化值、margin、概率、二元决定 |
| 同清单 → 短通道 `bench`（expected=1，MS） | diagnose + 独立 CLI 各一次 | **`422`** | 无（拒绝发生在 `artifacts.seal("batch")` 之前） | **0/10** |
| 共同 8 条子集 → 短通道 `bench` | diagnose 补发 | `200` | `batch-58ca6b89…beeaa` | 8/8 已提交，用于交叉核对 MS 对照评分 |

短通道 422 响应（`evidence/replay-short-manifest-rejected.json`）的
`details.rows` 精确列出 R01、R02 两行：每行带 `missing:["vibration"]`
和已选到的 temperature/rpm 证据（即平台「缺任意通道即不可评分，回复保留
已有通道证据」的契约）。`evidence/catalog-replay-check.json` 记录拒绝前后
`/api/catalog` 的批次 id 集合完全相同（只有长批次 `batch-f27b…`），
`rejection_created_no_batch=true`——状态机上该次尝试是 `unserved→rejected`，
没有部分写入、没有可复核批次。

**影响核对结论：**

- 特征层只有 2 行缺值，但 all-or-nothing 批量事务把整份 10 条清单的短通道
  回放变成零评分；若运营侧只看「批量成功率/已提交批次数」，会把 8 条
  本可评分的请求也计为失败——这与团队看到的「评分失败变多」在机制上一致，
  且短窗口越窄、落入带状区间或缺到达的行越多，触发整批拒绝的概率越高。
- 长通道同清单全量成功，说明问题不是清单本身或服务故障，而是短契约覆盖与
  批量语义的组合。
- 诊断侧用 probe 向量 + 取到的制品重算的概率，与两个真实提交批次逐行比对：
  长批次 10 行、短共同批次 8 行的最大绝对概率偏差均为 **0.0**
  （`crosscheck_max_prob_diff=0.0`），证明 §5 的对照数字就是生产评分函数
  对真实证据的输出，而非另起一套计算。
- 服务访问日志 `evidence/server-standalone.log` 留有 `POST /api/infer … 200/422`
  等真实 HTTP 记录；`evidence/cli-replay-{long,short}.json` 是独立客户端进程
  的完整请求/响应存档。

---

## 8. 标签水位复核：标签未到齐时这些结果能支持什么

用真实 `POST /api/review` 对已提交批次复核（评估直接读批次记录，不重新取数
或打分；`evidence/review-*.json`）：

| 报告 | 标签水位 | 已知/分母 | coverage | 准确率 | 混淆（tp/tn/fp/fn） | log_loss |
| --- | ---: | ---: | ---: | ---: | --- | ---: |
| 长全量批次 `batch-f27b…` | cutoff 273 | 5/10 | 0.50 | 0.800 | 1/3/**1**/0 | 0.3849 |
| 长全量批次 `batch-f27b…` | cutoff 330 | 10/10 | 1.00 | 1.000 | 6/4/0/0 | 0.3822 |
| 短共同批次 `batch-58ca…`（R03–R10，MS@0.5） | cutoff 330 | 8/8 | 1.00 | 0.875 | 5/2/**1**/0（R07 为 FP） | 0.3578 |

水位 273 时唯一的 FP 是 R05：当时只见到 `tag-r05-v1`（available 273，
value=0），而长批次按 p=0.5188 在封存阈值 0.5 下告警；水位 330 时
`tag-r05-v2`（available 296，value=1）成为最晚修订，R05 变 TP，长批次
表面准确率升到 1.0。这正是项目「标签与特征两条独立时间线、复核保存当时
证据」机制的一次完整演示。

**因此，在真实标签尚未到齐的当下，本诊断结果可以支持的判断：**

- ✅ **可以立即下结论（不依赖标签）**：
  1. 两个契约的差异确实只有 vibration 窗口 4→2，两个制品是真实训练并发布的
     不同产物（身份、参数、血缘可查可复算）；
  2. 短窗口的覆盖损失是 R01/R02 这类行，机制是观测落在被丢弃的年龄带
     （或叠加入站水位），逐请求来源已留证；
  3. 在共同可评分集合上，缩短窗口**不改变**选中观测（不变式 + 24/24 通道
     实证）；共同集分数差异来自制品差异；
  4. 阈值 0.5→0.6 对固定模型的翻转是真实存在且可逐请求复现的（R05 等）；
  5. 告警变化的 2×2 归因与顺序依赖性成立，Shapley/交互数字可复查；
  6. 整批拒绝使短通道同清单回放零可用评分、无批次落库，影响面是全批而非
     仅缺值行。
- ⚠️ **只能在标签水位下做、且要带覆盖分母的判断**：准确率/召回/FPR/
  log_loss/误判成本。水位 273 的 5 条已知标签是「先到标签」的子集
  （偏向更早 tick、更早入站），且含一条后来被翻转的修订；此时 0.8 的准确率
  和 1 个 FP 都不是稳定质量结论。平台复核把待定行留在 coverage 分母、
  只对已知标签计指标（本报告三个 review 均如此），团队应沿用同一口径，
  并在标签到齐后用新的 `label_cutoff` 再发独立复核（历史报告不被改写）。
- ❌ **本夹具不能支持的判断**：短窗口模型在生产分布上更准/更差、阈值 0.6
  上线后的真实漏报成本、以及任何总体告警率变化的置信区间——清单是机制
  诊断夹具（含人为布置的边界请求与构造标签），样本量 10/8，不构成抽样
  估计。需要把同一 harness 接到团队真实请求清单与真实标签水位后再评估。

---

## 9. 对上线与团队分歧的建议（基于上述证据）

1. **把「覆盖」与「决策」两条 KPI 分开看板**：特征可评分率（逐行缺通道数）
   与批次提交成功率/最终可用评分数（受 all-or-nothing 影响）分别统计；
   对含已知缺值风险的清单，批量入口前先按契约做逐行预检，或在调用侧拆分
   批次（缺值行走弃权/补数流程），避免 1–2 行缺值废掉整批 10 条的评分。
2. **窗口切换的验收应配对比较「同请求、同知识水位」的取数证据**：本系统
   语义下共同集选数不变，验收重点应放在短契约冻结语料变化带来的制品差异
   （本实验 MS 因排除 3 条训练行而参数不同）以及覆盖损失清单上。
3. **阈值调整与模型/窗口切换必须做完整 2×2（或至少两种顺序）归因**，
   并报告交互项；不要接受「阈值贡献 X、窗口贡献 Y」的单顺序说法。
   本次固定清单上的稳健事实是：阈值上调是告警下降的主要杠杆（−2/−3），
   短模型在同阈值下反而 +1；联合净效果仅 −1 且由边界行交互决定。
4. **上线灰度时保留两个 lane/两代的可回放能力**（本诊断正是把 ML 放
   `line#1`、MS 放 `bench#1`），用同一固定清单在两个通道回放并留证；
   标签到齐后再对各批次做同水位复核，用配对的已知标签集合比较错误布局。

---

## 10. 复现性与校验

- 确定性：演示数据与锚点全部硬编码在仓库 JSON/Python 中；训练为确定性
  逻辑回归（固定 120 步、rate 0.15、冻结行排序轮转），本轮与探查轮的
  权重/留出指标逐位一致；契约与批次文档使用内容哈希身份。跨次重建时
  运行 id 因运行文档含随机 `seed` 而变化（不影响任何参数与结论），
  `run.sh` 每次重建 `state.json`，证据内部自洽。
- 未修改 `axial/` 与 `examples/` 任何文件；新增内容全部在
  `diagnostics/r009/`。官方验证命令仍通过：
  `python3.12 -m compileall -q axial examples` 与
  `python3.12 -m examples.walkthrough all`。
- `verify.py` 的 23 项断言覆盖：契约单变量差异、清单/水位合法性、三类覆盖、
  选择不变式、长/短批量回放状态与无批次落库、CLI 独立回放、重算与生产
  批次零偏差、2×2 计数与两种顺序/Shapley/交互算术、三个标签水位复核。
  最近一次结果：`evidence/checks.json` → `all_passed: true`。
