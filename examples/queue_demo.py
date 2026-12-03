"""一段到达密集的演示负载：真实 HTTP 服务 + 真实线程并发，展示服务端合批。

运行：``python3 -m examples.queue_demo``

流程：用演示数据搭好第 1 代发布（复用 walkthrough 的生产入口），然后
  第一幕：24 个单样本请求经屏障同时发出、预算相同（1.8s），其中 20 个
          可评分、4 个缺输入（2 个全通道缺失、2 个缺 rpm）；
  第二幕：先放 8 个长预算（5s）请求，0.4s 后再放 4 个短预算（1.2s）请求，
          观察短预算把整组发车提前到约 1.2s，长预算请求无需等满 5s。

脚本打印每幕的到达数、合批轮次、每轮票数/发布代分组和各请求结果，并把
队列实时计数与可查询的 ``queue_batch`` 证据交叉核对；最后用显式
``POST /api/infer`` 的整批结果核对排队评分逐值一致。
"""

import threading
import time
from tempfile import TemporaryDirectory

from .connection import endpoint
from .lifecycle import freeze, infer, model, publish, setup
from .queue_client import outcome_of, post_score, score_concurrent


MISSING_ALL = {"asset": "demo-missing-all", "tick": 160}
MISSING_RPM = {"asset": "gap-demo", "tick": 100}
GAP_SIGNALS = [
    {"id": "demo-gap-vibration", "asset": "gap-demo", "channel": "vibration",
     "observed": 98, "available": 99, "value": 1.25},
    {"id": "demo-gap-temperature", "asset": "gap-demo", "channel": "temperature",
     "observed": 99, "available": 99, "value": 41.0},
]


def classify(outcomes):
    rows = []
    for status, body in outcomes:
        kind = outcome_of(status, body)
        ticket = body if kind == "scored" else body.get("details", {})
        rows.append((status, kind, ticket))
    return rows


def print_round_evidence(call, dispatch_id, *, verbose=True):
    doc = call(f"/api/artifact/queue_batch/{dispatch_id}")
    print(f"  合批轮次 {doc['round']}（制品 {doc['id'][-12:]}）：原因={doc['reason']}，"
          f"票数={doc['size']}，计数={doc['counts']}")
    print(f"  受理发布身份分组：{[(g['epoch'], g['model'][-10:], g['tickets']) for g in doc['groups']]}")
    if verbose:
        for ticket in doc["tickets"]:
            if ticket["outcome"] == "scored":
                print(f"    - {ticket['ticket']} {ticket['asset']}@{ticket['tick']} "
                      f"代{ticket['release']['epoch']} p={ticket['probability']:.5f} "
                      f"决定={ticket['decision']} 等待={ticket['waited_seconds']:.3f}s "
                      f"证据通道={len(ticket['evidence'])}")
            elif ticket["outcome"] == "missing":
                print(f"    - {ticket['ticket']} {ticket['asset']}@{ticket['tick']} 缺输入 "
                      f"missing={ticket['missing']} 已保留证据={[e['channel'] for e in ticket['evidence']]}")
            else:
                print(f"    - {ticket['ticket']} {ticket['asset']}@{ticket['tick']} "
                      f"{ticket['outcome']} 预算={ticket['budget_seconds']}s")
    return doc


def act_one_dense_burst(call, seed):
    print("\n第一幕 · 屏障齐发的密集负载（24 单，统一预算 1.8s）")
    call("/api/signals", {"signals": GAP_SIGNALS})
    samples = seed["evidence_samples"]
    jobs = [{"lane": "line", "sample": samples[i % len(samples)], "budget_ms": 1800}
            for i in range(20)]
    jobs += [{"lane": "line", "sample": MISSING_ALL, "budget_ms": 1800},
             {"lane": "line", "sample": MISSING_ALL, "budget_ms": 1800},
             {"lane": "line", "sample": MISSING_RPM, "budget_ms": 1800},
             {"lane": "line", "sample": MISSING_RPM, "budget_ms": 1800}]
    outcomes = score_concurrent(call.origin, jobs)
    classified = classify(outcomes)
    counts = {"scored": 0, "missing": 0, "timeout": 0, "error": 0}
    for _status, kind, _ticket in classified:
        counts[kind] = counts.get(kind, 0) + 1
    assert all(item is not None for item in outcomes)
    assert counts == {"scored": 20, "missing": 4, "timeout": 0, "error": 0}, counts

    queue_status = call("/api/queue")
    queue = queue_status["queue"]
    assert queue["accepted"] == 24 and queue["rounds"] == 1, queue
    assert queue["outcomes"] == counts
    dispatch_summary = queue_status["dispatches"][0]
    doc = print_round_evidence(call, dispatch_summary["id"])
    assert doc["size"] == 24 and doc["counts"] == counts
    assert len(doc["groups"]) == 1 and doc["groups"][0]["tickets"] == 20

    # 与显式整批接口逐值核对（同一发布代、同一取数链路）。
    explicit = infer(call, seed)
    reference = {(row["asset"], row["tick"]): row for row in explicit["rows"]}
    for _status, kind, ticket in classified:
        if kind == "scored":
            ref = reference[(ticket["asset"], ticket["tick"])]
            assert ticket["probability"] == ref["probability"]
            assert ticket["decision"] == ref["decision"]
            assert ticket["release"]["epoch"] == 1
    print(f"  合并证据：24 个到达 → 1 个发车轮次（{doc['size']} 票）→ 1 个模型评分分组；"
          f"合并倍数 {doc['size'] / queue['rounds']:.1f}×，排队评分与 /api/infer 逐值一致")
    return doc


