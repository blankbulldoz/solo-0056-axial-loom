from . import artifacts, labels, metrics
from .wire import integer, obj, token


def evaluate(db, payload):
    obj(payload, ("batch", "label_cutoff"))
    batch = artifacts.find(db, "batch", token(payload["batch"], "batch"))
    cutoff = integer(payload["label_cutoff"], "label_cutoff")
    items = []
    for row in batch["rows"]:
        label = labels.revision(db, row["asset"], row["tick"], cutoff)
        if row.get("status") == "rejected":
            items.append({"asset": row["asset"], "tick": row["tick"], "label": label,
                          "status": "rejected", "reason": row["reason"], "route": row["route"]})
            continue
        items.append({"asset": row["asset"], "tick": row["tick"], "label": label,
                      "status": "scored", "route": row.get("route"),
                      "decision": row["decision"], "probability": row["probability"]})
    scored = [row for row in items if row["status"] == "scored"]
    report = metrics.summarize((row["label"]["value"], row["decision"], row["probability"])
                               for row in scored if row["label"] is not None)
    report["coverage"] = report["known"] / batch["size"]
    return artifacts.seal(db, "review", {"batch": batch["id"], "release": batch["release"],
                                         "label_cutoff": cutoff, "rows": items, "metrics": report})
