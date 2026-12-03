"""前向验证计划的确定性演示输入。

在演示自带的三台主轴 ``spindle-1/2/3`` 之外，补一台采样量明显偏大的预留
设备 ``spindle-4``（56 个刻度、每个刻度三通道）。场景刻意构造两条时间线
故事：

1. 同一条标签 ``tag-spindle-2-90-late``（样本 ``(spindle-2, 90)`` 的正类）
   到达刻度为 210：早折 f1 的标签截止 200 尚不可见，使 f1 训练区过滤后只剩
   负类；中折 f2 标签截止 240 起可见，f2/f3 恢复两类且归一化统计随折变化。
2. 预留设备 ``spindle-4`` 的样本横跨早折训练时间窗（tick < 100 的 13 条）与
   各折验证区间；训练窗内的预留样本被隔离政策排除并留下原因码，验证区间内的
   预留样本构成各折留出。

计划冻结之后，叙事脚本还会追加迟到翻转修订
``tag-spindle-3-70-recheck``（available=320，把 ``(spindle-3, 70)`` 从 0
翻成 1）：它晚于 f1/f2/f3 的全部标签截止，只在扩展折 f4（标签截止 360）中
生效，用来展示已冻结计划身份与边界不变、新折身份随之变化。
"""

RESERVED_ASSET = "spindle-4"

CONTRACT = {
    "name": "spindle-rolling",
    "channels": [
        {"name": "vibration", "window": 4},
        {"name": "temperature", "window": 5},
        {"name": "rpm", "window": 5},
    ],
}

PLAN_NAME = "spindle-forward-validation"

# 三台演示主轴的样本排程：(tick, 真值)；第三项 "late" 表示该标签迟到。
TRAIN_DEVICES = {
    "spindle-1": [(20, 0), (50, 0), (80, 0), (110, 1), (140, 1),
                  (170, 1), (200, 0), (230, 1)],
    "spindle-2": [(30, 0), (60, 0), (90, 1, "late"), (120, 1), (150, 0),
                  (180, 1), (210, 0), (240, 1)],
    "spindle-3": [(40, 0), (70, 0), (100, 1), (130, 1), (160, 0),
                  (190, 1), (220, 0), (250, 1)],
}

# 新增的高采样量设备：每 6 个刻度一条，共 56 条（单台量约为其他设备的 7 倍）。
RESERVED_TICKS = list(range(24, 360, 6))


def reserved_truth(index):
    """按班次块交替：每 4 条（24 刻度）同一标签，模拟跨班次工况。"""
    return (index // 4) % 2


def channel_values(tick, truth):
    return {
        # 真值对振动有 5 个单位的强分离，叠加确定性的刻度扰动。
        "vibration": round(2.0 + 5.0 * truth + (tick % 7) * 0.1, 4),
        "temperature": 35.0 + 10.0 * truth + (tick % 5),
        "rpm": 1400,  # 常量列：归一化尺度按契约规则取 1
    }


FOLDS = [
    {"key": "f1", "name": "早折·迟到标签未可见",
     "train_cutoff": 100, "label_cutoff": 200,
     "validation": {"start": 120, "end": 180}},
    {"key": "f2", "name": "中折·迟到标签已可见",
     "train_cutoff": 160, "label_cutoff": 240,
     "validation": {"start": 200, "end": 240}},
    {"key": "f3", "name": "晚折·窗口继续后移",
     "train_cutoff": 220, "label_cutoff": 300,
     "validation": {"start": 260, "end": 300}},
]

FOLD_F4 = {"key": "f4", "name": "扩展折·与晚折重叠",
           "train_cutoff": 240, "label_cutoff": 360,
           "validation": {"start": 300, "end": 360}}

# 计划冻结后才到达的标签翻转修订（叙事脚本通过 POST /api/labels 追加）。
LATE_REVISION = {
    "id": "tag-spindle-3-70-recheck", "asset": "spindle-3", "tick": 70,
    "available": 320, "value": 1,
}


def _build():
    signals = []
    labels = []
    samples = []

    def add_sample(asset, tick, truth, *, label_id=None, label_available=None,
                  label_value=None):
        samples.append({"asset": asset, "tick": tick})
        values = channel_values(tick, truth)
        for channel, value in values.items():
            signals.append({
                "id": f"sig-{asset}-{tick}-{channel}", "asset": asset,
                "channel": channel, "observed": tick - 2, "available": tick - 1,
                "value": value,
            })
        labels.append({
            "id": label_id or f"tag-{asset}-{tick}",
            "asset": asset, "tick": tick,
            "available": tick + 2 if label_available is None else label_available,
            "value": truth if label_value is None else label_value,
        })

    for asset, schedule in TRAIN_DEVICES.items():
        for item in schedule:
            tick, truth = item[0], item[1]
            if len(item) == 3 and item[2] == "late":
                # 同一条正类标签晚到：到达刻度 210，跨过 f1 的 200 截止。
                add_sample(asset, tick, truth,
                           label_id=f"tag-{asset}-{tick}-late",
                           label_available=210, label_value=1)
            else:
                add_sample(asset, tick, truth)

    for index, tick in enumerate(RESERVED_TICKS):
        add_sample(RESERVED_ASSET, tick, reserved_truth(index))

    plan = {
        "name": PLAN_NAME,
        "contract": "",  # 由调用方登记契约后填入契约编号
        "reserved": [RESERVED_ASSET],
        "samples": samples,
        "folds": [dict(fold, validation=dict(fold["validation"])) for fold in FOLDS],
    }
    extended = {
        "name": PLAN_NAME,  # 同名扩展：f1-f3 的折数据集文档保持逐字节一致
        "contract": "",
        "reserved": [RESERVED_ASSET],
        "samples": samples,
        "folds": [*plan["folds"], dict(FOLD_F4, validation=dict(FOLD_F4["validation"]))],
    }
    candidate = {"fold": dict(FOLD_F4, validation=dict(FOLD_F4["validation"])),
                 "steps": 160}
    return {
        "signals": signals,
        "labels": labels,
        "contract": CONTRACT,
        "plan": plan,
        "plan_extended": extended,
        "candidate": candidate,
        "late_revision": LATE_REVISION,
        "reserved_asset": RESERVED_ASSET,
        "reserved_ticks": RESERVED_TICKS,
        "special_label": {"asset": "spindle-2", "tick": 90,
                          "id": "tag-spindle-2-90-late", "available": 210},
        "flip_target": {"asset": "spindle-3", "tick": 70,
                        "original_id": "tag-spindle-3-70",
                        "revision_id": LATE_REVISION["id"], "available": 320},
    }


def scenario():
    """返回可直接经 HTTP 录入的完整演示包（每次调用生成新的列表对象）。"""
    return _build()
