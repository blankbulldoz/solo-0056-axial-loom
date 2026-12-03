"""演示主轴温度输入从摄氏通道平滑切换到「原始计数 + 同时刻校准偏移」。

全程经真实 HTTP 入口操作，覆盖：
1. 旧摄氏模型先发布，新版计数契约训练出的模型以新发布代进入同一通道；
2. 按设备登记切换；混合批里切换设备走新版、旧设备走旧版；
3. 新版配对不完整时，有旧摄氏证据可回落旧模型，否则给出可解释拒绝；
4. 补录偏移后重查、撤回切换后重查，历史批次的证据保持不变；
5. 每行历史评分都能查到实际模型、发布代和转换证据。
"""

from axial.demo_data import inputs

from .lifecycle import advance, begin, detail, freeze, publish

TICKS = [20 + 10 * index for index in range(18)]
ENROLLED = ["spindle-1", "spindle-2"]
OFFSET_STEP = 0.1
CALIBRATION = {"spindle-1": 1.5, "spindle-2": -1.0}
COUNT_CHANNEL = "temperature-raw"
OFFSET_CHANNEL = "temperature-offset"


def _baseline_temperature(asset, tick):
    index = TICKS.index(tick)
    truth = index % 2
    return 35 + 10 * truth + index % 3


def _switch_signals():
    signals, labels = [], []
    # 训练刻度：计数与偏移在同一测量时刻成对出现，偏移按设备固定。
    for tick in TICKS:
        index = TICKS.index(tick)
        for asset in ENROLLED:
            celsius = _baseline_temperature(asset, tick)
            shift = CALIBRATION[asset]
            count = round((celsius - shift) / OFFSET_STEP)
            signals += [
                {"id": f"raw-{asset}-{tick}", "asset": asset, "channel": COUNT_CHANNEL,
                 "observed": tick - 2, "available": tick - 1, "value": count},
                {"id": f"off-{asset}-{tick}", "asset": asset, "channel": OFFSET_CHANNEL,
                 "observed": tick - 2, "available": tick - 1, "value": shift},
                {"id": f"vib-{asset}-{tick}", "asset": asset, "channel": "vibration",
                 "observed": tick - 2, "available": tick - 1,
                 "value": 2 + 5 * (index % 2) + (index % 3) / 5},
                {"id": f"rpm-{asset}-{tick}", "asset": asset, "channel": "rpm",
                 "observed": tick - 2, "available": tick - 1, "value": 1400},
            ]
            labels.append({"id": f"tag-{asset}-{tick}", "asset": asset, "tick": tick,
                           "available": tick + 3, "value": index % 2})

    # 推理刻度（不在训练集合内）。
    def add_sample(signals, labels, asset, tick, truth, *, offset_available,
                   offset_observed=None, raw_available=None, with_celsius=True,
                   with_raw=True, label=True):
        shift = CALIBRATION.get(asset, 0.0)
        celsius = 40 + 10 * truth
        raw_observed = tick - 2
        if with_raw:
            signals.append({"id": f"raw-{asset}-{tick}", "asset": asset, "channel": COUNT_CHANNEL,
                            "observed": raw_observed,
                            "available": raw_available if raw_available is not None else tick - 1,
                            "value": round((celsius - shift) / OFFSET_STEP)})
        if offset_available is not None:
            signals.append({"id": f"off-{asset}-{tick}", "asset": asset, "channel": OFFSET_CHANNEL,
                            "observed": offset_observed if offset_observed is not None else raw_observed,
                            "available": offset_available, "value": shift})
        signals += [
            {"id": f"vib-{asset}-{tick}", "asset": asset, "channel": "vibration",
             "observed": tick - 2, "available": tick - 1, "value": 2 + 5 * truth},
            {"id": f"rpm-{asset}-{tick}", "asset": asset, "channel": "rpm",
             "observed": tick - 2, "available": tick - 1, "value": 1400},
        ]
        if with_celsius:
            signals.append({"id": f"cel-{asset}-{tick}", "asset": asset, "channel": "temperature",
                            "observed": tick - 2, "available": tick - 1, "value": celsius})
        if label:
            labels.append({"id": f"tag-{asset}-{tick}", "asset": asset, "tick": tick,
                           "available": tick + 3, "value": truth})

    # spindle-1：同测量时刻，偏移晚到（一早一晚到达），首批只能回落，补录后可切换。
    add_sample(signals, labels, "spindle-1", 200, 1, offset_available=205)
    # spindle-2：两条都在窗口内但发生时点不同，无法配对，靠旧摄氏回落。
    add_sample(signals, labels, "spindle-2", 210, 0, offset_available=205, offset_observed=203)
    # spindle-4：切换设备但缺新版配对（无计数也无偏移），也没有旧摄氏温度 -> 可解释拒绝。
    add_sample(signals, labels, "spindle-4", 200, 0, offset_available=None,
               with_celsius=False, with_raw=False, label=False)
    # spindle-3：未切换的旧设备，继续走旧摄氏模型。
    add_sample(signals, labels, "spindle-3", 200, 0, offset_available=None)
    return signals, labels


