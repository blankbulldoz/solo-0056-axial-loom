from . import artifacts, features, lanes, prediction, samples
from .faults import Rejected
from .wire import integer, number, obj


#: 单样本排队入口未显式给出预算时的默认等待秒数。
QUEUE_DEFAULT_BUDGET = 2.0
#: 排队预算上下界（秒），与 HTTP 层请求体上限共同约束长阻塞。
QUEUE_BUDGET_MIN = 0.001
QUEUE_BUDGET_MAX = 60.0


def parse_budget(payload):
    """预算以受理时刻为起点；``budget_ms``（整数毫秒）优先于 ``budget``（秒）。"""
    if "budget_ms" in payload:
        return integer(payload["budget_ms"], "budget_ms", 1, int(QUEUE_BUDGET_MAX * 1000)) / 1000.0
    if "budget" in payload:
        return number(payload["budget"], "budget", QUEUE_BUDGET_MIN, QUEUE_BUDGET_MAX)
    return QUEUE_DEFAULT_BUDGET


def accept_score(db, payload):
    """单样本排队入口的受理阶段：校验请求并钉扎受理时的通道发布代。

    返回 ``(lane, sample, budget_seconds, release)``。此函数只做短事务读，
    不阻塞等待合批；调用方随后把票据交给 :class:`axial.queueing.QueueHub`。
    """
    obj(payload, ("lane", "sample"), ("expected", "budget", "budget_ms"))
    lane = lanes.parse(payload["lane"])
    sample = samples.parse(payload["sample"])
    budget = parse_budget(payload)
    release = lanes.lookup(db, lane)
    if release is None:
        raise Rejected("通道尚未发布模型，单样本排队入口暂不受理", status=409)
    if "expected" in payload:
        expected = integer(payload["expected"], "expected")
        if expected != release["epoch"]:
            raise Rejected("受理时现行发布代已经变化", status=409,
                           details={"epoch": release["epoch"], "expected": expected})
    return lane, sample, budget, release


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
                                        "size": len(result)})
