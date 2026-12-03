"""服务端单样本合批排队。

``POST /api/score`` 的每个调用对应一张 :class:`Ticket`：受理时解析样本、钉扎
当时的通道发布代，并以注入时钟记录预算截止时刻。多个重叠到达的票据在
:class:`QueueHub` 中按通道合并为一个发车轮次；轮次由最早到期的预算或满批
触发。轮次内每张票据按自己受理时钉扎的发布代取模型评分，因此等待期间发生
发布或回退时，同一轮里的相邻请求可以使用不同的发布代。

到期、缺输入或单条处理失败都只影响该票据自己的结果，不会连坐同轮可评分的
票据。每个轮次封存一条 ``queue_batch`` 证据，每条成功评分另外封存一条与
``/api/infer`` 同形的单样本 ``batch`` 记录，发布代与特征证据均可经制品入口
查询。

时钟可注入：生产 HTTP 入口使用 :func:`time.monotonic` 并由
:class:`QueueWorker` 后台驱动；可控时间核验使用 :class:`ManualClock` 手动
推进并直接调用 :meth:`QueueHub.pump`，不需要真实睡眠或线程。
"""

import logging
import threading
import time
from collections import Counter

from . import artifacts, features, prediction
from .faults import Rejected

logger = logging.getLogger("axial.queue")

#: 单轮最多合并的票据数；超过后按此大小切块，避免一轮持有过多取数事务。
DEFAULT_MAX_BATCH = 64

#: 后台调度相对最早截止时刻的提前量，覆盖线程唤醒延迟；确定性核验传 0。
DEFAULT_DISPATCH_LEAD = 0.05


class ManualClock:
    """可手动推进的秒级时钟，供确定性核验使用。"""

    def __init__(self, now=0.0):
        self.now = float(now)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += float(seconds)
        return self.now


class Ticket:
    """一张单样本排队票据及其结算结果。"""

    __slots__ = ("id", "lane", "sample", "budget", "accepted_at", "deadline",
                 "release", "event", "result")

    def __init__(self, ticket_id, lane, sample, budget, accepted_at, deadline, release):
        self.id = ticket_id
        self.lane = lane
        self.sample = sample
        self.budget = budget
        self.accepted_at = accepted_at
        self.deadline = deadline
        self.release = release
        self.event = threading.Event()
        self.result = None


