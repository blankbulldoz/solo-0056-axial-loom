"""可审查的时点特征回归输入。

数据是演示主轴样例（``axial/demo_data.py`` 的 ``late-tilt`` 与
``revision-a``/``revision-b``）的扩展：保留同一批设备/刻度的写法，并在其周围
补齐窗口下界、知识时点、同点并列、缺通道和补录历史这几类边界。

所有期望值不在本模块里写死，而是由 ``tests/reference.py`` 按项目规格独立计算：

    对每个通道，在 ``observed`` 属于 ``[tick-window, tick]`` 且
    ``available <= knowledge`` 的观测里，按 ``observed``、``available``、``id``
    依次降序择一。

本模块只提供输入与每条输入的推导说明（``CASES``），测试与 ``python3 -m
tests.fixtures`` 都用它来展示“期望如何从输入推出”。
"""


CONTRACT = {
    "name": "temporal-regression",
    "channels": [
        {"name": "vibration", "window": 4},
        {"name": "temperature", "window": 5},
        {"name": "rpm", "window": 5},
    ],
}

# 插入顺序是刻意安排的。并列时按 id 降序择一；如果实现退化成按插入顺序择一，
# 两对并列里的其中一对一定会选到另一个编号：
#   - spindle-6 的胜者 tie-b 先插入 -> 按“最后插入”会选错；
#   - spindle-7 的胜者 copy-b 后插入 -> 按“最先插入”会选错。
SIGNALS = [
    # --- 演示组：spindle-1@20 ---
    # 同点修订：revision-a/revision-b 的 observed 与 available 完全相同。
    {"id": "r0-vibration", "asset": "spindle-1", "channel": "vibration", "observed": 18, "available": 19, "value": 2.0},
    {"id": "revision-a", "asset": "spindle-1", "channel": "vibration", "observed": 18, "available": 20, "value": 2.1},
    {"id": "revision-b", "asset": "spindle-1", "channel": "vibration", "observed": 18, "available": 20, "value": 2.2},
    # 更近的事件 19 却在 22 才到达：knowledge=20/21 看不到它。
    {"id": "late-tilt", "asset": "spindle-1", "channel": "vibration", "observed": 19, "available": 22, "value": 9.0},
    {"id": "r0-temperature", "asset": "spindle-1", "channel": "temperature", "observed": 18, "available": 19, "value": 35.0},
    {"id": "r0-rpm", "asset": "spindle-1", "channel": "rpm", "observed": 18, "available": 19, "value": 1400.0},

    # --- spindle-2@24：观测恰好落在窗口下界 ---
    # 振动窗口 [20,24]，20 是下界且是窗口内唯一候选；用 > 当上下界会整列缺失。
    {"id": "win-v-lower", "asset": "spindle-2", "channel": "vibration", "observed": 20, "available": 20, "value": 10.0},
    {"id": "win-t-lower", "asset": "spindle-2", "channel": "temperature", "observed": 19, "available": 19, "value": 40.0},
    {"id": "win-r-lower", "asset": "spindle-2", "channel": "rpm", "observed": 19, "available": 19, "value": 1500.0},

    # --- spindle-3@24：只比窗口下界早一格 ---
    # 振动窗口 [20,24]，19 必须排除且窗口内没有别的振动候选 -> 振动缺失。
    {"id": "below-v", "asset": "spindle-3", "channel": "vibration", "observed": 19, "available": 19, "value": 99.0},
    {"id": "below-t", "asset": "spindle-3", "channel": "temperature", "observed": 24, "available": 24, "value": 41.0},
    {"id": "below-r", "asset": "spindle-3", "channel": "rpm", "observed": 24, "available": 24, "value": 1510.0},

    # --- spindle-4@24：观测恰好在采样刻度且恰好在知识时点 ---
    # observed=available=24，knowledge=24；available 用 < 而不是 <= 会整列缺失。
    {"id": "edge-v-now", "asset": "spindle-4", "channel": "vibration", "observed": 24, "available": 24, "value": 12.0},
    {"id": "edge-t-now", "asset": "spindle-4", "channel": "temperature", "observed": 24, "available": 24, "value": 41.0},
    {"id": "edge-r-now", "asset": "spindle-4", "channel": "rpm", "observed": 24, "available": 24, "value": 1510.0},

    # --- spindle-5@24：观测在刻度内，但到达晚于知识时点 ---
    # observed=23 落在窗口内，available=25 晚于 knowledge=24 -> 当时不可见 -> 振动缺失。
    {"id": "future-v", "asset": "spindle-5", "channel": "vibration", "observed": 23, "available": 25, "value": 98.0},
    {"id": "future-t", "asset": "spindle-5", "channel": "temperature", "observed": 24, "available": 24, "value": 41.0},
    {"id": "future-r", "asset": "spindle-5", "channel": "rpm", "observed": 24, "available": 24, "value": 1510.0},

    # --- spindle-6@50：同一时刻、同一到达、不同读数；id 降序选 tie-b ---
    {"id": "tie-b", "asset": "spindle-6", "channel": "vibration", "observed": 50, "available": 50, "value": 6.0},
    {"id": "tie-a", "asset": "spindle-6", "channel": "vibration", "observed": 50, "available": 50, "value": 5.0},
    {"id": "tie-t", "asset": "spindle-6", "channel": "temperature", "observed": 50, "available": 50, "value": 40.0},
    {"id": "tie-r", "asset": "spindle-6", "channel": "rpm", "observed": 50, "available": 50, "value": 1490.0},

    # --- spindle-7@50：两条读数完全相同，只有编号不同 ---
    # copy-a 先插入、copy-b 后插入；id 降序应选 copy-b，值无法区分，证据编号是唯一痕迹。
    {"id": "copy-a", "asset": "spindle-7", "channel": "vibration", "observed": 50, "available": 50, "value": 7.0},
    {"id": "copy-b", "asset": "spindle-7", "channel": "vibration", "observed": 50, "available": 50, "value": 7.0},
    {"id": "copy-t", "asset": "spindle-7", "channel": "temperature", "observed": 50, "available": 50, "value": 41.0},
    {"id": "copy-r", "asset": "spindle-7", "channel": "rpm", "observed": 50, "available": 50, "value": 1510.0},

    # --- spindle-8@52：同一时刻、不同到达、读数相同 ---
    # zeta-early 先到（available=49），alpha-late 后到（available=51），两条读数相同。
    # 正确排序先看 available，故 knowledge=52 选 alpha-late；knowledge=50 时 alpha-late
    # 尚未到达，只能选 zeta-early。注意 id 降序会选 zeta-early，因此“忽略 available”
    # 的缺陷会在这里暴露。
    {"id": "zeta-early", "asset": "spindle-8", "channel": "vibration", "observed": 49, "available": 49, "value": 4.0},
    {"id": "alpha-late", "asset": "spindle-8", "channel": "vibration", "observed": 49, "available": 51, "value": 4.0},
    {"id": "same-t", "asset": "spindle-8", "channel": "temperature", "observed": 50, "available": 50, "value": 40.0},
    {"id": "same-r", "asset": "spindle-8", "channel": "rpm", "observed": 50, "available": 50, "value": 1490.0},

    # --- spindle-12@30：更近的事件反而后到；且后到者的到达时间更晚 ---
    # observed 优先于 available：29 比 28 更近，虽然 29 到得更晚（available=29 vs 28 的 30），
    # 仍必须选 29。若按到达时间优先，会错选 28。
    {"id": "rank-near", "asset": "spindle-12", "channel": "vibration", "observed": 29, "available": 29, "value": 12.0},
    {"id": "rank-new", "asset": "spindle-12", "channel": "vibration", "observed": 28, "available": 30, "value": 11.0},
    {"id": "rank-t", "asset": "spindle-12", "channel": "temperature", "observed": 30, "available": 30, "value": 41.0},
    {"id": "rank-r", "asset": "spindle-12", "channel": "rpm", "observed": 30, "available": 30, "value": 1510.0},

    # --- spindle-9@70：温度只在窗口下方存在 ---
    # 温度窗口 [65,70]，唯一的温度观测 64 在窗口外 -> 温度缺失，其余通道保留。
    {"id": "gap-v", "asset": "spindle-9", "channel": "vibration", "observed": 70, "available": 70, "value": 11.0},
    {"id": "gap-r", "asset": "spindle-9", "channel": "rpm", "observed": 70, "available": 70, "value": 1500.0},
    {"id": "gap-t-below", "asset": "spindle-9", "channel": "temperature", "observed": 64, "available": 64, "value": 40.0},

    # --- spindle-10@60/64：后来补录的观测 ---
    # tick 60 的可见温度是 t-base(observed 56)；t-back(observed 59) 到 64 才到达。
    # 之后再看 tick 60 仍是 t-base；只有 tick 64 的窗口 [59,64] 才看得到 t-back。
    {"id": "seal-v", "asset": "spindle-10", "channel": "vibration", "observed": 60, "available": 60, "value": 10.0},
    {"id": "seal-t-base", "asset": "spindle-10", "channel": "temperature", "observed": 56, "available": 56, "value": 35.0},
    {"id": "seal-r", "asset": "spindle-10", "channel": "rpm", "observed": 60, "available": 60, "value": 1400.0},

    # --- 留出与标签水位 ---
    {"id": "pos-v", "asset": "holdout-pos", "channel": "vibration", "observed": 62, "available": 62, "value": 12.0},
    {"id": "pos-t", "asset": "holdout-pos", "channel": "temperature", "observed": 62, "available": 62, "value": 41.0},
    {"id": "pos-r", "asset": "holdout-pos", "channel": "rpm", "observed": 62, "available": 62, "value": 1510.0},
    {"id": "neg-v", "asset": "holdout-neg", "channel": "vibration", "observed": 62, "available": 62, "value": 3.0},
    {"id": "neg-t", "asset": "holdout-neg", "channel": "temperature", "observed": 62, "available": 62, "value": 39.0},
    {"id": "neg-r", "asset": "holdout-neg", "channel": "rpm", "observed": 62, "available": 62, "value": 1480.0},
    # spindle-11 的标签要到 90 才到达：cutoff=80 时该行不可用，cutoff=90 时可用。
    {"id": "wm-v", "asset": "spindle-11", "channel": "vibration", "observed": 64, "available": 64, "value": 11.0},
    {"id": "wm-t", "asset": "spindle-11", "channel": "temperature", "observed": 64, "available": 64, "value": 40.0},
    {"id": "wm-r", "asset": "spindle-11", "channel": "rpm", "observed": 64, "available": 64, "value": 1500.0},
]

