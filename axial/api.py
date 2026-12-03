from functools import partial

from . import (catalog, contracts, datasets, demo_data, features, handoff, labels, models,
               promotion, reconcile, serving, signals, training)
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
    "/api/publish": (promotion.publish, True),
    "/api/restore": (partial(promotion.publish, restore=True), True),
    "/api/infer": (serving.infer, True),
    "/api/review": (reconcile.evaluate, True),
    "/api/handoff/export": (handoff.export_package, True),
    "/api/handoff/trust": (handoff.trust_register, True),
    "/api/handoff/import": (handoff.import_package, True),
}


def act(storage, path, payload):
    if path not in ACTIONS:
        raise Rejected("找不到对应入口", status=404)
    operation, write = ACTIONS[path]
    try:
        with storage.transaction(write=write) as db:
            return operation(db, payload)
    except Rejected as exc:
        # 交接导入的结构性失败也要留下可复查的导入记录；日志在回滚后的独立事务中补记。
        if path == "/api/handoff/import":
            handoff.log_rejected(storage, payload, exc)
        raise


def read(storage, path):
    if path == "/api/demo-inputs":
        return demo_data.inputs()
    with storage.transaction() as db:
        if path == "/api/catalog":
            return catalog.index(db)
        if path == "/api/handoff/candidates":
            return handoff.list_candidates(db)
        if path == "/api/handoff/imports":
            return handoff.list_imports(db)
        if path == "/api/handoff/trust":
            return handoff.list_trust(db)
        if path == "/api/handoff/exports":
            return handoff.list_exports(db)
        segments = path.split("/")
        if len(segments) == 5 and segments[1:3] == ["api", "artifact"]:
            return catalog.detail(db, segments[3], segments[4])
        if len(segments) == 5 and segments[1:3] == ["api", "handoff"]:
            kind, key = segments[3], segments[4]
            if kind == "candidate":
                return handoff.candidate_detail(db, key)
            if kind == "lineage":
                return handoff.lineage(db, key)
            if kind == "import":
                return handoff.get_import(db, key)
    raise Rejected("找不到对应入口", status=404)