def _switch_contract():
    return {"name": "spindle-count-calibrated", "channels": [
        {"name": "vibration", "window": 4},
        {"name": "temperature", "window": 5, "binding": {
            "type": "calibrated-count", "count": COUNT_CHANNEL, "offset": OFFSET_CHANNEL}},
        {"name": "rpm", "window": 5},
    ]}


def _train_model(call, dataset):
    run = advance(call, begin(call, dataset), 120)
    return call("/api/models", {"run": run["id"]})


def migration(call):
    # 1) 基线：旧摄氏契约与 M1 在 line 通道成为第 1 代。
    seed = {"samples": [{"asset": f"spindle-{index % 3 + 1}", "tick": tick}
                        for index, tick in enumerate(TICKS)],
            "split": 130, "label_cutoff": 200}
    baseline_contract = call("/api/contracts", {
        "name": "spindle-baseline", "channels": [
            {"name": "vibration", "window": 4}, {"name": "temperature", "window": 5},
            {"name": "rpm", "window": 5}]})
    demo = inputs()
    call("/api/signals", {"signals": demo["signals"]})
    call("/api/labels", {"labels": demo["labels"]})
    extra_signals, extra_labels = _switch_signals()
    call("/api/signals", {"signals": extra_signals})
    call("/api/labels", {"labels": extra_labels})
    baseline_dataset, _ = freeze(call, seed, baseline_contract)
    m1_artifact = _train_model(call, baseline_dataset)
    assert m1_artifact["contract"] == baseline_contract["id"]
    m1 = m1_artifact["id"]
    first = publish(call, {"id": m1}, 0)
    assert first["epoch"] == 1

    # 2) 新版计数契约 + 同分布训练，M2 达到通道准入后成为第 2 代。
    c2 = call("/api/contracts", _switch_contract())
    d2_body = {"name": "count-fold", "contract": c2["id"], "samples": seed["samples"],
               "split": seed["split"], "label_cutoff": seed["label_cutoff"]}
    d2 = call("/api/datasets", d2_body)
    assert d2["counts"]["excluded"] == 6  # 未切换的 spindle-3 行没有计数来源
    m2 = _train_model(call, d2)
    assert m2["validation"]["accuracy"] >= 0.75 and m2["contract"] == c2["id"]
    second = publish(call, m2, first["epoch"])
    assert second["epoch"] == 2 and second["model"] == m2["id"]

    # 3) 按设备登记切换；只接受与现行模型同契约、且预期代正确的请求。
    call("/api/migrations", {"lane": "line", "expected": 2, "contract": baseline_contract["id"],
                             "assets": ENROLLED}, expected=422)
    call("/api/migrations", {"lane": "line", "expected": 1, "contract": c2["id"],
                             "assets": ENROLLED}, expected=409)
    enrolled = call("/api/migrations", {"lane": "line", "expected": 2,
                                        "contract": c2["id"], "assets": [*ENROLLED, "spindle-4"]})
    assert enrolled["enrolled"] == [{"asset": "spindle-1", "generation": 1},
                                    {"asset": "spindle-2", "generation": 1},
                                    {"asset": "spindle-4", "generation": 1}]
    call("/api/migrations", {"lane": "line", "expected": 2, "contract": c2["id"],
                             "assets": ["spindle-1"]}, expected=409)
    assert any(item["asset"] == "spindle-2" for item in call("/api/catalog")["migrations"])

    # 4) 跨切换边界的混合批：四种去向一次发齐。
    mixed_samples = [
        {"asset": "spindle-1", "tick": 200},
        {"asset": "spindle-2", "tick": 210},
        {"asset": "spindle-4", "tick": 200},
        {"asset": "spindle-3", "tick": 200},
    ]
    batch = call("/api/infer", {"lane": "line", "expected": 2, "samples": mixed_samples})
    assert batch["scored"] == 3 and batch["rejected"] == 1
    by_asset = {row["asset"]: row for row in batch["rows"]}

    s1 = by_asset["spindle-1"]
    assert s1["status"] == "scored" and s1["route"]["mode"] == "fallback"
    assert s1["route"]["epoch"] == 2 and s1["route"]["model"] == m1
    assert s1["route"]["fallback_from_missing"][0]["reason"].startswith("原始计数缺少同一测量时刻")

    s2 = by_asset["spindle-2"]
    assert s2["status"] == "scored" and s2["route"]["mode"] == "fallback"
    assert s2["route"]["model"] == m1
    assert s2["route"]["fallback_from_missing"][0]["channel"] == "temperature"

    s4 = by_asset["spindle-4"]
    assert s4["status"] == "rejected" and s4["reason"].endswith("无法评分")
    assert s4["missing"][0]["reason"] == "缺少可见原始计数"
    assert "temperature" in s4["fallback_missing"]

    s3 = by_asset["spindle-3"]
    assert s3["status"] == "scored" and s3["route"] == {"mode": "legacy", "lane": "line",
                                                        "epoch": 2, "model": m1}

    # 5) 历史评分可逐行追查模型、发布代与转换证据。
    reopened = detail(call, "batch", batch)
    assert reopened == batch
    frozen_row = next(item for item in d2["rows"]
                      if item["asset"] == "spindle-1" and item["usable"])
    converted = next(item for item in frozen_row["evidence"] if item["channel"] == "temperature")
    assert converted["binding"] == "calibrated-count" and converted["scale"] == 0.1
    assert converted["value"] == 0.1 * converted["count"]["value"] + converted["offset"]["value"]
    assert converted["count"]["observed"] == converted["offset"]["observed"]

    review = call("/api/review", {"batch": batch["id"], "label_cutoff": 230})
    assert review["metrics"]["known"] == 3 and review["metrics"]["coverage"] == 0.75
    assert all(item["route"] is not None for item in review["rows"])

    # 6) 补录 spindle-1 的同时刻偏移后重查：同一刻度此时已能见到偏移，该行改为新版模型与新证据。
    backfill = {"id": "off-spindle-1-200-revised", "asset": "spindle-1",
                "channel": OFFSET_CHANNEL,
                "observed": 198, "available": 200, "value": CALIBRATION["spindle-1"]}
    call("/api/signals", {"signals": [backfill]})
    rerun = call("/api/infer", {"lane": "line", "expected": 2,
                                "samples": [{"asset": "spindle-1", "tick": 200, "knowledge": 200}]})
    row = rerun["rows"][0]
    assert row["route"]["mode"] == "switched" and row["route"]["model"] == m2["id"]
    converted_now = next(item for item in row["evidence"] if item["channel"] == "temperature")
    assert converted_now["offset"]["id"] == "off-spindle-1-200-revised"
    assert converted_now["count"]["observed"] == 198
    assert converted_now["value"] == 0.1 * converted_now["count"]["value"] + CALIBRATION["spindle-1"]
    # 原批次是不可变证据，补录不改变其回落结论。
    assert detail(call, "batch", batch)["rows"][0]["route"]["mode"] == "fallback"

    # 7) 撤回切换：通道回到切换前模型的新发布代，全部设备按旧契约评分。
    withdrawn = call("/api/migrations/withdraw", {"lane": "line", "expected": 2})
    assert withdrawn["release"]["epoch"] == 3 and withdrawn["release"]["model"] == m1
    assert withdrawn["release"]["restored_from"] == 1 and withdrawn["active"] == []
    legacy_batch = call("/api/infer", {"lane": "line", "expected": 3,
                                       "samples": [mixed_samples[0], mixed_samples[1], mixed_samples[3]]})
    assert all("route" not in row for row in legacy_batch["rows"])
    assert all(row["asset"] in {"spindle-1", "spindle-2", "spindle-3"} for row in legacy_batch["rows"])
    # 撤回后旧设备缺摄氏通道仍按普通通道规则整批拒绝。
    call("/api/infer", {"lane": "line", "expected": 3, "samples": mixed_samples}, expected=422)
    call("/api/migrations/withdraw", {"lane": "line", "expected": 3}, expected=409)

    print("兼容切换：混合批各行按设备走新版/回落/拒绝/旧版；补录与撤回后重查证据均可追溯")
