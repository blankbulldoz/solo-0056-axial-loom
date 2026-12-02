from . import artifacts, features, labels, samples
from .faults import Rejected
from .wire import integer, obj, token


def freeze(db, payload):
    obj(payload, ("name", "contract", "split", "label_cutoff", "samples"))
    name = token(payload["name"], "name")
    contract = artifacts.find(db, "contract", token(payload["contract"], "contract"))
    split = integer(payload["split"], "split", 1)
    cutoff = integer(payload["label_cutoff"], "label_cutoff")
    observations = sorted(samples.batch(payload["samples"], 1000), key=lambda item: (item["tick"], item["asset"]))
    result = []
    counts = {"train": 0, "holdout": 0, "excluded": 0}
    for sample in observations:
        row = features.vector(db, contract, sample)
        label = labels.revision(db, row["asset"], row["tick"], cutoff)
        partition = "train" if row["tick"] < split else "holdout"
        usable = row["vector"] is not None and label is not None
        counts[partition if usable else "excluded"] += 1
        result.append({**row, "label": label, "partition": partition, "usable": usable})
    train = {row["label"]["value"] for row in result if row["usable"] and row["partition"] == "train"}
    if train != {0, 1} or counts["holdout"] < 2:
        raise Rejected("训练区需要两个类别，留出区至少需要两个可用样本", details=counts)
    return artifacts.seal(db, "dataset", {"name": name, "contract": contract["id"], "rows": result,
                                          "split": split, "label_cutoff": cutoff, "counts": counts})
