"""可控时间的单样本排队核验（不依赖真实睡眠或 HTTP 线程时序）。

运行：``python3 -m examples.queue_check``

用真实 SQLite 状态库和生产取数/评分/发布代码搭出演示环境，再把
:class:`axial.queueing.ManualClock` 注入 :class:`QueueHub`，手动推进时间并
调用 ``pump()`` 驱动发车，确定性地覆盖：

1. 短预算晚到：先到的长预算请求本应等到 t=10，后到的短预算请求在 t=2
   受理、预算 2 秒（截止 t=4），轮次在 t=4 即发车并把长预算请求同批带走；
2. 等待中发布换代（含回退）：三张票据分别钉扎受理时的第 1、2、3 代，
   同一轮按各自发布代使用不同模型/阈值评分，当前代是第 3 代也不影响旧票据；
3. 同批缺值与超时隔离：部分缺通道、整通道缺失、已超时的票据与可评分票据
   同轮结算，缺值/超时都不使可评分请求失效，且评分与证据可经制品入口查询。

最后用真实的 ``api.score_entry`` 入口（HTTP 处理函数调用的同一函数）配合
手动时钟验证超时到 504 错误体的映射。
"""

import threading
import time
from tempfile import TemporaryDirectory

from axial import (api, artifacts, catalog, contracts, datasets, demo_data, features, lanes,
                   labels, models, prediction, promotion, serving, signals, storage as storage_module,
                   training)
from axial.faults import Rejected
from axial.queueing import ManualClock, QueueHub
from axial.samples import parse as parse_sample


GAP_SIGNALS = [
    {"id": "check-gap-vibration", "asset": "gap-check", "channel": "vibration",
     "observed": 98, "available": 99, "value": 1.25},
    {"id": "check-gap-temperature", "asset": "gap-check", "channel": "temperature",
     "observed": 99, "available": 99, "value": 41.0},
]


def build_fixture(folder):
    """复用演示数据与生产工作流，建好第 1 代（模型 A，阈值 0.5）和候选模型 B。"""
    database = storage_module.Storage(f"{folder}/queue-check.sqlite3")
    seed = demo_data.inputs()
    with database.transaction(write=True) as db:
        signals.ingest(db, {"signals": seed["signals"]})
        labels.ingest(db, {"labels": seed["labels"]})
        contract = contracts.register(db, seed["contract"])
        dataset = datasets.freeze(db, {"name": "queue-check-fold", "contract": contract["id"],
                                       **{key: seed[key] for key in ("samples", "split", "label_cutoff")}})
        run_a = training.start(db, {"dataset": dataset["id"], "steps": 120, "rate": 0.15, "threshold": 0.5})
        run_a = training.advance(db, {"run": run_a["id"], "expected_cursor": 0, "count": 120})
        model_a = models.register(db, {"run": run_a["id"]})
        release_one = promotion.publish(db, {"lane": "line", "model": model_a["id"], "expected": 0})

        run_b = training.start(db, {"dataset": dataset["id"], "steps": 120, "rate": 0.15, "threshold": 0.65})
        run_b = training.advance(db, {"run": run_b["id"], "expected_cursor": 0, "count": 120})
        model_b = models.register(db, {"run": run_b["id"]})
        signals.ingest(db, {"signals": GAP_SIGNALS})
    return database, seed, model_a, model_b, release_one


def current_release(database, lane="line"):
    with database.transaction() as db:
        return lanes.lookup(db, lane)


def submit(hub, raw_sample, budget, release):
    return hub.accept(lane="line", sample=parse_sample(raw_sample), budget=budget, release=release)


def recompute(database, release, raw_sample):
    """独立用生产取数+评分路径复算某发布代下的结果，用于交叉核对。"""
    sample = parse_sample(raw_sample)
    with database.transaction() as db:
        model = artifacts.find(db, "model", release["model"])
        contract = artifacts.find(db, "contract", model["contract"])
        row = features.vector(db, contract, sample)
        assert not row["missing"], row["missing"]
        return prediction.compute(model, row["vector"]), row, model