# 补录：在原始快照与批次封存之后才录入，用于验证早先证据不被回写。
BACKFILL = [
    {"id": "seal-t-back", "asset": "spindle-10", "channel": "temperature", "observed": 59, "available": 64, "value": 95.0},
]

LABELS = [
    {"id": "lab-1", "asset": "spindle-1", "tick": 20, "available": 24, "value": 0},
    {"id": "lab-2", "asset": "spindle-2", "tick": 24, "available": 24, "value": 1},
    {"id": "lab-3", "asset": "spindle-3", "tick": 24, "available": 24, "value": 0},
    {"id": "lab-4", "asset": "spindle-4", "tick": 24, "available": 24, "value": 1},
    {"id": "lab-5", "asset": "spindle-5", "tick": 24, "available": 24, "value": 0},
    {"id": "lab-6", "asset": "spindle-6", "tick": 50, "available": 50, "value": 0},
    {"id": "lab-7", "asset": "spindle-7", "tick": 50, "available": 50, "value": 1},
    {"id": "lab-8", "asset": "spindle-8", "tick": 52, "available": 52, "value": 0},
    {"id": "lab-10-old", "asset": "spindle-10", "tick": 60, "available": 61, "value": 0},
    {"id": "lab-12", "asset": "spindle-12", "tick": 30, "available": 30, "value": 1},
    {"id": "lab-pos", "asset": "holdout-pos", "tick": 62, "available": 62, "value": 1},
    {"id": "lab-neg", "asset": "holdout-neg", "tick": 62, "available": 62, "value": 0},
    {"id": "lab-gap", "asset": "spindle-9", "tick": 70, "available": 70, "value": 1},
    {"id": "lab-wm", "asset": "spindle-11", "tick": 64, "available": 90, "value": 1},
]

