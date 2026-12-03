from .faults import Rejected
from .wire import integer, obj, rows, token


def ingest(db, payload):
    obj(payload, ("labels",))
    inserted = 0
    for raw in rows(payload["labels"], 2000, "labels"):
        obj(raw, ("id", "asset", "tick", "available", "value"))
        tick = integer(raw["tick"], "tick")
        record = (token(raw["id"], "id"), token(raw["asset"], "asset"), tick,
                  integer(raw["available"], "available", tick), integer(raw["value"], "value", 0, 1))
        prior = db.execute("SELECT * FROM labels WHERE id=?", (record[0],)).fetchone()
        if prior is not None:
            if tuple(prior) != record:
                raise Rejected("标签修订编号已经指向其他内容", status=409)
            continue
        db.execute("INSERT INTO labels VALUES (?, ?, ?, ?, ?)", record)
        inserted += 1
    return {"inserted": inserted}


def revision(db, asset, tick, limit):
    row = db.execute(
        "SELECT id, available, value FROM labels WHERE asset=? AND tick=? AND available<=? "
        "ORDER BY available DESC, id DESC LIMIT 1", (asset, tick, limit),
    ).fetchone()
    return dict(row) if row is not None else None


def visible(db, asset, tick, limit):
    """同一时间线上、按择一顺序（available 降序、同刻 id 降序）排列的全部可见修订。"""
    rows = db.execute(
        "SELECT id, available, value FROM labels WHERE asset=? AND tick=? AND available<=? "
        "ORDER BY available DESC, id DESC", (asset, tick, limit),
    ).fetchall()
    return [dict(row) for row in rows]
