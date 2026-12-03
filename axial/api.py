from functools import partial

from . import (catalog, contracts, datasets, demo_data, evidence, features, labels, lanes, models, promotion, reconcile,
               serving, signals, training)
from .faults import Rejected


ACTIONS = {
    "/api/signals": (signals.ingest, True),
    "/api/labels": (labels.ingest, True),
    "/api/contracts": (contracts.register, True),
    "/api/probe": (features.inspect, False),
    "/api/datasets": (datasets.freeze, True),
    "/api/train": (training.start, True),
    "/api/advance": (training.advance, True),
    "/api/models": (models.register, True),
    "/api/evidence": (evidence.compare, True),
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
    if path == "/api/demo-paired":
        return demo_data.paired()
    with storage.transaction() as db:
        if path == "/api/catalog":
            return catalog.index(db)
        segments = path.split("/")
        if len(segments) == 5 and segments[1:3] == ["api", "artifact"]:
            return catalog.detail(db, segments[3], segments[4])
        if len(segments) == 5 and segments[1:3] == ["api", "release-audit"]:
            lane = lanes.parse(segments[3])
            if not segments[4].isascii() or not segments[4].isdecimal():
                raise Rejected("epoch 需要是非负整数")
            release = lanes.lookup(db, lane, int(segments[4]))
            if release is None:
                raise Rejected("通道内没有该发布代", status=404)
            return {"release": release, "audit": evidence.release_audit(db, release)}
    raise Rejected("找不到对应入口", status=404)