# 标签修订沿独立时间线生效：cutoff<=80 仍见 old，cutoff>=90 见 new。
LABELS_LATE = [
    {"id": "lab-10-new", "asset": "spindle-10", "tick": 60, "available": 90, "value": 1},
]

TRAIN_STEPS = 200
TRAIN_RATE = 0.15
THRESHOLD = 0.5

SPLIT = 60
LABEL_CUTOFF = 80
LABEL_CUTOFF_LATE = 90

# 训练区 (<60) 六条完整行，两个类别各有三条；三条缺值行进入 excluded。
SAMPLES = [
    {"asset": "spindle-1", "tick": 20},
    {"asset": "spindle-2", "tick": 24},
    {"asset": "spindle-3", "tick": 24},
    {"asset": "spindle-4", "tick": 24},
    {"asset": "spindle-5", "tick": 24},
    {"asset": "spindle-12", "tick": 30},
    {"asset": "spindle-6", "tick": 50},
    {"asset": "spindle-7", "tick": 50},
    {"asset": "spindle-8", "tick": 52},
    {"asset": "spindle-10", "tick": 60},
    {"asset": "holdout-pos", "tick": 62},
    {"asset": "holdout-neg", "tick": 62},
    {"asset": "spindle-11", "tick": 64},
    {"asset": "spindle-9", "tick": 70},
]

