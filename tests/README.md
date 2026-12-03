# 时点特征回归验证

这组测试只回答一个问题：训练冻结（`POST /api/datasets`）和线上评分
（`POST /api/infer`）是否在给定的采样刻度与知识时点下引用了**同一批、符合规格的
观测**。两端共用 `features.vector` → `signals.latest`，所以“两端结果互相比较”无法
发现一致性的误读；这里的期望全部来自一个不导入 `axial` 的独立验算。

## 运行

项目要求 Python 3.12 或更新版本（`sqlite3.connect(..., autocommit=...)` 需要 3.12）。

```bash
python3 -m compileall -q axial examples tests
python3 -m unittest discover -s tests -t . -v
python3 -m tests.fixtures          # 打印“输入 -> 期望”的可审查推导表
```

## 组成

| 模块 | 作用 |
| --- | --- |
| `fixtures.py` | 可审查输入、每条输入的推导说明（`CASES`）、冻结/评分/拒绝/补录样例 |
| `reference.py` | 独立验算：窗口闭区间、`available <= knowledge`、`(observed, available, id)` 降序 |
| `support.py` | 通过真实 HTTP 服务驱动公开入口；断言失败时带实际证据、缺失通道与规格值 |
| `test_probe_selection.py` | 探查入口的窗口下界、知识时点、同点优先级、缺通道 |
| `test_freeze_selection.py` | 冻结行实际引用/缺失、分区与可用性、计数推导 |
| `test_serving_selection.py` | 评分行证据、整批拒绝、补录后回查早先证据 |
| `test_review_watermark.py` | 已发批次的标签水位、覆盖分母、独立报告 |
| `test_shared_defect.py` | 把同一缺陷注入两端，证明测试仍会失败 |

所有测试都用临时数据库起真实服务，只经 `POST /api/*` 与 `GET /api/artifact/*`，
不调用内部函数，也不写仓库文件。

## 输入覆盖

- **窗口下界**：`spindle-2@24` 的振动观测恰在 `tick-4` 上必须入选；
  `spindle-3@24` 的观测早一格，必须缺失。
- **知识时点**：`spindle-4@24` 的 `available == knowledge == tick` 必须可见；
  `spindle-5@24` 的观测更近但 `available` 晚于知识时点，必须缺失。
- **更近却晚到**：演示主轴的 `late-tilt`（observed 19 / available 22）在 tick 20 不可见，
  把刻度推进到 22 才入选。
- **同点多条记录**：`spindle-6@50` 同刻同到达、不同读数，按 id 降序选 `tie-b`；
  `spindle-7@50` 两条读数完全相同，只有选中编号 `copy-b` 能区分；
  `spindle-8@52` 同刻不同到达，`knowledge=52` 选后到的 `alpha-late`，`knowledge=50` 只能选
  先到的 `zeta-early`；`spindle-12@30` 更近的事件更晚到达，仍按 `observed` 选 `rank-near`。
- **缺通道**：`spindle-9@70` 温度只在窗口下方，缺失列表为 `["temperature"]`，其余证据保留；
  `knowledge=18` 的探查整行三通道全缺。
- **已封存历史**：在冻结与评分之后补录 `spindle-10` 的温度观测、并补录一条标签修订；
  回查原冻结记录与已发批次逐字段不变，`tick 60` 仍是 `seal-t-base`，只有更晚的
  `tick 64` 才引用 `seal-t-back`。

每条样例“为什么得到这个期望”都在 `fixtures.CASES` 里，并可用
`python3 -m tests.fixtures` 打印。

## 为什么共享的误选也会失败

`test_shared_defect.py` 在同一进程内把 `signals.latest` 换成只改一处边界的变体
（窗口开闭、`available` 开闭、`available`/`id` 排序、插入顺序），再重放公开入口：

- `window-exclusive`、`arrival-first`、`id-wins-ties`、`insertion-first`：冻结与评分
  两端都偏离规格，测试分别在两端报出。
- `knowledge-strict`：恰好同点的行两端都整列缺失，冻结直接因可用行不足被拒。
- `test_two_sided_comparison_alone_would_not_catch_the_defect`：显式证明缺陷下两端读到的
  编号**彼此一致**，端点互比不会失败，只有独立验算会失败。

失败信息按输入定位：断言带 `实际证据/缺失/向量` 与 `规格` 值，测试名与
`CASES.category` 标明属于 `boundary/window`、`boundary/knowledge`、
`priority/same-point-*`、`priority/ranking`、`partial/missing` 还是 `sealed/backfill`，
因此可区分边界选择、同点优先级与已封存历史变化。
