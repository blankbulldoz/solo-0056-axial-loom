"""通过公开 HTTP 入口驱动时点特征回归。

每个测试都用临时数据库起一个真实服务，只经 ``POST /api/*`` 与
``GET /api/artifact/*`` 读写，因此训练冻结与线上评分两条路径拿到的正是使用者会拿到的
响应，而不是内部函数返回值。
"""

import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from examples.connection import endpoint

from . import fixtures, reference


class Harness:
    def __init__(self, call):
        self.call = call
        self.contract = None
        self.dataset = None
        self.model = None
        self.release = None
        self.batch = None

    # --- 录入与契约 -----------------------------------------------------
    def seed(self, *, backfill=(), late_labels=()):
        self.call("/api/signals", {"signals": [*fixtures.SIGNALS, *backfill]})
        self.call("/api/labels", {"labels": [*fixtures.LABELS, *late_labels]})
        self.contract = self.call("/api/contracts", fixtures.CONTRACT)
        return self.contract

    def probe(self, sample):
        return self.call("/api/probe", {"contract": self.contract["id"], "sample": sample})

    def add_backfill(self):
        return self.call("/api/signals", {"signals": fixtures.BACKFILL})

    def add_late_labels(self):
        return self.call("/api/labels", {"labels": fixtures.LABELS_LATE})

    # --- 冻结 -----------------------------------------------------------
    def freeze(self, *, label_cutoff=fixtures.LABEL_CUTOFF, name="fixture", samples=None):
        body = {"name": name, "contract": self.contract["id"], "split": fixtures.SPLIT,
                "label_cutoff": label_cutoff,
                "samples": fixtures.SAMPLES if samples is None else samples}
        return self.call("/api/datasets", body), body

    def freeze_ok(self, **kwargs):
        dataset, _ = self.freeze(**kwargs)
        self.dataset = dataset
        return dataset

    # --- 训练、登记、发布 -------------------------------------------------
    def train(self, *, steps=fixtures.TRAIN_STEPS, rate=fixtures.TRAIN_RATE,
              threshold=fixtures.THRESHOLD):
        run = self.call("/api/train", {"dataset": self.dataset["id"], "steps": steps,
                                       "rate": rate, "threshold": threshold})
        return self.call("/api/advance", {"run": run["id"], "expected_cursor": 0, "count": steps})

    def seal_model(self, run):
        self.model = self.call("/api/models", {"run": run["id"]})
        return self.model

    def publish(self, *, expected=0, lane="line"):
        self.release = self.call("/api/publish", {"lane": lane, "model": self.model["id"],
                                                  "expected": expected})
        return self.release

    def prepare(self):
        """完整走一遍：录入 -> 冻结 -> 训练 -> 登记 -> 发布。"""
        self.seed()
        self.freeze_ok()
        self.seal_model(self.train())
        self.publish()
        return self

    # --- 评分与复核 -----------------------------------------------------
    def infer(self, samples, *, expected=None, lane="line"):
        body = {"lane": lane, "samples": samples}
        if expected is not None:
            body["expected"] = expected
        return self.call("/api/infer", body)

    def infer_ok(self, samples, *, expected=None):
        if expected is None:
            expected = self.release["epoch"]
        self.batch = self.infer(samples, expected=expected)
        return self.batch

    def review(self, cutoff, batch=None):
        return self.call("/api/review", {"batch": (batch or self.batch)["id"],
                                         "label_cutoff": cutoff})

    def artifact(self, kind, document):
        return self.call(f"/api/artifact/{kind}/{document['id']}")

    def batches(self):
        return self.call("/api/catalog")["batch"]


@contextmanager
def live(prefix="axial-temporal-"):
    """开一个临时库与真实服务，返回已绑定 ``call`` 的 Harness。"""
    with TemporaryDirectory(prefix=prefix) as folder:
        with endpoint(Path(folder) / "fixture.sqlite3") as call:
            # 先做一次只读请求，确保 serve_forever 已进入循环；否则在提前出错时
            # 关闭服务会因 accept 循环尚未启动而永久等待。
            call("/api/catalog")
            yield Harness(call)


class LiveCase(unittest.TestCase):
    """类级别共享一个已录入、已建契约的服务；这些测试只读不写。"""

    @classmethod
    def setUpClass(cls):
        cls._stack = live()
        cls.harness = cls._stack.__enter__()
        cls.harness.seed()

    @classmethod
    def tearDownClass(cls):
        cls._stack.__exit__(None, None, None)


def evidence(result):
    """把公开入口返回的证据压成 ``{通道: 编号}``。"""
    return {item["channel"]: item["id"] for item in result["evidence"]}


def describe(result):
    """失败信息里带上实际证据与缺失通道，便于定位。"""
    return f"证据={[(item['channel'], item['id'], item['value']) for item in result['evidence']]} " \
           f"缺失={result['missing']} 向量={result['vector']}"


def oracle(sample, signals=None):
    """按规格独立重算，供断言引用。"""
    return reference.encode(fixtures.SIGNALS if signals is None else signals,
                            fixtures.CONTRACT, sample)


def by_case(responses):
    """``fixtures.PROBES`` 的响应按 ``(case, knowledge)`` 建索引。"""
    return {(probe["case"], probe["sample"].get("knowledge", probe["sample"]["tick"])): response
            for probe, response in zip(fixtures.PROBES, responses)}


def assert_matches(actual, expected, context):
    """逐项比较证据编号、顺序、缺失通道与向量；失败信息附上规格值与类别。"""
    actual_order = [item["channel"] for item in actual["evidence"]]
    expected_order = [item["channel"] for item in expected["evidence"]]
    problems = []
    if actual_order != expected_order:
        problems.append(f"证据顺序 {actual_order} != 规格 {expected_order}")
    if evidence(actual) != reference.evidence_ids(expected):
        problems.append(f"证据编号 {evidence(actual)} != 规格 {reference.evidence_ids(expected)}")
    if actual["missing"] != expected["missing"]:
        problems.append(f"缺失通道 {actual['missing']} != 规格 {expected['missing']}")
    if actual["vector"] != expected["vector"]:
        problems.append(f"向量 {actual['vector']} != 规格 {expected['vector']}")
    if problems:
        raise AssertionError(f"[{context}] {'；'.join(problems)}。实际 {describe(actual)}")


def assert_matches_rows(dataset, samples, signals=None):
    """把冻结行与独立验算逐行对齐；失败信息带输入键与类别。"""
    expected = {(sample["asset"], sample["tick"], sample.get("knowledge", sample["tick"])):
                oracle(sample, signals) for sample in samples}
    cases = {(sample["asset"], sample["tick"], sample.get("knowledge", sample["tick"])):
             fixtures.SAMPLE_CASES.get((sample["asset"], sample["tick"],
                                        sample.get("knowledge", sample["tick"]))) for sample in samples}
    problems = []
    for row in dataset["rows"]:
        key = (row["asset"], row["tick"], row["knowledge"])
        want = expected[key]
        if evidence(row) != reference.evidence_ids(want) or row["missing"] != want["missing"] \
                or row["vector"] != want["vector"]:
            problems.append(f"{key} [{cases[key]}] 实际 {describe(row)}，规格 "
                            f"编号={reference.evidence_ids(want)} 缺失={want['missing']} "
                            f"向量={want['vector']}")
    if problems:
        raise AssertionError("冻结行与规格不符：\n" + "\n".join(problems))