# 线上评分批次：覆盖边界、并列、较晚事件和一条封存行（spindle-10@60）。
INFER_BATCH = [
    {"asset": "spindle-1", "tick": 20},
    {"asset": "spindle-2", "tick": 24},
    {"asset": "spindle-4", "tick": 24},
    {"asset": "spindle-12", "tick": 30},
    {"asset": "spindle-6", "tick": 50},
    {"asset": "spindle-7", "tick": 50},
    {"asset": "spindle-8", "tick": 52},
    {"asset": "spindle-10", "tick": 60},
    {"asset": "holdout-pos", "tick": 62},
    # 标签到 90 才到达：复核水位 80 时该行仍在覆盖分母中但不算已知。
    {"asset": "spindle-11", "tick": 64},
]

# 混合缺值行：整批必须拒绝，但拒绝详情保留已选证据与缺失通道。
INFER_REJECT = [
    {"asset": "spindle-2", "tick": 24},
    {"asset": "spindle-9", "tick": 70},
    {"asset": "spindle-1", "tick": 20},
]

# 补录后：tick 60 的证据应保持原样，只有 tick 64 能看到新到的温度。
INFER_AFTER = [
    {"asset": "spindle-10", "tick": 60},
    {"asset": "spindle-10", "tick": 64},
    {"asset": "spindle-11", "tick": 64},
]

