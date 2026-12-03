"""独立时点特征验算。

本模块刻意不导入 ``axial``。它按 ``PROJECT_SPEC.md`` 的规格从原始观测重算期望：

    对每个通道，在 ``observed`` 属于 ``[tick-window, tick]`` 且
    ``available <= knowledge`` 的观测里，按 ``(observed, available, id)``
    依次降序取第一条。

这样共享的取数实现若把“窗口下界”或“知识时点”写偏，两端会一致地多读或少读，
而独立验算仍会给出规格要求的结果，测试才会失败。
"""

import math


def encode(signals, contract, sample):
    """返回该样本按规格应有的缺失通道、证据与向量。"""
    tick = sample["tick"]
    knowledge = sample.get("knowledge", tick)
    evidence = []
    missing = []
    for spec in contract["channels"]:
        channel = spec["name"]
        candidates = [
            row for row in signals
            if row["asset"] == sample["asset"] and row["channel"] == channel
            and tick - spec["window"] <= row["observed"] <= tick
            and row["available"] <= knowledge
        ]
        if not candidates:
            missing.append(channel)
            continue
        winner = max(candidates, key=lambda row: (row["observed"], row["available"], row["id"]))
        evidence.append({"channel": channel, "id": winner["id"], "observed": winner["observed"],
                         "available": winner["available"], "value": winner["value"]})
    return {"missing": missing, "evidence": evidence,
            "vector": None if missing else [item["value"] for item in evidence]}


def label_revision(labels, asset, tick, cutoff):
    """按标签时间线取 ``available <= cutoff`` 中的最后一版（同刻按 id 降序）。"""
    candidates = [row for row in labels if row["asset"] == asset and row["tick"] == tick
                  and row["available"] <= cutoff]
    return max(candidates, key=lambda row: (row["available"], row["id"])) if candidates else None


def evidence_ids(result):
    """把期望压成 ``{通道: 编号}``，便于与公开入口的报告逐项比对。"""
    return {item["channel"]: item["id"] for item in result["evidence"]}


def normalize(stats, vector):
    return [(value - center) / scale for value, center, scale in
            zip(vector, stats["centers"], stats["scales"], strict=True)]


def probability(margin):
    tail = math.exp(-abs(margin))
    return 1 / (1 + tail) if margin >= 0 else tail / (1 + tail)


def score(model, vector):
    """按模型制品里的公开字段（stats、weights、bias、threshold）独立复算。"""
    encoded = normalize(model["stats"], vector)
    margin = math.fsum((model["bias"], *(weight * value for weight, value
                                         in zip(model["weights"], encoded, strict=True))))
    prob = probability(margin)
    return {"encoded": encoded, "margin": margin, "probability": prob,
            "decision": int(prob >= model["threshold"])}


def metrics(scored):
    """``scored`` 为 ``(truth, decision, probability)``；复算复核报告的计数与覆盖。"""
    counts = {"tp": 0, "tn": 0, "fp": 0, "fn": 0}
    losses = []
    for truth, decision, prob in scored:
        counts[("t" if truth == decision else "f") + ("p" if decision else "n")] += 1
        assigned = prob if truth else 1 - prob
        losses.append(-math.log(max(1e-15, assigned)))
    known = len(losses)
    return {**counts, "known": known,
            "accuracy": (counts["tp"] + counts["tn"]) / known if known else None,
            "log_loss": math.fsum(losses) / known if known else None}
