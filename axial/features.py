from . import artifacts, contracts, samples, signals
from .wire import obj, token


def calibrated(db, spec, sample):
    """Build a calibrated-count feature for one sample tick.

    The count and its calibration offset must share the same event time
    (observed). Either side may arrive late; while a visible counterpart is
    missing the feature is not derivable and every already-visible source is
    retained as evidence.
    """
    channel = spec["name"]
    binding = spec["binding"]
    count = signals.latest(db, sample["asset"], binding["count"],
                           sample["tick"] - spec["window"], sample["tick"], sample["knowledge"])
    if count is None:
        return {"missing": {"channel": channel, "reason": "缺少可见原始计数"},
                "evidence": []}
    offset = signals.pair_at(db, sample["asset"], binding["offset"],
                             count["observed"], sample["knowledge"])
    available = [{"channel": binding["count"], **dict(count)}]
    if offset is None:
        return {"missing": {"channel": channel,
                            "reason": "原始计数缺少同一测量时刻的校准偏移",
                            "count": dict(count)},
                "evidence": available}
    value = contracts.COUNT_STEP_CELSIUS * count["value"] + offset["value"]
    return {"missing": None,
            "evidence": [{
                "channel": channel, "observed": count["observed"],
                "value": value, "binding": binding["type"],
                "scale": contracts.COUNT_STEP_CELSIUS,
                "count": dict(count), "offset": dict(offset),
            }]}


def vector(db, contract, sample):
    tick = sample["tick"]
    evidence = []
    missing = []
    values = []
    for spec in contract["channels"]:
        if "binding" in spec:
            built = calibrated(db, spec, sample)
        else:
            row = signals.latest(db, sample["asset"], spec["name"],
                                 tick - spec["window"], tick, sample["knowledge"])
            built = {"missing": None, "evidence": [{"channel": spec["name"], **dict(row)}]} \
                if row is not None else {"missing": spec["name"], "evidence": []}
        evidence.extend(built["evidence"])
        if built["missing"] is not None:
            missing.append(built["missing"])
        else:
            values.append(built["evidence"][-1]["value"])
    return {**sample, "missing": missing, "evidence": evidence,
            "vector": None if missing else values}


def inspect(db, payload):
    obj(payload, ("contract", "sample"))
    contract = artifacts.find(db, "contract", token(payload["contract"], "contract"))
    return vector(db, contract, samples.parse(payload["sample"]))
