from uuid import uuid4

from . import artifacts, logistic, metrics, normalization, prediction
from .faults import Rejected
from .wire import integer, number, obj, token


def partition(dataset, selection):
    return [row for row in dataset["rows"] if row["partition"] == selection and row["usable"]]


def start(db, payload):
    obj(payload, ("dataset", "steps", "rate", "threshold"))
    dataset = artifacts.find(db, "dataset", token(payload["dataset"], "dataset"))
    stats = normalization.fit([row["vector"] for row in partition(dataset, "train")])
    return artifacts.seal(db, "run", {
        "seed": uuid4().hex, "dataset": dataset["id"], "contract": dataset["contract"],
        "steps": integer(payload["steps"], "steps", 1, 20000),
        "rate": number(payload["rate"], "rate", 0.000001, 1),
        "threshold": number(payload["threshold"], "threshold", 0.001, 0.999),
        "stats": stats, "weights": [0.0] * len(stats["centers"]), "bias": 0.0,
        "cursor": 0, "state": "ready", "holdout": None,
    })


def assess(run, dataset):
    results = [{"asset": row["asset"], "tick": row["tick"], "label": row["label"],
                **prediction.compute(run, row["vector"])} for row in partition(dataset, "holdout")]
    return {"rows": results, "metrics": metrics.summarize(
        (row["label"]["value"], row["decision"], row["probability"]) for row in results)}


def advance(db, payload):
    obj(payload, ("run", "expected_cursor", "count"))
    run = artifacts.find(db, "run", token(payload["run"], "run"))
    expected = integer(payload["expected_cursor"], "expected_cursor")
    count = integer(payload["count"], "count", 1, 2000)
    if run["cursor"] != expected:
        raise Rejected("训练游标已经变化", status=409, details={"cursor": run["cursor"]})
    if run["state"] == "complete":
        raise Rejected("训练已经完成", status=409)
    dataset = artifacts.find(db, "dataset", run["dataset"])
    prepared = [(normalization.apply(run["stats"], row["vector"]), row["label"]["value"])
                for row in partition(dataset, "train")]
    stop = min(expected + count, run["steps"])
    for offset in range(expected, stop):
        vector, truth = prepared[offset % len(prepared)]
        run["weights"], run["bias"] = logistic.step(run["weights"], run["bias"], vector, truth, run["rate"])
    run["cursor"] = stop
    run["state"] = "complete" if stop == run["steps"] else "training"
    if run["state"] == "complete":
        run["holdout"] = assess(run, dataset)
    artifacts.update(db, "run", run)
    return run
