from . import artifacts, labels, metrics
from .wire import integer, obj, token


def evaluate(db, payload):
    obj(payload, ("batch", "label_cutoff"))
    batch = artifacts.find(db, "batch", token(payload["batch"], "batch"))
    cutoff = integer(payload["label_cutoff"], "label_cutoff")
    items = []
    for row in batch["rows"]:
        label = labels.revision(db, row["asset"], row["tick"], cutoff)
        items.append({"asset": row["asset"], "tick": row["tick"], "label": label,
                      "decision": row["decision"], "probability": row["probability"]})
    report = metrics.summarize((row["label"]["value"], row["decision"], row["probability"])
                               for row in items if row["label"] is not None)
    report["coverage"] = report["known"] / batch["size"]
    return artifacts.seal(db, "review", {"batch": batch["id"], "release": batch["release"],
                                         "label_cutoff": cutoff, "rows": items, "metrics": report})
