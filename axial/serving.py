from . import artifacts, features, lanes, prediction, samples, signals
from .faults import Rejected
from .wire import integer, obj


def infer(db, payload):
    obj(payload, ("lane", "samples"), ("expected",))
    lane = lanes.parse(payload["lane"])
    requested = samples.batch(payload["samples"], 200)
    release = lanes.lookup(db, lane)
    if release is None:
        raise Rejected("通道尚未发布模型", status=409)
    if "expected" in payload and integer(payload["expected"], "expected") != release["epoch"]:
        raise Rejected("现行发布代已经变化", status=409, details={"epoch": release["epoch"]})
    model = artifacts.find(db, "model", release["model"])
    contract = artifacts.find(db, "contract", model["contract"])
    encoded = [features.vector(db, contract, sample) for sample in requested]
    missing = [row for row in encoded if row["missing"]]
    if missing:
        raise Rejected("有请求缺少可见通道，全批未发出评分", details={"rows": missing})
    result = [{**row, **prediction.compute(model, row["vector"])} for row in encoded]
    return artifacts.seal(db, "batch", {"release": release, "contract": contract["id"], "rows": result,
                                        "size": len(result), "signal_watermark": signals.latest_seq(db)})
