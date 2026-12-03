# 轴谱

轴谱是一个可直接运行的模型交付服务，覆盖合成设备信号导入、时点特征联结、CPU 模型训练、按代发布、批量评分和标签复核。Web 界面与自动化客户端共用同一组 HTTP 入口。

## 启动

使用 Python 3.12 或更新版本。服务使用标准库及 Python 自带的 SQLite。项目目录下运行：

```bash
python3 -m axial --port 8756 --db axial-state.sqlite3
```

浏览器访问 `http://127.0.0.1:8756`。数据库第一次启动时建立，同一路径可以在重启后继续训练或查询。服务监听本机回环地址，面向受信任的单节点使用环境。

点击「导入演示输入」，依次冻结数据集、建立训练计划、推进训练并登记模型。首次发布使用生产通道 `line` 和预期代 `0`。进入「执行与复核」发送样例评分、按标签水位评估。水位 183 的四条评分中有三条已知标签，水位 204 时四条均已知，并出现一条标签重判。操作证据区可下载完整 JSON。各阶段的「历史记录」可打开已保存的记录。

## HTTP 入口

| 操作 | 接口 |
| --- | --- |
| 示例、目录和证据详情 | `GET /api/demo-inputs` · `GET /api/catalog` · `GET /api/artifact/{kind}/{id}` |
| 录入观测与标签修订 | `POST /api/signals` · `POST /api/labels` |
| 建契约、探查向量、冻结集合 | `POST /api/contracts` · `POST /api/probe` · `POST /api/datasets` |
| 新建计划和推进游标 | `POST /api/train` · `POST /api/advance` |
| 登记制品、发布及回退 | `POST /api/models` · `POST /api/publish` · `POST /api/restore` |
| 发出评分、复核历史批次 | `POST /api/infer` · `POST /api/review` |
| 单样本排队合批、合批计数 | `POST /api/score` · `GET /api/queue` |

请求体使用 JSON。可在浏览器的操作区选择接口查看示例，也可以读取 `examples/lifecycle.py` 的公开调用流程。`409` 表示记录内容、预期发布代或训练游标冲突，`422` 表示输入或领域条件未满足。

### 单样本排队合批（`POST /api/score`）

巡检客户端不必自行拼批：每个调用只提交一个样本和等待预算，重叠到达的请求由服务端按通道合并成发车轮次。请求体为 `{"lane": "line", "sample": {"asset": "...", "tick": 20, "knowledge": 20}, "budget_ms": 1500, "expected": 1}`；预算也可用秒字段 `budget`（0.001–60），缺省 2 秒。

- 预算自**受理时刻**起算，截止时刻决定发车顺序：仍在等待的短预算请求可以比先到的长预算请求更早触发整组发车，同轮所有在预算内的票据一起结算。
- 受理时解析并钉扎通道当前发布代（可带 `expected` 做乐观校验，过期返回 `409`）；等待期间发生发布或回退不改变已受理票据的身份，同一轮内的相邻请求会按各自钉扎的发布代分组、用不同模型评分。
- 每个调用方拿到属于自己的结果：成功为 `200` 且响应内含实际发布代、特征证据、归一化值、分值、概率和决定；缺输入为 `422`（`details.outcome="missing"`，保留已有通道证据）；预算耗尽为 `504`（`details.outcome="timeout"`）。到期或缺值的票据不会使同轮可评分请求失效。
- 每个发车轮次封存为 `queue_batch` 制品（含全部票据结果、发布代分组、发车原因与计数），每条成功评分另封存一条与 `/api/infer` 同形的单样本 `batch` 记录；用响应中的 `dispatch_id` / `batch_id` 或 `GET /api/queue`、`GET /api/catalog` 即可查询实际发分采用的发布代和特征证据。
- 原有 `POST /api/infer` 语义不变：1–200 行显式批量，任一行缺通道整批拒绝、成功一次性记录全批。

## 验证

```bash
python3 -m compileall -q axial examples
python3 -m examples.walkthrough all
python3 -m examples.queue_check
python3 -m examples.queue_demo
```

核验从临时数据库启动真实服务，访问 HTTP 接口，包含成功和拒绝路径。也可单独执行 `probe`、`resume`、`restore`、`serving`、`queue`、`review` 等工作流（`python3 -m examples.walkthrough queue` 只跑排队 HTTP 核验）。

`examples/queue_check` 是**可控时间**核验：用可手动推进的时钟驱动合批引擎（真实 SQLite 与生产评分链路），确定性覆盖短预算晚到提前发车、等待中发布换代与回退钉扎、同批缺值和超时隔离，以及超时到 `504` 的入口映射。`examples/queue_demo` 启动真实服务并发出 24 个屏障齐发的密集请求（另加一组长短预算交错负载），打印到达数与合批轮次，证明评分工作确实被合并（24 到达 → 1 轮），并把排队评分与显式批量结果逐值核对。自动化测试套件暂缓。
