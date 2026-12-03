# 轴谱

轴谱是一个可直接运行的模型交付服务，覆盖合成设备信号导入、时点特征联结、CPU 模型训练、按代发布、批量评分和标签复核。Web 界面与自动化客户端共用同一组 HTTP 入口。

## 启动

使用 Python 3.12 或更新版本。服务使用标准库及 Python 自带的 SQLite。项目目录下运行：

```bash
python3 -m axial --port 8756 --db axial-state.sqlite3
```

浏览器访问 `http://127.0.0.1:8756`。数据库第一次启动时建立，同一路径可以在重启后继续训练或查询。服务监听本机回环地址，面向受信任的单节点使用环境。

点击「导入演示输入」，依次冻结数据集、建立训练计划、推进训练并登记模型。首次发布使用生产通道 `line` 和预期代 `0`。进入「执行与复核」发送样例评分、按标签水位评估。水位 183 的四条评分中有三条已知标签，水位 204 时四条均已知，并出现一条标签重判。操作证据区可下载完整 JSON。各阶段的「历史记录」可打开已保存的记录。

## 替换现行模型的配对审核

通道已有现行模型时，普通发布不再只看候选自己的留出准确率：必须先用 `POST /api/evidence` 提交候选，冻结评估集（`purpose: "evaluation"` 的数据集），两者在同一份样本和同一批标签修订上分别打分，得到证据编号，再用该编号发布。审核把两类结论分开：

- 共同可评分行（paired）：两侧都能取到特征的行，比较准确率、命中与丢失。
- 覆盖变化：只有现行能评分（候选丢特征）和只有候选能评分（候选新增特征）的行数，以及丢掉的行里有多少原本判对。

对 `line` 的默认边界是：配对行至少 8；配对正确数至少比现行多 1；覆盖损失不超过 10%；丢失的正确行不超过 0。`bench` 的覆盖损失放宽到 25%，丢失正确行放宽到 1。请求里的 `policy` 可以收紧或放宽这些边界，但边界会随证据一起保存，发布时按证据里的边界判定。共同可评分行少于 `min_paired` 时证据判为不足而不是通过，应先扩大冻结评估集再审核。

证据是一次性的：审核通过后只能用于一次发布。审核之后再有人在该通道发布其他版本，旧证据即失效，发布会被拒绝并指出当初比较的发布代。回查用 `GET /api/release-audit/{lane}/{epoch}`，其中保留实际比较的评估集、标签水位、两侧可评分行、当时的分母与绑定关系。空通道首次发布仍按自身留出准确率，不带比较证据；回退创建新发布代并沿用被恢复代的证据身份。

## HTTP 入口

| 操作 | 接口 |
| --- | --- |
| 示例、目录和证据详情 | `GET /api/demo-inputs` · `GET /api/demo-paired` · `GET /api/catalog` · `GET /api/artifact/{kind}/{id}` |
| 录入观测与标签修订 | `POST /api/signals` · `POST /api/labels` |
| 建契约、探查向量、冻结集合 | `POST /api/contracts` · `POST /api/probe` · `POST /api/datasets` |
| 新建计划和推进游标 | `POST /api/train` · `POST /api/advance` |
| 登记制品、配对审核 | `POST /api/models` · `POST /api/evidence` |
| 发布、回退及回查 | `POST /api/publish` · `POST /api/restore` · `GET /api/release-audit/{lane}/{epoch}` |
| 发出评分、复核历史批次 | `POST /api/infer` · `POST /api/review` |

请求体使用 JSON。可在浏览器的操作区选择接口查看示例，也可以读取 `examples/lifecycle.py` 的公开调用流程。`409` 表示记录内容、预期发布代、训练游标或证据时效冲突，`422` 表示输入或领域条件未满足。

## 验证

```bash
python3 -m compileall -q axial examples
python3 -m examples.walkthrough all
```

核验从临时数据库启动真实服务，访问 HTTP 接口，包含成功和拒绝路径。也可单独执行 `probe`、`resume`、`restore`、`serving`、`review`、`evidence`、`stale`、`fallback` 等工作流。自动化测试套件暂缓。
