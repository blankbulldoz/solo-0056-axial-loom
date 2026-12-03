from . import artifacts, features, lanes, migrations, prediction, samples
from .faults import Rejected
from .wire import integer, obj

FALLBACK_REASON = "新版配对不完整，回落旧摄氏模型"
REJECT_REASON = "新版配对不完整且旧摄氏通道也不足，无法评分"


def _score(model, row, route):
    return {**row, "status": "scored", "route": route,
            **prediction.compute(model, row["vector"])}


def _legacy_route(release, model):
    return {"mode": "legacy", "lane": release["lane"], "epoch": release["epoch"],
            "model": model["id"]}


def _legacy_infer(db, release, contract, model, requested):
    encoded = [features.vector(db, contract, sample) for sample in requested]
    missing = [row for row in encoded if row["missing"]]
    if missing:
        raise Rejected("有请求缺少可见通道，全批未发出评分", details={"rows": missing})
    return [{**row, **prediction.compute(model, row["vector"])} for row in encoded]


def _mixed_infer(db, release, new_contract, new_model, legacy_contract, legacy_model,
                 requested, enrolled):
    result = []
    for sample in requested:
        name = sample["asset"]
        if name not in enrolled:
            row = features.vector(db, legacy_contract, sample)
            if row["missing"]:
                result.append({**sample, "status": "rejected", "missing": row["missing"],
                               "evidence": row["evidence"], "route": _legacy_route(release, legacy_model),
                               "reason": "旧设备缺少旧契约通道"})
                continue
            result.append(_score(legacy_model, row, _legacy_route(release, legacy_model)))
            continue
        entry = enrolled[name]
        switched = features.vector(db, new_contract, sample)
        if not switched["missing"]:
            result.append(_score(new_model, switched,
                                 {"mode": "switched", "lane": release["lane"],
                                  "epoch": release["epoch"], "model": new_model["id"],
                                  "migration_generation": entry["generation"]}))
            continue
        old = features.vector(db, legacy_contract, sample)
        if old["missing"]:
            result.append({**sample, "status": "rejected",
                           "missing": switched["missing"], "evidence": switched["evidence"],
                           "fallback_missing": old["missing"], "fallback_evidence": old["evidence"],
                           "route": {"mode": "switched", "lane": release["lane"],
                                     "epoch": release["epoch"], "model": new_model["id"],
                                     "migration_generation": entry["generation"]},
                           "reason": REJECT_REASON})
        else:
            result.append(_score(legacy_model, old,
                                 {"mode": "fallback", "lane": release["lane"],
                                  "epoch": release["epoch"], "model": legacy_model["id"],
                                  "migration_generation": entry["generation"],
                                  "fallback_from_missing": switched["missing"],
                                  "reason": FALLBACK_REASON}))
    return result


def infer(db, payload):
    obj(payload, ("lane", "samples"), ("expected",))
    lane = lanes.parse(payload["lane"])
    requested = samples.batch(payload["samples"], 200)
    release = lanes.lookup(db, lane)
    if release is None:
        raise Rejected("通道尚未发布模型", status=409)
    if "expected" in payload and integer(payload["expected"], "expected") != release["epoch"]:
        raise Rejected("现行发布代已经变化", status=409, details={"epoch": release["epoch"]})
    enrolled = migrations.active(db, lane)
    if not enrolled:
        model = artifacts.find(db, "model", release["model"])
        contract = artifacts.find(db, "contract", model["contract"])
        rows_ = _legacy_infer(db, release, contract, model, requested)
        document = {"release": release, "contract": contract["id"], "rows": rows_,
                    "size": len(rows_)}
    else:
        new_model = artifacts.find(db, "model", release["model"])
        new_contract = artifacts.find(db, "contract", new_model["contract"])
        legacy_epoch = min(entry["release_epoch"] for entry in enrolled.values())
        legacy_release = lanes.lookup(db, lane, legacy_epoch)
        legacy_model = artifacts.find(db, "model", legacy_release["model"])
        legacy_contract = artifacts.find(db, "contract", legacy_model["contract"])
        rows_ = _mixed_infer(db, release, new_contract, new_model, legacy_contract,
                             legacy_model, requested, enrolled)
        document = {"release": release,
                    "contract": new_contract["id"], "legacy_contract": legacy_contract["id"],
                    "migration": {"enrolled_assets": sorted(enrolled)},
                    "rows": rows_, "size": len(rows_),
                    "scored": sum(1 for row in rows_ if row["status"] == "scored"),
                    "rejected": sum(1 for row in rows_ if row["status"] == "rejected")}
    return artifacts.seal(db, "batch", document)