def scenario_short_budget_early_flush(database, seed, release_one):
    clock = ManualClock(0.0)
    hub = QueueHub(database, clock=clock, clock_name="manual")
    s0, s1 = seed["evidence_samples"][0], seed["evidence_samples"][1]

    long_ticket = submit(hub, s0, 10.0, release_one)          # t=0 受理，截止 t=10
    clock.advance(2.0)
    short_ticket = submit(hub, s1, 2.0, release_one)           # t=2 晚到，截止 t=4
    assert hub.next_deadline() == 4.0

    assert hub.pump() == []          # t=2 时尚未到期
    clock.advance(1.0)
    assert hub.pump() == []          # t=3 仍未到期
    clock.advance(1.0)
    rounds = hub.pump()              # t=4 恰为短预算截止时刻
    assert len(rounds) == 1, rounds
    dispatch = rounds[0]
    assert dispatch["flushed_at"] == 4.0 and dispatch["reason"] == "deadline"
    assert dispatch["size"] == 2 and dispatch["counts"] == {"scored": 2, "missing": 0,
                                                             "timeout": 0, "error": 0}
    assert long_ticket.result["outcome"] == "scored"
    assert short_ticket.result["outcome"] == "scored"
    assert long_ticket.result["waited_seconds"] == 4.0
    assert short_ticket.result["waited_seconds"] == 2.0
    assert dispatch["flushed_at"] < long_ticket.deadline       # 长预算原本要等到 t=10

    # 与现有显式批量接口在同一发布代下逐值一致。
    with database.transaction(write=True) as db:
        explicit = serving.infer(db, {"lane": "line", "samples": [s0, s1]})
    reference = {(row["asset"], row["tick"]): row for row in explicit["rows"]}
    for ticket in (long_ticket, short_ticket):
        result = ticket.result
        ref = reference[(result["asset"], result["tick"])]
        assert result["probability"] == ref["probability"]
        assert result["margin"] == ref["margin"] and result["decision"] == ref["decision"]
        assert result["release"]["epoch"] == 1 and result["dispatch_id"] == dispatch["id"]
        assert result["batch_id"].startswith("batch-")
    stats = hub.snapshot()
    assert stats["accepted"] == 2 and stats["rounds"] == 1 and stats["release_groups"] == 1
    print("  [1/4] 短预算晚到：t=2 到达、预算 2s 的请求把发车从 t=10 提前到 t=4，"
          "先到的 10s 长预算请求同轮取得评分（1 轮合并 2 单）")
    return dispatch["id"]


