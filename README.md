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
| 到达时间更正预览 | `POST /api/previews` |

到达时间更正预览只读取已封存的推理批次，不改写任何历史证据。请求给出观测编号和更正后的到达刻度，预览按每条候选行原先的采样刻度、知晓刻度与实际发分模型重放，区分观测证据变化、概率变化、决策翻转和变为缺输入。批次封存时记录信号摄入水位，评分快照之后才导入却声称早已到达的观测不会进入反事实，而是在逐行依据中列为被挡回的后补观测；早于水位机制封存的旧批次只确认结构级事实，无法排除顶替时结论标为未知。预览本身按内容身份封存，可在历史记录中打开复核。

## 验证

```bash
python3 -m compileall -q axial examples
python3 -m examples.walkthrough all
python3 -m examples.correction
```

核验从临时数据库启动真实服务，访问 HTTP 接口，包含成功和拒绝路径。也可单独执行 `probe`、`resume`、`restore`、`serving`、`review` 等工作流。`examples.correction` 覆盖迟到振动挤入、同发生时点同值退出、后补观测隔离、变为缺输入、无水位旧批次的未知结论以及无关批次不放大重编码范围。自动化测试套件暂缓。
