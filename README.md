# 轴谱

轴谱是一个可直接运行的模型交付服务，覆盖合成设备信号导入、时点特征联结、CPU 模型训练、按代发布、批量评分和标签复核。Web 界面与自动化客户端共用同一组 HTTP 入口。

## 启动

使用 Python 3.11 或更新版本。服务使用标准库及 Python 自带的 SQLite。项目目录下运行：

```bash
python3 -m axial --port 8756 --db axial-state.sqlite3
```

浏览器访问 `http://127.0.0.1:8756`。数据库第一次启动时建立，同一路径可以在重启后继续训练或查询。服务监听本机回环地址，面向受信任的单节点使用环境。

点击「导入演示输入」，依次冻结数据集、建立训练计划、推进训练并登记模型。首次发布使用生产通道 `line` 和预期代 `0`。进入「执行与复核」发送样例评分、按标签水位评估。水位 183 的四条评分中有三条已知标签，水位 204 时四条均已知，并出现一条标签重判。操作证据区可下载完整 JSON。各阶段的「历史记录」可打开已保存的记录。

需要为连续几次发布做前向验证时，切换到「前向验证」阶段并点击「导入验证演示」：演示包含三台原有主轴和一台采样量明显偏大的预留设备 `spindle-4`，内置三个折（含一条早折不可见、晚折可见的标签，以及预留设备同时横跨训练时间窗与验证区间的例子）。建立计划后可逐折把生成的冻结数据集交给同一训练入口，再用「比较各折结果」和「估算重叠折重跑成本」横向核对。命令行完整叙事见 `python3 -m examples.validation_plan`。

## HTTP 入口

| 操作 | 接口 |
| --- | --- |
| 示例、目录和证据详情 | `GET /api/demo-inputs` · `GET /api/validation-demo` · `GET /api/catalog` · `GET /api/artifact/{kind}/{id}` |
| 录入观测与标签修订 | `POST /api/signals` · `POST /api/labels` |
| 建契约、探查向量、冻结集合 | `POST /api/contracts` · `POST /api/probe` · `POST /api/datasets` |
| 多折前向验证计划 | `POST /api/validation-plans` · `POST /api/validation-plans/compare` · `POST /api/validation-plans/cost` · `GET /api/validation-plans/{id}` |
| 新建计划和推进游标 | `POST /api/train` · `POST /api/advance` |
| 登记制品、发布及回退 | `POST /api/models` · `POST /api/publish` · `POST /api/restore` |
| 发出评分、复核历史批次 | `POST /api/infer` · `POST /api/review` |

请求体使用 JSON。可在浏览器的操作区选择接口查看示例，也可以读取 `examples/lifecycle.py` 的公开调用流程。`409` 表示记录内容、预期发布代或训练游标冲突，`422` 表示输入或领域条件未满足。

## 多折前向验证计划

单时点冻结（`POST /api/datasets`）仍然保留；验证计划是它之外的编排入口 `POST /api/validation-plans`，一次请求给出：

- `samples`：一份显式样本清单 `[{asset, tick, knowledge?}]`（同一批设备日志跨班次反复出现，同一主轴的不同班次以不同 `(asset,tick)` 行表示）；
- `reserved`：预留设备标识列表，**贯穿整个计划的所有折**，这些设备的任何样本都不进入训练区；
- `folds[]`：每折 `key/name`、`train_cutoff`（事件刻度边界，`tick < train_cutoff` 为训练候选，与既有 `split` 同约定）、`label_cutoff`（标签知晓水位，只选 `available <= label_cutoff` 的最晚修订）、`validation: {start, end}`（半开区间 `[start,end)`）。

每折物化为一个与冻结集同形的 `dataset` 制品（`plan.folds[].dataset`），行内保留向量证据、所选标签修订、`partition/usable` 与排除原因，可直接调用既有 `POST /api/train` → `POST /api/advance` → `POST /api/models`。验证区**只取该折验证区间内的预留设备样本**（`partition=holdout`）；训练和验证使用同一折的标签截止，早折不可见的迟到修订不会泄漏。计划制品的 `folds[].ledger` 对清单中每个样本给出纳入目标（`train`/`validation`）或排除原因码：`label_not_visible`、`feature_channels_missing`、`reserved_device_isolated`（预留设备落在训练时间窗但被隔离）、`reserved_outside_validation_interval`、`after_train_cutoff`。

折状态在计划生成时判定：`ready`（训练两类齐全且验证至少两条可用，与既有冻结门槛一致）、`single_class`（过滤后训练只剩一类）、`no_train_rows`、`insufficient_validation`。非 ready 折的数据集仍封存供审查，计划显式标记，工程师可跳过或作为对照实验；其余折照常训练。各折归一化中心/尺度只由本折训练区拟合，因此会随折边界与标签水位变化。

**身份与边界。** 计划和折数据集都是内容寻址制品（编号为文档 SHA-256）。相同计划负载在相同可见数据上重复提交，返回同一 `plan-…` 与同一批 `dataset-…` 身份（封存幂等）。事后追加晚于各折标签截止的迟到修订，不会改写已冻结计划；`GET /api/artifact/plan/{id}` 或 `GET /api/validation-plans/{id}` 重新打开时，折数据集 id、逐行标签 id/取值和台账都与首次一致。提交含新折（或调整截止）的扩展计划时，计划是新身份，而规格未变的旧折数据集文档逐字节相同、id 不变，旧运行与模型继续有效；只有边界或可见修订实际变化的折才会得到新数据集身份。

**比较与成本。** `POST /api/validation-plans/compare` 入参 `{plan}`，返回每折状态、计数、训练类别、最近运行的归一化统计与完成后的预留指标、登记模型，以及折间训练样本键重叠矩阵。`POST /api/validation-plans/cost` 入参 `{plan, fold, steps?}`，在不写制品的情况下预览候选折：它与每个现有折共享多少训练键、过滤后的各类计数、确定性运算量（逐通道特征格：物化/拟合/梯度更新/验证打分）以及重跑范围结论——新增重叠折只需为新 dataset 跑一次训练，旧折制品与运行无需重跑；若候选复用已有折 key 且边界变化，响应会指出该折数据集身份改变、需要重跑。

演示数据 `GET /api/validation-demo` 内置全部边界故事：三台演示主轴加一台 56 条样本的高采样量 `spindle-4`；标签 `tag-spindle-2-90-late`（到达 210）在 f1（标签截止 200）不可见，使 f1 训练区过滤后只剩负类（7 条），在 f2（截止 240）可见后恢复两类；`spindle-4` 在 f1 训练时间窗内的 13 条样本以 `reserved_device_isolated` 排除，区间 `[120,180)` 的 10 条构成 f1 验证。叙事脚本还会在计划冻结后追加 available=320 的翻转修订，并用 f4（标签截止 360）展示旧计划不变与新折可见。

## 验证

```bash
python3 -m compileall -q axial examples
python3 -m examples.walkthrough all
python3 -m examples.validation_plan          # 多折计划的完整身份/比较/成本叙事
```

核验从临时数据库启动真实服务，访问 HTTP 接口，包含成功和拒绝路径。也可单独执行 `probe`、`resume`、`restore`、`serving`、`review`、`validation` 等工作流；`validation` 检查覆盖多折计划的幂等身份、预留隔离、迟到标签、单类别折、折间统计差异、迟到修订与重叠折成本。自动化测试套件暂缓。
