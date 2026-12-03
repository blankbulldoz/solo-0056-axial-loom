from . import artifacts, lanes
from .faults import Rejected
from .wire import integer, obj, rows, token


def _has_binding(contract):
    return any("binding" in spec for spec in contract["channels"])


def active(db, lane):
    result = {}
    for row in db.execute("SELECT * FROM migrations WHERE lane=? AND withdrawn_epoch IS NULL "
                          "ORDER BY generation", (lane,)):
        result[row["asset"]] = dict(row)
    return result


def enroll(db, payload):
    obj(payload, ("lane", "expected", "contract", "assets"))
    lane = lanes.parse(payload["lane"])
    expected = integer(payload["expected"], "expected")
    current = lanes.lookup(db, lane)
    if current is None or expected != current["epoch"]:
        raise Rejected("现行发布代已经变化", status=409,
                       details={"epoch": current["epoch"] if current else 0})
    contract = artifacts.find(db, "contract", token(payload["contract"], "contract"))
    if not _has_binding(contract):
        raise Rejected("切换契约必须包含带绑定的转换通道")
    model = artifacts.find(db, "model", current["model"])
    if model["contract"] != contract["id"]:
        raise Rejected("现行模型与切换契约不一致", status=409)
    # The release already serving assets before the switch is the legacy target
    # for fallback scoring and for later withdrawal.
    if current["restored_from"] is not None:
        raise Rejected("不能在回退发布代上直接登记切换", status=409)
    legacy_epoch = current["epoch"] - 1
    if lanes.lookup(db, lane, legacy_epoch) is None:
        raise Rejected("切换前必须存在可回落的历史发布代", status=409)
    names = [token(item, "asset") for item in rows(payload["assets"], 200, "assets")]
    if len(names) != len(set(names)):
        raise Rejected("同一批中设备不能重复")
    enrolled = active(db, lane)
    if any(name in enrolled for name in names):
        raise Rejected("部分设备已经处于切换中", status=409,
                       details={"assets": [name for name in names if name in enrolled]})
    created = []
    for name in names:
        generation = db.execute(
            "SELECT COALESCE(MAX(generation), 0) + 1 FROM migrations WHERE lane=? AND asset=?",
            (lane, name)).fetchone()[0]
        db.execute("INSERT INTO migrations VALUES (?, ?, ?, ?, ?, NULL)",
                   (lane, name, generation, contract["id"], legacy_epoch))
        created.append({"asset": name, "generation": generation})
    return {"lane": lane, "release_epoch": current["epoch"],
            "legacy_epoch": legacy_epoch, "contract": contract["id"],
            "enrolled": created, "active": sorted(active(db, lane))}


def withdraw(db, payload):
    obj(payload, ("lane", "expected"), ("assets",))
    lane = lanes.parse(payload["lane"])
    expected = integer(payload["expected"], "expected")
    current = lanes.lookup(db, lane)
    if current is None or expected != current["epoch"]:
        raise Rejected("现行发布代已经变化", status=409,
                       details={"epoch": current["epoch"] if current else 0})
    enrolled = active(db, lane)
    if not enrolled:
        raise Rejected("该通道没有进行中的设备切换", status=409)
    if "assets" in payload:
        names = [token(item, "asset") for item in rows(payload["assets"], 200, "assets")]
        if len(names) != len(set(names)):
            raise Rejected("同一批中设备不能重复")
        unknown = [name for name in names if name not in enrolled]
        if unknown:
            raise Rejected("部分设备没有进行中的切换", status=409,
                           details={"assets": unknown})
        targets = names
    else:
        targets = sorted(enrolled)
    legacy_epoch = min(item["release_epoch"] for item in enrolled.values())
    previous = lanes.lookup(db, lane, legacy_epoch)
    if previous is None:
        raise Rejected("切换前的历史发布代已经不存在", status=409)
    if current["model"] == previous["model"]:
        raise Rejected("现行模型已经是切换前模型，无需撤回", status=409)
    restored_epoch = current["epoch"] + 1
    db.execute("INSERT INTO releases VALUES (?, ?, ?, ?)",
               (lane, restored_epoch, previous["model"], previous["epoch"]))
    for name in targets:
        db.execute("UPDATE migrations SET withdrawn_epoch=? WHERE lane=? AND asset=? AND generation=?",
                   (restored_epoch, lane, name, enrolled[name]["generation"]))
    return {"lane": lane, "withdrawn": targets, "release": lanes.lookup(db, lane),
            "active": sorted(active(db, lane))}


def overview(db):
    rows_ = db.execute("SELECT * FROM migrations ORDER BY lane, asset, generation").fetchall()
    return [dict(row) for row in rows_]