# 每条输入为什么得到这个期望，以及失败应归到哪一类。
CASES = {
    "demo-same-point-revision": {
        "category": "priority/same-point-id",
        "derivation": "revision-a 与 revision-b 的 observed=18、available=20 相同；按 id 降序选 revision-b。",
    },
    "demo-late-arrival": {
        "category": "late-arrival",
        "derivation": "late-tilt observed=19 更近，但 available=22；tick=20 时不可见，"
                      "只有把采样刻度推进到 22（窗口 [18,22]）才入选（knowledge 不能超过 tick）。",
    },
    "window-lower-inclusive": {
        "category": "boundary/window",
        "derivation": "振动窗口 [20,24]，20 恰在下界且是唯一候选，必须入选。",
    },
    "window-lower-exclusive": {
        "category": "boundary/window",
        "derivation": "振动窗口 [20,24]，19 在下界之外且没有别的候选，振动必须缺失。",
    },
    "knowledge-equal": {
        "category": "boundary/knowledge",
        "derivation": "observed=available=24、knowledge=24；available<=knowledge 应入选。",
    },
    "knowledge-past": {
        "category": "boundary/knowledge",
        "derivation": "observed=23 在窗口内，但 available=25>knowledge=24，当时不可见。",
    },
    "tie-id-desc": {
        "category": "priority/same-point-id",
        "derivation": "tie-a/tie-b observed、available 相同；id 降序选 tie-b（值 6，而非 5）。",
    },
    "tie-identical-id": {
        "category": "priority/same-point-id",
        "derivation": "copy-a/copy-b 读数都是 7；只有 id 降序（copy-b）能区分选择。",
    },
    "tie-arrival-late": {
        "category": "priority/same-point-arrival",
        "derivation": "zeta-early/alpha-late observed=49 且读数相同；knowledge=52 选 available=51 的 alpha-late。",
    },
    "tie-arrival-early": {
        "category": "priority/same-point-arrival",
        "derivation": "knowledge=50 时 alpha-late 尚未到达，只能选 zeta-early。",
    },
    "ranking-observed-first": {
        "category": "priority/ranking",
        "derivation": "observed 29 比 28 更近；虽然 29 到达更晚（29 vs 30），仍按 observed 选 29。",
    },
    "missing-channel": {
        "category": "partial/missing",
        "derivation": "温度窗口 [65,70]，唯一温度观测 64 在窗口外；振动与转速保留，温度缺失。",
    },
    "missing-all": {
        "category": "partial/missing",
        "derivation": "knowledge=18 早于三个通道的所有 available，整行三个通道都缺失。",
    },
    "sealed-base": {
        "category": "sealed/backfill",
        "derivation": "tick 60 时可见温度是 observed=56、available=56 的 t-base；补录的 t-back 到 64 才到达。",
    },
    "sealed-visible": {
        "category": "sealed/backfill",
        "derivation": "tick 64 的窗口 [59,64] 覆盖 observed=59 的 t-back，且 available=64<=64，故选 t-back。",
    },
    "plain-row": {
        "category": "plain",
        "derivation": "观测恰在刻度且 available=knowledge，三个通道齐全，用于训练区正负两类。",
    },
    "label-watermark": {
        "category": "labels/watermark",
        "derivation": "spindle-11 的标签 available=90；cutoff=80 时该行无标签而不可用，cutoff=90 时可用。",
    },
    "label-revision": {
        "category": "labels/watermark",
        "derivation": "spindle-10 的标签在 61 与 90 各有一版；cutoff=80 见旧值，cutoff=90 见新值。",
    },
}

# 探查输入：每条都指向 CASES 的推导说明。
PROBES = [
    {"sample": {"asset": "spindle-1", "tick": 20}, "case": "demo-same-point-revision"},
    {"sample": {"asset": "spindle-1", "tick": 20, "knowledge": 19}, "case": "demo-late-arrival"},
    # knowledge 不能超过 tick，所以迟到观测只能在更晚的刻度上看到：
    # tick=22 的振动窗口 [18,22] 才覆盖 observed=19、available=22 的 late-tilt。
    {"sample": {"asset": "spindle-1", "tick": 22}, "case": "demo-late-arrival"},
    {"sample": {"asset": "spindle-1", "tick": 20, "knowledge": 18}, "case": "missing-all"},
    {"sample": {"asset": "spindle-2", "tick": 24}, "case": "window-lower-inclusive"},
    {"sample": {"asset": "spindle-3", "tick": 24}, "case": "window-lower-exclusive"},
    {"sample": {"asset": "spindle-4", "tick": 24}, "case": "knowledge-equal"},
    {"sample": {"asset": "spindle-5", "tick": 24}, "case": "knowledge-past"},
    {"sample": {"asset": "spindle-6", "tick": 50}, "case": "tie-id-desc"},
    {"sample": {"asset": "spindle-7", "tick": 50}, "case": "tie-identical-id"},
    {"sample": {"asset": "spindle-8", "tick": 52}, "case": "tie-arrival-late"},
    {"sample": {"asset": "spindle-8", "tick": 52, "knowledge": 50}, "case": "tie-arrival-early"},
    {"sample": {"asset": "spindle-12", "tick": 30}, "case": "ranking-observed-first"},
    {"sample": {"asset": "spindle-9", "tick": 70}, "case": "missing-channel"},
    {"sample": {"asset": "spindle-10", "tick": 60}, "case": "sealed-base"},
    {"sample": {"asset": "spindle-11", "tick": 64}, "case": "label-watermark"},
]

