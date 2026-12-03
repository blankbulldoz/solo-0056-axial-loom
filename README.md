# 轴谱

轴谱是一个可直接运行的模型交付服务，覆盖合成设备信号导入、时点特征联结、CPU 模型训练、按代发布、批量评分和标签复核。Web 界面与自动化客户端共用同一组 HTTP 入口。

## 启动

使用 Python 3.12 或更新版本。服务使用标准库及 Python 自带的 SQLite。项目目录下运行：

```bash
python3 -m axial --port 8756 --db axial-state.sqlite3
```

浏览器访问 `http://127.0.0.1:8756`。数据库第一次启动时建立，同一路径可以在重启后继续训练或查询。服务监听本机回环地址，面向受信任的单节点使用环境。

点击「导入演示输入」，依次冻结数据集、建立训练计划、推进训练并登记模型。首次发布使用生产通道 `line` 和预期代 `0`。进入「执行与复核」发送样例评分、按标签水位评估。水位 183 的四条评分中有三条已知标签，水位 204 时四条均已知，并出现一条标签重判。操作证据区可下载完整 JSON。各阶段的「历史记录」可打开已保存的记录。

训练计划可携带分段 `schedule`（省略即固定学习率）。已完成运行经 `POST /api/fork` 指定一个已走过的步数派生新运行：省略 `rate` 时沿用父运行的学习率安排，越过父运行末步后保持最后一段；携带 `rate` 时从分叉绝对步起换学习率。派生运行可继续分叉，后续分叉可落在换学习率边界的任意一侧。`POST /api/replay` 从冻结数据确定性重建任意已走过前缀并给出逐段血缘依据；模型制品的 `prefix` 字段记录可追查的实际训练前缀。升级前只有终态的运行，在冻结数据可见时可重建前缀并分叉，祖先缺失时返回 `409` 说明证据不足。

## HTTP 入口

| 操作 | 接口 |
| --- | --- |
| 示例、目录和证据详情 | `GET /api/demo-inputs` · `GET /api/catalog` · `GET /api/artifact/{kind}/{id}` |
| 录入观测与标签修订 | `POST /api/signals` · `POST /api/labels` |
| 建契约、探查向量、冻结集合 | `POST /api/contracts` · `POST /api/probe` · `POST /api/datasets` |
| 新建计划和推进游标 | `POST /api/train` · `POST /api/advance` |
| 分叉续训和重建训练前缀 | `POST /api/fork` · `POST /api/replay` |
| 登记制品、发布及回退 | `POST /api/models` · `POST /api/publish` · `POST /api/restore` |
| 发出评分、复核历史批次 | `POST /api/infer` · `POST /api/review` |

请求体使用 JSON。可在浏览器的操作区选择接口查看示例，也可以读取 `examples/lifecycle.py` 的公开调用流程。`409` 表示记录内容、预期发布代或训练游标冲突，`422` 表示输入或领域条件未满足。

## 验证

```bash
python3 -m compileall -q axial examples
python3 -m examples.walkthrough all
```

核验从临时数据库启动真实服务，访问 HTTP 接口，包含成功和拒绝路径。也可单独执行 `probe`、`resume`、`forkline`、`boundary`、`restart`、`legacy`、`restore`、`serving`、`review` 等工作流。其中 `forkline` 在样本循环中途分两次叉并逐项复算固定学习率轨迹、对照换学习率续跑；`boundary` 覆盖换学习率边界两侧的再分叉；`restart` 核验派生运行跨进程续训；`legacy` 交代升级前运行何时可重建前缀、何时证据不足。自动化测试套件暂缓。