def scenario_generation_change(database, seed, model_a, model_b, release_one):
    clock = ManualClock(0.0)
    hub = QueueHub(database, clock=clock, clock_name="manual")
    s0, s1, s2 = seed["evidence_samples"][0], seed["evidence_samples"][1], seed["evidence_samples"][2]

    old_ticket = submit(hub, s0, 10.0, release_one)           # 钉扎第 1 代（模型 A / 阈值 0.5）
    clock.advance(1.0)
    with database.transaction(write=True) as db:
        epoch_two = promotion.publish(db, {"lane": "line", "model": model_b["id"], "expected": 1})
    assert epoch_two["epoch"] == 2 and epoch_two["model"] == model_b["id"]

    clock.advance(1.0)                                        # t=2
    release_two = current_release(database)
    new_ticket = submit(hub, s1, 5.0, release_two)            # 受理时第 2 代（模型 B / 阈值 0.65）

    clock.advance(1.0)                                        # t=3：回退到第 1 代，创建第 3 代
    with database.transaction(write=True) as db:
        epoch_three = promotion.publish(db, {"lane": "line", "expected": 2, "epoch": 1}, restore=True)
    assert epoch_three["epoch"] == 3 and epoch_three["model"] == model_a["id"]
    assert epoch_three["restored_from"] == 1

    clock.advance(1.0)                                        # t=4
    release_three = current_release(database)
    rollback_ticket = submit(hub, s2, 10.0, release_three)     # 受理时第 3 代（重新引用模型 A）

    clock.advance(3.0)                                        # t=7：第 2 代票据预算截止
    rounds = hub.pump()
    assert len(rounds) == 1
    dispatch = rounds[0]
    assert dispatch["flushed_at"] == 7.0 and dispatch["size"] == 3
    assert [item["outcome"] for item in dispatch["tickets"]] == ["scored"] * 3
    assert dispatch["releases"] == [
        {"lane": "line", "epoch": 1, "model": model_a["id"], "restored_from": None},
        {"lane": "line", "epoch": 2, "model": model_b["id"], "restored_from": None},
        {"lane": "line", "epoch": 3, "model": model_a["id"], "restored_from": 1},
    ]
    assert dispatch["groups"] == [
        {"lane": "line", "epoch": 1, "model": model_a["id"], "tickets": 1},
        {"lane": "line", "epoch": 2, "model": model_b["id"], "tickets": 1},
        {"lane": "line", "epoch": 3, "model": model_a["id"], "tickets": 1},
    ]

    assert old_ticket.result["release"]["epoch"] == 1
    assert new_ticket.result["release"]["epoch"] == 2
    assert rollback_ticket.result["release"]["epoch"] == 3
    assert current_release(database)["epoch"] == 3           # 当前代已是第 3 代
    # 每张票的决定使用其钉扎模型自带阈值。
    assert old_ticket.result["decision"] == int(old_ticket.result["probability"] >= model_a["threshold"])
    assert new_ticket.result["decision"] == int(new_ticket.result["probability"] >= model_b["threshold"])
    assert rollback_ticket.result["decision"] == int(
        rollback_ticket.result["probability"] >= model_a["threshold"])

    # 用各自钉扎的发布代独立复算，概率与证据必须一致。
    for ticket, release, raw in ((old_ticket, release_one, s0),
                                 (new_ticket, release_two, s1),
                                 (rollback_ticket, release_three, s2)):
        recomputed, row, model = recompute(database, release, raw)
        assert ticket.result["probability"] == recomputed["probability"]
        assert ticket.result["evidence"] == row["evidence"]
        assert ticket.result["contract"] == model["contract"]

    # 轮次与单样本批次都可经既有制品查询入口取回。
    with database.transaction() as db:
        fetched_round = catalog.detail(db, "queue_batch", dispatch["id"])
        fetched_batch = artifacts.find(db, "batch", new_ticket.result["batch_id"])
    assert fetched_round["id"] == dispatch["id"] and len(fetched_round["tickets"]) == 3
    assert fetched_batch["release"]["epoch"] == 2
    assert fetched_batch["rows"][0]["probability"] == new_ticket.result["probability"]
    print("  [2/4] 等待中换代：同一轮 3 张票分别钉扎第 1/2/3 代，按受理身份用不同"
          "模型与阈值评分；回退产生的第 3 代不改变第 1 代旧票")
    return dispatch["id"]