# 补录后再次探查：早先刻度不变，新刻度才可见补录。
PROBES_AFTER = [
    {"sample": {"asset": "spindle-10", "tick": 60}, "case": "sealed-base"},
    {"sample": {"asset": "spindle-10", "tick": 64}, "case": "sealed-visible"},
]

SAMPLE_CASES = {
    ("spindle-1", 20, 20): "demo-same-point-revision",
    ("spindle-2", 24, 24): "window-lower-inclusive",
    ("spindle-3", 24, 24): "window-lower-exclusive",
    ("spindle-4", 24, 24): "knowledge-equal",
    ("spindle-5", 24, 24): "knowledge-past",
    ("spindle-12", 30, 30): "ranking-observed-first",
    ("spindle-6", 50, 50): "tie-id-desc",
    ("spindle-7", 50, 50): "tie-identical-id",
    ("spindle-8", 52, 52): "tie-arrival-late",
    ("spindle-11", 64, 64): "label-watermark",
    ("spindle-10", 60, 60): "sealed-base",
    ("spindle-9", 70, 70): "missing-channel",
    ("holdout-pos", 62, 62): "plain-row",
    ("holdout-neg", 62, 62): "plain-row",
}


def describe():
    """渲染“输入 -> 期望”的审查表，供 ``python3 -m tests.fixtures`` 打印。"""
    from . import reference

    lines = ["契约:", f"  {CONTRACT['name']}"]
    for channel in CONTRACT["channels"]:
        lines.append(f"  - {channel['name']}: 窗口 {channel['window']}")
    lines.append("")
    for probe in PROBES:
        sample = probe["sample"]
        expectation = reference.encode(SIGNALS, CONTRACT, sample)
        case = CASES[probe["case"]]
        channel_ids = {item["channel"]: item["id"] for item in expectation["evidence"]}
        lines.append(f"{sample['asset']}@{sample['tick']} knowledge={sample.get('knowledge', sample['tick'])} "
                     f"[{probe['case']}]")
        lines.append(f"  类别: {case['category']}")
        lines.append(f"  推导: {case['derivation']}")
        lines.append(f"  期望: ids={channel_ids} missing={expectation['missing']} vector={expectation['vector']}")
    lines.append("")
    lines.append("冻结样本推导：")
    for sample in SAMPLES:
        key = (sample["asset"], sample["tick"], sample.get("knowledge", sample["tick"]))
        case = CASES[SAMPLE_CASES[key]]
        expectation = reference.encode(SIGNALS, CONTRACT, sample)
        label = reference.label_revision(LABELS, sample["asset"], sample["tick"], LABEL_CUTOFF)
        lines.append(f"  {sample['asset']}@{sample['tick']} k={key[2]} [{SAMPLE_CASES[key]}] "
                     f"partition={'train' if sample['tick'] < SPLIT else 'holdout'} "
                     f"missing={expectation['missing']} label={label and label['value']} "
                     f"usable={expectation['vector'] is not None and label is not None}")
        lines.append(f"    {case['derivation']}")

    lines.append("")
    lines.append("线上评分批次推导：")
    for sample in INFER_BATCH:
        expected = reference.encode(SIGNALS, CONTRACT, sample)
        lines.append(f"  {sample['asset']}@{sample['tick']} ids="
                     f"{ {item['channel']: item['id'] for item in expected['evidence']} } "
                     f"missing={expected['missing']}")
    lines.append("")
    lines.append("整批拒绝样例：")
    for sample in INFER_REJECT:
        expected = reference.encode(SIGNALS, CONTRACT, sample)
        verdict = "整批拒绝" if expected["missing"] else "可评分"
        lines.append(f"  {sample['asset']}@{sample['tick']} missing={expected['missing']} -> {verdict}")
    lines.append("")
    lines.append("补录前后的封存行：")
    for sample in PROBES_AFTER:
        expected = reference.encode([*SIGNALS, *BACKFILL], CONTRACT, sample["sample"])
        lines.append(f"  {sample['sample']['asset']}@{sample['sample']['tick']} [{sample['case']}] "
                     f"ids={ {item['channel']: item['id'] for item in expected['evidence']} }")
    return "\n".join(lines)


if __name__ == "__main__":
    print(describe())