class QueueHub:
    """按通道保存待发车票据并执行合批结算。

    所有公共方法都是线程安全的：受理与认领在条件锁内完成，耗时的取数与评分
    在锁外、独立的 SQLite 写事务中执行，避免阻塞新请求受理。
    """

    def __init__(self, storage, clock=time.monotonic, *, max_batch=DEFAULT_MAX_BATCH,
                 dispatch_lead=DEFAULT_DISPATCH_LEAD, clock_name="monotonic"):
        self.storage = storage
        self.clock = clock
        self.max_batch = max_batch
        self.dispatch_lead = dispatch_lead
        self.clock_name = clock_name
        self._cond = threading.Condition()
        self._queues = {}
        self._ticket_seq = 0
        self._round_seq = 0
        self.stats = {"accepted": 0, "rounds": 0, "settled": 0, "release_groups": 0,
                      "outcomes": Counter({"scored": 0, "missing": 0, "timeout": 0, "error": 0})}

    # -- 受理 -----------------------------------------------------------------

    def accept(self, *, lane, sample, budget, release):
        """受理一张票据：预算自此刻起算，发布身份钉扎为 ``release``。"""
        with self._cond:
            self._ticket_seq += 1
            ticket_id = f"q-{self._ticket_seq:05d}"
            accepted_at = self.clock()
            ticket = Ticket(ticket_id, lane, sample, budget, accepted_at,
                            accepted_at + budget, release)
            self._queues.setdefault(lane, []).append(ticket)
            self.stats["accepted"] += 1
            self._cond.notify_all()
            return ticket

    def wake(self):
        with self._cond:
            self._cond.notify_all()

    def next_deadline(self):
        """所有通道待处理票据中最早的预算截止时刻；无票据时为 ``None``。"""
        with self._cond:
            deadlines = [ticket.deadline for queue in self._queues.values() for ticket in queue]
            return min(deadlines) if deadlines else None

    def snapshot(self):
        with self._cond:
            pending = {lane: len(queue) for lane, queue in self._queues.items() if queue}
            deadlines = [ticket.deadline for queue in self._queues.values() for ticket in queue]
        return {
            "clock": self.clock_name,
            "max_batch": self.max_batch,
            "dispatch_lead_seconds": self.dispatch_lead,
            "earliest_deadline": min(deadlines) if deadlines else None,
            "accepted": self.stats["accepted"],
            "rounds": self.stats["rounds"],
            "settled": self.stats["settled"],
            "release_groups": self.stats["release_groups"],
            "outcomes": dict(self.stats["outcomes"]),
            "pending_total": sum(pending.values()),
            "pending": pending,
        }

    def wait_next(self, stop_event, poll=0.5):
        """后台调度循环使用：睡到下一个截止时刻（或被受理/停止唤醒）。"""
        with self._cond:
            deadlines = [ticket.deadline for queue in self._queues.values() for ticket in queue]
            if not deadlines:
                self._cond.wait(timeout=poll)
                return
            delay = min(deadlines) - self.clock() - self.dispatch_lead
            if delay > 0:
                self._cond.wait(timeout=min(delay, poll))

    # -- 发车认领 --------------------------------------------------------------

    def pump(self, now=None):
        """推进一次调度：认领所有已到发车条件的通道队列并结算。

        可注入 ``now`` 做确定性驱动；默认读取注入时钟。返回本轮封存的
        ``queue_batch`` 制品项列表。
        """
        current = self.clock() if now is None else float(now)
        claimed = []
        with self._cond:
            for lane, queue in list(self._queues.items()):
                if not queue:
                    continue
                earliest = min(ticket.deadline for ticket in queue)
                deadline_due = current >= earliest - self.dispatch_lead
                size_due = len(queue) >= self.max_batch
                if not (deadline_due or size_due):
                    continue
                while queue:
                    chunk = [queue.pop(0) for _ in range(min(self.max_batch, len(queue)))]
                    chunk_earliest = min(ticket.deadline for ticket in chunk)
                    reason = "deadline" if current >= chunk_earliest - self.dispatch_lead else "size"
                    claimed.append((lane, chunk, reason, current))
        return [self._settle_round(lane, tickets, reason, current)
                for lane, tickets, reason, current in claimed]

    # -- 结算 ------------------------------------------------------------------

    def _settle_round(self, lane, tickets, reason, now):
        self._round_seq += 1
        round_id = f"qb-{self._round_seq:05d}"
        group_counts = Counter()
        with self.storage.transaction(write=True) as db:
            results = [self._settle_ticket(db, ticket, now, round_id, group_counts)
                       for ticket in tickets]
            counts = Counter(result["outcome"] for result in results)
            releases = []
            for ticket in tickets:
                release = ticket.release
                identity = (release["lane"], release["epoch"])
                if identity not in {(item["lane"], item["epoch"]) for item in releases}:
                    releases.append({"lane": release["lane"], "epoch": release["epoch"],
                                     "model": release["model"],
                                     "restored_from": release.get("restored_from")})
            document = {
                "round": round_id,
                "lane": lane,
                "reason": reason,
                "clock": self.clock_name,
                "dispatch_lead_seconds": self.dispatch_lead,
                "flushed_at": now,
                "size": len(tickets),
                "counts": {key: counts.get(key, 0)
                           for key in ("scored", "missing", "timeout", "error")},
                "releases": releases,
                "groups": [{"lane": lane_name, "epoch": epoch, "model": model, "tickets": count}
                           for (lane_name, epoch, model), count in sorted(group_counts.items())],
                "tickets": results,
            }
            dispatch_item = artifacts.seal(db, "queue_batch", document)

        # 事务提交后再放行调用方，保证其立刻查询制品时记录已经可读。
        for ticket, result in zip(tickets, results):
            result["dispatch_id"] = dispatch_item["id"]
            ticket.result = result
            ticket.event.set()

        self.stats["rounds"] += 1
        self.stats["settled"] += len(tickets)
        self.stats["release_groups"] += len(group_counts)
        for outcome, count in counts.items():
            self.stats["outcomes"][outcome] += count
        logger.info("合批轮次 %s（%s，%s）：%s", round_id, lane, reason, document["counts"])
        return dispatch_item

    def _settle_ticket(self, db, ticket, now, round_id, group_counts):
        sample = ticket.sample
        base = {
            "outcome": "error",
            "ticket": ticket.id,
            "dispatch": round_id,
            "lane": ticket.lane,
            "asset": sample["asset"],
            "tick": sample["tick"],
            "knowledge": sample["knowledge"],
            "budget_seconds": ticket.budget,
            "accepted_at": ticket.accepted_at,
            "deadline": ticket.deadline,
            "flushed_at": now,
            "waited_seconds": max(0.0, now - ticket.accepted_at),
            "release": ticket.release,
        }
        # 严格超过截止时刻才算超时；恰在截止时刻发车视为预算内完成。
        if now > ticket.deadline:
            return {**base, "outcome": "timeout",
                    "error": "排队等待超过该请求受理时确定的预算，未进入评分",
                    "timeout": {"budget_seconds": ticket.budget,
                                "accepted_at": ticket.accepted_at,
                                "deadline": ticket.deadline,
                                "flushed_at": now}}
        release = ticket.release
        try:
            model = artifacts.find(db, "model", release["model"])
            contract = artifacts.find(db, "contract", model["contract"])
            encoded_row = features.vector(db, contract, sample)
            if encoded_row["missing"]:
                return {**base, "outcome": "missing", "contract": contract["id"],
                        "missing": encoded_row["missing"], "evidence": encoded_row["evidence"],
                        "error": f"缺少可见通道（{'、'.join(encoded_row['missing'])}），该单样本未评分；"
                                 f"已保留其余通道证据"}
            scored = prediction.compute(model, encoded_row["vector"])
            # 分组只统计真正调用钉扎模型完成发分的票据，即实际评分工作的合并分组。
            group_counts[(release["lane"], release["epoch"], release["model"])] += 1
            row = {**encoded_row, **scored}
            batch_document = {
                "release": release,
                "contract": contract["id"],
                "rows": [row],
                "size": 1,
                "queue": {"dispatch": round_id, "ticket": ticket.id,
                          "budget_seconds": ticket.budget},
            }
            batch_item = artifacts.seal(db, "batch", batch_document)
            return {**base, "outcome": "scored", "contract": contract["id"],
                    "batch_id": batch_item["id"],
                    "evidence": encoded_row["evidence"],
                    "vector": encoded_row["vector"],
                    "encoded": scored["encoded"],
                    "margin": scored["margin"],
                    "probability": scored["probability"],
                    "decision": scored["decision"]}
        except Rejected as exc:
            logger.warning("票据 %s 结算被领域条件拒绝：%s", ticket.id, exc)
            return {**base, "outcome": "error", "error": str(exc),
                    "error_status": exc.status, "details": exc.details}
        except Exception as exc:  # 单票意外不能拖垮同轮其他票据
            logger.exception("票据 %s 评分处理失败", ticket.id)
            return {**base, "outcome": "error", "error": f"单样本评分处理失败：{exc}"}


class QueueWorker:
    """后台调度线程：用真实时钟周期性驱动 :class:`QueueHub`。"""

    def __init__(self, hub, *, poll=0.5):
        self.hub = hub
        self.poll = poll
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="axial-queue-coalescer",
                                            daemon=True)
            self._thread.start()
        return self

    def stop(self, timeout=5.0):
        self._stop.set()
        self.hub.wake()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def _run(self):
        while not self._stop.is_set():
            self.hub.wait_next(self._stop, self.poll)
            if self._stop.is_set():
                break
            try:
                self.hub.pump()
            except Exception:
                logger.exception("合批调度轮次执行失败")
