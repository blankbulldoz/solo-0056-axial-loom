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
            if tuple(prior)[:6] != record:
                raise Rejected("观测编号已经指向其他内容", status=409)
            continue
        seq = (db.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM signals").fetchone()[0])
        db.execute("INSERT INTO signals VALUES (?, ?, ?, ?, ?, ?, ?)", (*record, seq))
        inserted += 1
    return {"inserted": inserted}


def latest(db, asset, channel, lower, tick, knowledge):
    return db.execute(
        "SELECT id, observed, available, value FROM signals "
        "WHERE asset=? AND channel=? AND observed BETWEEN ? AND ? AND available<=? "
        "ORDER BY observed DESC, available DESC, id DESC LIMIT 1",
        (asset, channel, lower, tick, knowledge),
    ).fetchone()


def latest_seq(db):
    return db.execute("SELECT COALESCE(MAX(seq), 0) FROM signals").fetchone()[0]


def choose(db, asset, channel, lower, tick, knowledge, *, visibility=None, watermark=None):
    """Point-in-time winner under a hypothetical availability timeline.

    ``visibility`` maps signal id to the arrival tick used in the counterfactual;
    ids absent from it keep their stored arrival. ``watermark`` restricts the
    search to observations already ingested when the reviewed batch was sealed.
    """
    clauses = ["asset=?", "channel=?", "observed BETWEEN ? AND ?"]
    params = [asset, channel, lower, tick]
    if watermark is not None:
        clauses.append("seq<=?")
        params.append(watermark)
    rows = db.execute(
        f"SELECT id, observed, available, value, seq FROM signals WHERE {' AND '.join(clauses)}",
        params,
    ).fetchall()
    eligible = []
    for row in rows:
        arrival = visibility.get(row["id"], row["available"]) if visibility is not None else row["available"]
        if arrival <= knowledge:
            eligible.append((row["observed"], arrival, row["id"], dict(row), arrival))
    if not eligible:
        return None
    eligible.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    _, arrival, _, record, _ = eligible[0]
    return {"id": record["id"], "observed": record["observed"], "available": arrival,
            "value": record["value"], "seq": record["seq"]}
