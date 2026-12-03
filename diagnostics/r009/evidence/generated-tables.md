# R009 诊断生成表（由 diagnose.py 从真实服务响应计算）

## 逐请求：双契约选中观测与两个制品概率

| 请求 | 场景 | knowledge | 长契约选中 vibration | 短契约选中 vibration | 共同集选择是否一致 | p(ML,长向量) | d@.5 | d@.6 | p(MS,短向量) | d@.5 | d@.6 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| R01 | short-missing-band | 230 | m-r01-vib-band@227/a228=5.2 | 缺失 | — | 0.5379 | 1 | 0 |  |  |  |
| R02 | short-missing-knowledge-lag | 239 | m-r02-vib-old@237/a238=3.1 | 缺失 | — | 0.0796 | 0 | 0 |  |  |  |
| R03 | common-stable-negative | 250 | m-r03-vibration@248/a249=3.6 | m-r03-vibration@248/a249=3.6 | 是 | 0.1248 | 0 | 0 | 0.1488 | 0 | 0 |
| R04 | common-stable-negative-2 | 260 | m-r04-vibration@258/a259=4.2 | m-r04-vibration@258/a259=4.2 | 是 | 0.3001 | 0 | 0 | 0.3543 | 0 | 0 |
| R05 | threshold-only-flip | 270 | m-r05-vibration@268/a269=4.8 | m-r05-vibration@268/a269=4.8 | 是 | 0.5188 | 1 | 0 | 0.5907 | 1 | 0 |
| R06 | interaction-cross | 280 | m-r06-vibration@278/a279=5.2 | m-r06-vibration@278/a279=5.2 | 是 | 0.5379 | 1 | 0 | 0.6181 | 1 | 1 |
| R07 | model-switch-adds-alert | 290 | m-r07-vibration@288/a289=4.6 | m-r07-vibration@288/a289=4.6 | 是 | 0.4422 | 0 | 0 | 0.5112 | 1 | 0 |
| R08 | common-stable-positive | 300 | m-r08-vibration@298/a299=6.5 | m-r08-vibration@298/a299=6.5 | 是 | 0.8457 | 1 | 1 | 0.8943 | 1 | 1 |
| R09 | common-stable-positive-2 | 310 | m-r09-vibration@308/a309=7.4 | m-r09-vibration@308/a309=7.4 | 是 | 0.9523 | 1 | 1 | 0.9706 | 1 | 1 |
| R10 | interaction-cross-2 | 320 | m-r10-vibration@318/a319=6.0 | m-r10-vibration@318/a319=6.0 | 是 | 0.5757 | 1 | 0 | 0.6706 | 1 | 1 |

> 表中 d@.5 为制品封存阈值判定；d@.6 为诊断对照阈值重判。完整精度见 `evidence/score-attribution.csv` 与 `per-request-evidence.json`。

## 共同可评分集合（8 条）2×2 告警计数

| 模型/契约链 | 阈值 t0=0.5 | 阈值 t1=0.6 |
| --- | --- | --- |
| 长制品 ML + 长契约取数 (L) | 5 | 2 |
| 短制品 MS + 短契约取数 (S) | 6 | 4 |

## 两种切换顺序的逐步归因（告警数 delta）

| 顺序 | 步骤 | 前 | 后 | delta |
| --- | --- | --- | --- | --- |
| 先模型后阈值 | model_L_to_S_at_t0 | 5 | 6 | +1 |
| 先模型后阈值 | threshold_t0_to_t1_on_short | 6 | 4 | -2 |
| 先阈值后模型 | threshold_t0_to_t1_on_long | 5 | 2 | -3 |
| 先阈值后模型 | model_L_to_S_at_t1 | 2 | 4 | +2 |

净变化 (S,t1)-(L,t0) = **-1**；Shapley 平均归因：模型/窗口因子 +1.5，阈值因子 -2.5；交互项 +1；顺序相关=True。

## 覆盖与批量回放

- 清单 10 条；长可评分 10，短可评分 8，覆盖损失 ['R01', 'R02']。
- 共同集上选择发生变化的请求：[]。
- 长通道全量回放：HTTP 200，提交批次 batch-f27b976abfe3bd631ab51c4914b811b0f9b501d193e68f9d246abba5d8ce8e55（10 行）。
- 短通道全量回放：HTTP 422（有请求缺少可见通道，全批未发出评分），缺失行 2，未产生批次=True，该入口最终可用评分 0。
- 短通道共同子集补发：HTTP 200，批次 batch-58ca6b89f4a87fb4f391c0be250205fa1dd5b914ddf6d77418104e9e069beeaa（8 行）。
- 诊断重算与真实批次概率最大偏差：0.00e+00 / 0.00e+00。

## 标签水位复核（真实 /api/review）

- 长全量批次 @label_cutoff=273: known=5, coverage=0.500, accuracy=0.800, confusion=tp1/tn3/fp1/fn0, log_loss=0.3849
- 长全量批次 @label_cutoff=330: known=10, coverage=1.000, accuracy=1.000, confusion=tp6/tn4/fp0/fn0, log_loss=0.3822
- 短共同子集批次 @label_cutoff=330: known=8, coverage=1.000, accuracy=0.875, confusion=tp5/tn2/fp1/fn0, log_loss=0.3578
