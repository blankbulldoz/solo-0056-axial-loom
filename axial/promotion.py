from . import artifacts, evidence, lanes
from .faults import Rejected
from .wire import integer, obj, token


def publish(db, payload, *, restore=False):
    action = "epoch" if restore else "model"
    obj(payload, ("lane", "expected", action), ("evidence",))
    lane = lanes.parse(payload["lane"])
    expected = integer(payload["expected"], "expected")
    current = lanes.lookup(db, lane)
    active_epoch = current["epoch"] if current else 0
    if expected != active_epoch:
        raise Rejected("现行发布代已经变化", status=409, details={"epoch": active_epoch})
    if restore:
        if "evidence" in payload:
            raise Rejected("回退沿用被恢复代的既有证据，不能另附比较证据")
        origin = integer(payload["epoch"], "epoch", 1)
        previous = lanes.lookup(db, lane, origin)
        if previous is None:
            raise Rejected("通道内没有该历史发布代", status=404)
        model = previous["model"]
        # A restore re-activates weight that was already admitted. It does not
        # run a new comparison or consume a fresh audit: the record keeps the
        # restored generation's original evidence identity.
        record = previous.get("evidence")
        audited = False
    else:
        origin = None
        artifact = artifacts.find(db, "model", token(payload["model"], "model"))
        model = artifact["id"]
        if current is None:
            # Empty lane: first publication keeps its original semantics, a
            # registered model is admitted by its own holdout accuracy alone.
            if "evidence" in payload:
                raise Rejected("空通道首次发布没有可配对的现行模型，不需要比较证据")
            if artifact["validation"]["accuracy"] < lanes.MIN_ACCURACY[lane]:
                raise Rejected("留出准确率低于通道准入要求", details=artifact["validation"])
            record = None
            audited = False
        else:
            if "evidence" not in payload:
                raise Rejected("替换现行模型需要同一冻结评估样本上的配对证据", status=409,
                               details={"current": {"epoch": current["epoch"], "model": current["model"]}})
            record = artifacts.find(db, "evidence", token(payload["evidence"], "evidence"))
            evidence.assert_usable(db, record, lane, artifact["id"], current)
            audited = True
    if current and current["model"] == model and not restore:
        raise Rejected("选择的模型已经生效", status=409)
    db.execute("INSERT INTO releases VALUES (?, ?, ?, ?, ?)",
               (lane, active_epoch + 1, model, origin, None if record is None else record["id"]))
    if audited:
        evidence.bind(db, record, lane, active_epoch + 1)
    return lanes.lookup(db, lane, active_epoch + 1)
