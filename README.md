# 轴谱

轴谱是一个可直接运行的模型交付服务，覆盖合成设备信号导入、时点特征联结、CPU 模型训练、按代发布、批量评分和标签复核。Web 界面与自动化客户端共用同一组 HTTP 入口。

## 启动

使用 Python 3.12 或更新版本。服务使用标准库及 Python 自带的 SQLite。项目目录下运行：

```bash
python3 -m axial --port 8756 --db axial-state.sqlite3
```

浏览器访问 `http://127.0.0.1:8756`。数据库第一次启动时建立，同一路径可以在重启后继续训练或查询。服务监听本机回环地址，面向受信任的单节点使用环境。

点击「导入演示输入」，依次冻结数据集、建立训练计划、推进训练并登记模型。首次发布使用生产通道 `line` 和预期代 `0`。进入「执行与复核」发送样例评分、按标签水位评估。水位 183 的四条评分中有三条已知标签，水位 204 时四条均已知，并出现一条标签重判。操作证据区可下载完整 JSON。各阶段的「历史记录」可打开已保存的记录。

复核支持接着已封存的一版推进：在复核操作中选择「接着封存版推进复核」，请求体用 `based_on` 指向上一版报告并给出新水位。系统逐行比对，未变评分行直接沿用封存内容，只重处理未知首现或被新修订（含翻转）影响的行；报告附带扫描行数、实际受影响行数、沿用行数、逐行变动台账（变动前后的混淆格与行损失）以及写入但按修订顺序落败、未生效的标签。封存之后才写入、但声明可见时点早于旧水位的迟到修订会被明确标注；旧版报告保持可打开。同一版在相同标签输入下重复推进得到同一报告身份，结果与从头复算逐字段一致。

## HTTP 入口

| 操作 | 接口 |
| --- | --- |
| 示例、目录和证据详情 | `GET /api/demo-inputs` · `GET /api/catalog` · `GET /api/artifact/{kind}/{id}` |
| 录入观测与标签修订 | `POST /api/signals` · `POST /api/labels` |
| 建契约、探查向量、冻结集合 | `POST /api/contracts` · `POST /api/probe` · `POST /api/datasets` |
| 新建计划和推进游标 | `POST /api/train` · `POST /api/advance` |
| 登记制品、发布及回退 | `POST /api/models` · `POST /api/publish` · `POST /api/restore` |
| 发出评分、复核历史批次 | `POST /api/infer` · `POST /api/review` |

`POST /api/review` 有两种请求体：`{batch, label_cutoff}` 从头按水位整批评估；`{based_on, label_cutoff}` 接着已封存的复核推进，只重处理受影响行并附带增量证据（可再带 `batch` 校验与封存版属于同一批评分）。

请求体使用 JSON。可在浏览器的操作区选择接口查看示例，也可以读取 `examples/lifecycle.py` 的公开调用流程。`409` 表示记录内容、预期发布代或训练游标冲突，`422` 表示输入或领域条件未满足。

## 验证

```bash
python3 -m compileall -q axial examples
python3 -m examples.walkthrough all
```

核验从临时数据库启动真实服务，访问 HTTP 接口，包含成功和拒绝路径。也可单独执行 `probe`、`resume`、`restore`、`serving`、`review` 等工作流。增量复核的接续推进、迟到修订、落败修订、幂等与大批量触碰证据由 `rereview`、`crowded`、`chain` 三个工作流覆盖。自动化测试套件暂缓。
