from functools import partial

from . import (catalog, contracts, datasets, demo_data, features, labels, models, promotion, reconcile, serving,
               signals, training, validation, validation_demo)
from .faults import Rejected


ACTIONS = {
    "/api/signals": (signals.ingest, True),
    "/api/labels": (labels.ingest, True),
    "/api/contracts": (contracts.register, True),
    "/api/probe": (features.inspect, False),
    "/api/datasets": (datasets.freeze, True),
    "/api/validation-plans": (validation.plan, True),
    "/api/validation-plans/compare": (validation.compare, True),
    "/api/validation-plans/cost": (validation.cost, True),
    "/api/train": (training.start, True),
    "/api/advance": (training.advance, True),
    "/api/models": (models.register, True),
    "/api/publish": (promotion.publish, True),
    "/api/restore": (partial(promotion.publish, restore=True), True),
    "/api/infer": (serving.infer, True),
    "/api/review": (reconcile.evaluate, True),
}


def act(storage, path, payload):
    if path not in ACTIONS:
        raise Rejected("找不到对应入口", status=404)
    operation, write = ACTIONS[path]
    with storage.transaction(write=write) as db:
        return operation(db, payload)


def read(storage, path):
    if path == "/api/demo-inputs":
        return demo_data.inputs()
    if path == "/api/validation-demo":
        return validation_demo.scenario()
    with storage.transaction() as db:
        if path == "/api/catalog":
            return catalog.index(db)
        segments = path.split("/")
        if len(segments) == 5 and segments[1:3] == ["api", "artifact"]:
            return catalog.detail(db, segments[3], segments[4])
        if len(segments) == 4 and segments[1:3] == ["api", "validation-plans"]:
            return validation.plan_detail(db, segments[3])
    raise Rejected("找不到对应入口", status=404)
