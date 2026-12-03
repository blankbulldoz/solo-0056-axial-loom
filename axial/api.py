from functools import partial

from . import (artifacts, catalog, contracts, datasets, demo_data, features, labels, models,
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
}


def act(storage, path, payload):
    if path not in ACTIONS:
        raise Rejected("找不到对应入口", status=404)
    operation, write = ACTIONS[path]
    with storage.transaction(write=write) as db:
        return operation(db, payload)


def score_entry(storage, hub, payload):
    """``POST /api/score``：单样本排队入口。

    受理在短读事务内完成并钉扎发布代；随后在合批队列上等待本票据的结算
    结果。返回 ``(http_status, body)``；缺输入映射 422、超时映射 504，
    与既有 ``Rejected`` 错误体约定一致，成功评分返回 200。
    """
    with storage.transaction() as db:
        lane, sample, budget, release = serving.accept_score(db, payload)
    ticket = hub.accept(lane=lane, sample=sample, budget=budget, release=release)
    # 保护等待：调度器正常会在预算时刻结算；这里仅防止调度线程异常时永久挂起。
    if not ticket.event.wait(timeout=budget + 15.0):
        raise Rejected("排队调度未在保护时间内完成", status=504,
                       details={"outcome": "timeout", "ticket": ticket.id, "lane": lane})
    result = ticket.result
    outcome = result.get("outcome") if result else None
    if outcome == "scored":
        return 200, result
    if outcome == "missing":
        raise Rejected(result.get("error", "存在缺少的可见通道"), status=422, details=result)
    if outcome == "timeout":
        raise Rejected(result.get("error", "排队等待超过预算"), status=504, details=result)
    raise Rejected(result.get("error", "单样本评分处理失败") if result else "单样本评分无结果",
                   status=500, details=result)


def queue_status(storage, hub):
    """``GET /api/queue``：实时合批计数与最近的合批轮次证据。"""
    with storage.transaction() as db:
        dispatches = artifacts.recent(db, "queue_batch",
                                      ("lane", "size", "reason", "counts", "releases"))
    return {"queue": hub.snapshot(), "dispatches": dispatches}


def read(storage, path):
    if path == "/api/demo-inputs":
        return demo_data.inputs()
    with storage.transaction() as db:
        if path == "/api/catalog":
            return catalog.index(db)
        segments = path.split("/")
        if len(segments) == 5 and segments[1:3] == ["api", "artifact"]:
            return catalog.detail(db, segments[3], segments[4])
    raise Rejected("找不到对应入口", status=404)
