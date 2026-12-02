from . import artifacts, lanes
from .faults import Rejected
from .wire import integer, obj, token


def publish(db, payload, *, restore=False):
    action = "epoch" if restore else "model"
    obj(payload, ("lane", "expected", action))
    lane = lanes.parse(payload["lane"])
    expected = integer(payload["expected"], "expected")
    current = lanes.lookup(db, lane)
    active_epoch = current["epoch"] if current else 0
    if expected != active_epoch:
        raise Rejected("现行发布代已经变化", status=409, details={"epoch": active_epoch})
    if restore:
        origin = integer(payload["epoch"], "epoch", 1)
        previous = lanes.lookup(db, lane, origin)
        if previous is None:
            raise Rejected("通道内没有该历史发布代", status=404)
        model = previous["model"]
    else:
        origin = None
        artifact = artifacts.find(db, "model", token(payload["model"], "model"))
        if artifact["validation"]["accuracy"] < lanes.MIN_ACCURACY[lane]:
            raise Rejected("留出准确率低于通道准入要求", details=artifact["validation"])
        model = artifact["id"]
    if current and current["model"] == model:
        raise Rejected("选择的模型已经生效", status=409)
    db.execute("INSERT INTO releases VALUES (?, ?, ?, ?)", (lane, active_epoch + 1, model, origin))
    return lanes.lookup(db, lane)