def act_two_short_budget_pulls_early(call, seed):
    print("\n第二幕 · 长预算先到、短预算晚到（8×5s 先放，0.4s 后 4×1.2s）")
    samples = seed["evidence_samples"]
    long_jobs = [{"lane": "line", "sample": samples[i % len(samples)], "budget_ms": 5000}
                 for i in range(8)]
    short_jobs = [{"lane": "line", "sample": samples[(i + 1) % len(samples)], "budget_ms": 1200}
                  for i in range(4)]

    long_outcomes = [None] * len(long_jobs)

    def run_long(index, job):
        long_outcomes[index] = post_score(call.origin, job)

    threads = [threading.Thread(target=run_long, args=(i, job), daemon=True)
               for i, job in enumerate(long_jobs)]
    for thread in threads:
        thread.start()
    time.sleep(0.4)  # 真实到达间隔：长预算请求先在队列里等待
    short_outcomes = score_concurrent(call.origin, short_jobs)
    for thread in threads:
        thread.join(20)

    all_outcomes = [*long_outcomes, *short_outcomes]
    classified = classify(all_outcomes)
    assert all(item is not None for item in all_outcomes)
    assert all(kind == "scored" for _status, kind, _ticket in classified), classified

    status = call("/api/queue")
    queue = status["queue"]
    assert queue["rounds"] == 2, queue
    dispatch_summary = status["dispatches"][0]  # 最新一轮
    doc = print_round_evidence(call, dispatch_summary["id"])
    assert doc["size"] == 12
    waited_long = [t["waited_seconds"] for t in doc["tickets"] if t["budget_seconds"] == 5.0]
    waited_short = [t["waited_seconds"] for t in doc["tickets"] if t["budget_seconds"] == 1.2]
    assert len(waited_long) == 8 and len(waited_short) == 4
    assert max(waited_long) < 3.0, waited_long      # 被短预算轮次提前带走，远小于 5s
    assert max(waited_short) < 2.0, waited_short
    print(f"  时序证据：长预算票实际等待 {[round(v, 3) for v in waited_long]}s（预算 5s）；"
          f"短预算票等待 {[round(v, 3) for v in waited_short]}s（预算 1.2s）")
    print("  短预算晚到成为最早截止时刻，驱动整组提前发车——先到的长预算请求搭同一轮完成评分")
    return doc


def main():
    with TemporaryDirectory(prefix="axial-queue-demo-") as folder:
        database = f"{folder}/demo.sqlite3"
        with endpoint(database) as call:
            seed, _encoding = setup(call)
            dataset, _request = freeze(call, seed, _encoding)
            artifact = model(call, dataset)
            publish(call, artifact, 0)
            print("演示环境就绪：演示信号/标签已导入，契约已冻结，模型完成训练并发布到 line 第 1 代")
            act_one_dense_burst(call, seed)
            act_two_short_budget_pulls_early(call, seed)
            final = call("/api/queue")["queue"]
            print("\n演示负载总结：")
            print(f"  累计单样本到达 {final['accepted']}，服务端合批发车 {final['rounds']} 轮，"
                  f"模型评分分组 {final['release_groups']} 个，结果计数 {final['outcomes']}")
            print("VERIFY_QUEUE_DEMO_OK：密集重叠负载确实由服务端合并评分，"
                  "每个调用方均取得自己的评分/缺值结果，发布代与特征证据可经 /api/artifact/queue_batch 查询")


if __name__ == "__main__":
    main()