def scenario_missing_and_timeout(database, seed, release_three):
    evidence_sample = seed["evidence_samples"][0]

    # 3a：短预算的部分缺值票与长预算好票同轮，恰在截止时刻发车，缺值票保留证据。
    clock_a = ManualClock(0.0)
    hub_a = QueueHub(database, clock=clock_a, clock_name="manual")
    good_a = submit(hub_a, evidence_sample, 10.0, release_three)
    gap_a = submit(hub_a, {"asset": "gap-check", "tick": 100}, 2.0, release_three)
    clock_a.advance(2.0)
    rounds_a = hub_a.pump()
    assert len(rounds_a) == 1 and rounds_a[0]["size"] == 2
    doc_a = rounds_a[0]
    assert doc_a["counts"] == {"scored": 1, "missing": 1, "timeout": 0, "error": 0}
    assert gap_a.result["outcome"] == "missing"
    assert gap_a.result["missing"] == ["rpm"]
    assert [row["channel"] for row in gap_a.result["evidence"]] == ["vibration", "temperature"]
    assert gap_a.result["evidence"][0]["id"] == "check-gap-vibration"
    assert good_a.result["outcome"] == "scored"
    assert good_a.result["probability"] is not None
    with database.transaction() as db:
        saved_good = artifacts.find(db, "batch", good_a.result["batch_id"])
    assert saved_good["rows"][0]["probability"] == good_a.result["probability"]
    print("  [3a] 同批缺值：gap-check 缺 rpm 通道（保留振动/温度证据）判为缺输入，"
          "同轮好票照常评分并封存")

    # 3b：同一轮里同时有已超时票、缺值票和好票，后两者不受到期票影响。
    clock_b = ManualClock(0.0)
    hub_b = QueueHub(database, clock=clock_b, clock_name="manual")
    expired = submit(hub_b, seed["evidence_samples"][1], 1.0, release_three)
    gap_b = submit(hub_b, {"asset": "gap-check", "tick": 100}, 10.0, release_three)
    good_b = submit(hub_b, seed["evidence_samples"][2], 10.0, release_three)
    clock_b.advance(2.5)                       # 已越过第一张票 t=1 的截止时刻
    rounds_b = hub_b.pump()
    assert len(rounds_b) == 1
    doc_b = rounds_b[0]
    assert doc_b["counts"] == {"scored": 1, "missing": 1, "timeout": 1, "error": 0}
    assert expired.result["outcome"] == "timeout" and expired.event.is_set()
    assert gap_b.result["outcome"] == "missing" and gap_b.result["missing"] == ["rpm"]
    assert good_b.result["outcome"] == "scored"
    assert good_b.event.is_set()
    with database.transaction() as db:
        saved = artifacts.find(db, "batch", good_b.result["batch_id"])
        round_doc = catalog.detail(db, "queue_batch", doc_b["id"])
    assert saved["rows"][0]["decision"] == good_b.result["decision"]
    assert {ticket["outcome"] for ticket in round_doc["tickets"]} == {"scored", "missing", "timeout"}
    print("  [3b] 到期隔离：超时票与缺值票同轮共存时，可评分请求仍取得评分，"
          "轮次证据完整记录三种结果")
    return doc_a["id"], doc_b["id"]


def scenario_http_entry_timeout_mapping(database, release_three):
    """走真实 api.score_entry（HTTP 路由调用的同一函数）验证超时→504 映射。"""
    clock = ManualClock(0.0)
    hub = QueueHub(database, clock=clock, clock_name="manual")
    payload = {"lane": "line", "sample": {"asset": "spindle-3", "tick": 160}, "budget": 0.01}
    captured = {}

    def call_entry():
        try:
            status, body = api.score_entry(database, hub, payload)
            captured["ok"] = (status, body)
        except Rejected as exc:
            captured["rejected"] = exc

    thread = threading.Thread(target=call_entry, daemon=True)
    thread.start()
    deadline = time.monotonic() + 2.0
    while hub.snapshot()["pending_total"] == 0 and time.monotonic() < deadline:
        time.sleep(0.005)
    assert hub.snapshot()["pending_total"] == 1
    clock.advance(1.0)                        # 预算 0.01s 早已耗尽
    hub.pump()                                # 手动驱动结算，票据事件放行 API 线程
    thread.join(2.0)
    assert not thread.is_alive()
    assert "rejected" in captured, captured
    exc = captured["rejected"]
    assert exc.status == 504, exc.status
    assert exc.details["outcome"] == "timeout"
    assert exc.details["ticket"].startswith("q-")
    print("  [4/4] HTTP 入口映射：api.score_entry 对超时票据抛出 504 且 details 含"
          "票据号与超时证据（缺输入对应 422、成功对应 200）")


def main():
    with TemporaryDirectory(prefix="axial-queue-check-") as folder:
        database, seed, model_a, model_b, release_one = build_fixture(folder)
        release_three = current_release(database)  # 此时仍是第 1 代；场景 2 会推进到第 3 代
        print("可控时间核验 · 手动时钟 + 真实 SQLite/生产评分链路")
        scenario_short_budget_early_flush(database, seed, release_one)
        scenario_generation_change(database, seed, model_a, model_b, release_one)
        release_after_generation = current_release(database)
        assert release_after_generation["epoch"] == 3
        scenario_missing_and_timeout(database, seed, release_after_generation)
        scenario_http_entry_timeout_mapping(database, release_after_generation)
    print("VERIFY_QUEUE_OK：短预算晚到早发车、等待中发布/回退钉扎、同批缺值与超时隔离"
          "全部按可控时间断言通过")


if __name__ == "__main__":
    main()
