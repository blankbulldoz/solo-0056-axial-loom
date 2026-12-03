# 轴谱

轴谱是一个可直接运行的模型交付服务，覆盖合成设备信号导入、时点特征联结、CPU 模型训练、按代发布、批量评分和标签复核。Web 界面与自动化客户端共用同一组 HTTP 入口。

## 启动

使用 Python 3.11 或更新版本。服务使用标准库及 Python 自带的 SQLite。项目目录下运行：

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
| 制品交接：导出包、登记信任锚、导入候选 | `POST /api/handoff/export` · `POST /api/handoff/trust` · `POST /api/handoff/import` |
| 交接候选、导入日志与来源谱系 | `GET /api/handoff/candidates` · `GET /api/handoff/candidate/{model}` · `GET /api/handoff/imports` · `GET /api/handoff/import/{attempt}` · `GET /api/handoff/lineage/{model}` |

请求体使用 JSON。可在浏览器的操作区选择接口查看示例，也可以读取 `examples/lifecycle.py` 的公开调用流程。`409` 表示记录内容、预期发布代、训练游标或交接来源核验冲突，`422` 表示输入或领域条件未满足（包括交接包契约内容与引用不一致）。

## 制品交接

训练机与现场工作站各有独立数据库。训练机用 `POST /api/handoff/export` 把已登记模型连同输入契约和仅含聚合指标的验证摘要封成交接包（`axial-handoff-package/1`，可保存为 JSON 文件）；训练样本、标签明细、信号与数据库不随包离开训练机。导出响应中的 `trust_anchor` 经带外渠道交给工作站，由 `POST /api/handoff/trust` 登记为 HMAC 信任锚。工作站 `POST /api/handoff/import` 导入包后登记候选：内容身份与引用全部自洽且签名验证通过才标记 `source_verified`；候选满足通道准确率下限后，仍用既有 `POST /api/publish`（含 `expected` 代校验）发布到生产通道。未核验候选发布返回 409；只改高准确率的篡改包以及重新封装的自洽新包都无法通过来源核验，也不能沿用原制品的核验。每次导入（含被拒绝的包）都有导入日志，重复导入同一制品得到同一结果。Web 工作台的「制品交接」阶段和 `python3 -m axial.handoff` 命令行提供同样的操作面。完整两机演练见 `examples/handoff.py`。

## 验证

```bash
python3 -m compileall -q axial examples
python3 -m examples.walkthrough all
python3 -m examples.handoff                 # 两机交接端到端演练（临时目录）
python3 -m examples.handoff --workdir /tmp/handoff-demo   # 保留两端库、交接包与报告
```

核验从临时数据库启动真实服务，访问 HTTP 接口，包含成功和拒绝路径。也可单独执行 `probe`、`resume`、`restore`、`serving`、`review`、`handoff` 等工作流（`python3 -m examples.walkthrough handoff`）。自动化测试套件暂缓。
