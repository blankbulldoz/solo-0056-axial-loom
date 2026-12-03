from . import artifacts, training
from .faults import Rejected
from .wire import obj, token


def register(db, payload):
    obj(payload, ("run",))
    run = training.normalize(artifacts.find(db, "run", token(payload["run"], "run")))
    if run["state"] != "complete":
        raise Rejected("只有完成训练的运行可登记", status=409)
    names = ("dataset", "contract", "threshold", "stats", "weights", "bias")
    return artifacts.seal(db, "model", {
        "run": run["id"], "algorithm": "logistic-sgd-1",
        "prefix": training.descriptor(db, run, run["steps"]),
        "validation": run["holdout"]["metrics"], **{name: run[name] for name in names},
    })
