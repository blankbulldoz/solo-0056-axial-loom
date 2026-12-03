from .faults import Rejected
from .wire import integer, number, obj, rows, token


def ingest(db, payload):
    obj(payload, ("signals",))
    inserted = 0
    for raw in rows(payload["signals"], 2000, "signals"):
        obj(raw, ("id", "asset", "channel", "observed", "available", "value"))
        observed = integer(raw["observed"], "observed")
        record = (token(raw["id"], "id"), token(raw["asset"], "asset"), token(raw["channel"], "channel"),
                  observed, integer(raw["available"], "available", observed), number(raw["value"], "value"))
        prior = db.execute("SELECT * FROM signals WHERE id=?", (record[0],)).fetchone()
        if prior is not None:
            if tuple(prior) != record:
                raise Rejected("观测编号已经指向其他内容", status=409)
            continue
        db.execute("INSERT INTO signals VALUES (?, ?, ?, ?, ?, ?)", record)
        inserted += 1
    return {"inserted": inserted}


def latest(db, asset, channel, lower, tick, knowledge):
    return db.execute(
        "SELECT id, observed, available, value FROM signals "
        "WHERE asset=? AND channel=? AND observed BETWEEN ? AND ? AND available<=? "
        "ORDER BY observed DESC, available DESC, id DESC LIMIT 1",
        (asset, channel, lower, tick, knowledge),
    ).fetchone()


def pair_at(db, asset, channel, observed, knowledge):
    """Pick the latest revision of one channel whose event time matches exactly.

    Calibration offsets belong to the measurement instant of the raw count they
    accompany, so the offset is joined on an equal observed tick, while its own
    arrival time still has to be visible at the knowledge cutoff.
    """
    return db.execute(
        "SELECT id, observed, available, value FROM signals "
        "WHERE asset=? AND channel=? AND observed=? AND available<=? "
        "ORDER BY available DESC, id DESC LIMIT 1",
        (asset, channel, observed, knowledge),
    ).fetchone()
