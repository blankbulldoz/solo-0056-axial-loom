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

请求体使用 JSON。可在浏览器的操作区选择接口查看示例，也可以读取 `examples/lifecycle.py` 的公开调用流程。`409` 表示记录内容、预期发布代或训练游标冲突，`422` 表示输入或领域条件未满足。

## 验证

```bash
python3 -m compileall -q axial examples tests
python3 -m unittest discover -s tests -t .
python3 -m examples.walkthrough all
```

核验从临时数据库启动真实服务，访问 HTTP 接口，包含成功和拒绝路径。也可单独执行 `probe`、`resume`、`restore`、`serving`、`review` 等工作流。

`tests/` 另有时点特征回归套件：训练冻结与线上评分共用取数实现，套件用独立验算检查两端实际引用了哪些观测、缺了哪些通道、冻结行与整批拒绝结果，并注入共享缺陷证明测试仍会失败。输入覆盖窗口下界、知识时点、同点并列、迟到观测与补录历史；`python3 -m tests.fixtures` 可打印每条输入的推导。详见 `tests/README.md`。
