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
| 按设备登记或撤回兼容切换 | `POST /api/migrations` · `POST /api/migrations/withdraw` |
| 发出评分、复核历史批次 | `POST /api/infer` · `POST /api/review` |

请求体使用 JSON。可在浏览器的操作区选择接口查看示例，也可以读取 `examples/lifecycle.py` 的公开调用流程。`409` 表示记录内容、预期发布代或训练游标冲突，`422` 表示输入或领域条件未满足。

## 温度输入的兼容切换

新版固件把温度从摄氏读数改成「原始计数 + 同一测量时刻的校准偏移」。契约通道可声明 `binding`，类型 `calibrated-count` 用两个来源通道（计数与偏移）换算一个摄氏特征：`值 = 0.1 × 计数 + 偏移`。计数按窗口选最新可见项，偏移必须与该计数的 `observed` 完全相同（两条观测各自的到达时间独立，晚到即暂不可见）。换算结果连同计数、偏移、刻度系数和绑定类型一起进入证据；配对不完整时保留已可见来源并给出原因。

切换按设备登记在同一通道内（`POST /api/migrations`），登记时核对预期发布代、现行模型与切换契约，并把回落目标钉在切换前的发布代。切换期一次 `infer` 可以混合多种设备：

- 切换设备且新版配对完整：走现行新版模型，路由标记 `switched`；
- 切换设备但配对不完整、旧摄氏通道仍齐全：回落到切换前模型，路由标记 `fallback` 并记录缺失原因；
- 两条路都不足：该行 `rejected`，同时保留新版缺失与旧版缺失证据；
- 未切换设备：继续用旧摄氏契约和切换前模型，路由标记 `legacy`。

批次仍整体封存为不可变证据，每行都带实际模型身份、发布代、迁移代和转换证据；拒绝行留在覆盖分母中但不进指标。`POST /api/migrations/withdraw` 停用切换并发布一代指向切换前模型的新发布代，历史批次不会被改写。未登记任何切换的通道保持「全批同一代、缺一即整批拒绝」的原有合同。可执行演示见 `python3 -m examples.walkthrough migration`。

## 验证

```bash
python3 -m compileall -q axial examples
python3 -m examples.walkthrough all
```

核验从临时数据库启动真实服务，访问 HTTP 接口，包含成功和拒绝路径。也可单独执行 `probe`、`resume`、`restore`、`serving`、`review`、`migration` 等工作流。自动化测试套件暂缓。
