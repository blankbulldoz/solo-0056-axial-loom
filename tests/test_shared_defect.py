"""敏感性证明：同一个选择错误同时出现在两端时，测试也必须失败。

训练冻结（``datasets.freeze``）与线上评分（``serving.infer``）都经
``features.vector`` -> ``signals.latest``。若只看“两端互相比”，两端一致地多读或
少读时就会误判为通过。这里在同一进程内把 ``signals.latest`` 换成带缺陷的变体，
再经公开入口重放同一小组输入，断言独立验算仍能发现偏差，并指出失败来自哪一类边界。

缺陷变体只改 SQL 的边界或排序，不改仓库文件；每个变体都验证过“两端一致偏离”。
"""

import unittest

from axial import signals

from . import fixtures, reference, support


def _variant(window="inclusive", knowledge="inclusive", order="canonical"):
    """按一处偏差构造 ``latest``；默认参数等价于规格实现。"""
    window_sql = "observed BETWEEN ? AND ?"
    if window == "exclusive":
        window_sql = "observed > ? AND observed <= ?"
    knowledge_sql = "available<=?"
    if knowledge == "strict":
        knowledge_sql = "available<?"
    # 刻意写成显式的错误排序，而不是删掉一列让 SQLite 用索引顺序兜底。
    order_sql = {
        "canonical": "observed DESC, available DESC, id DESC",
        "arrival-first": "available DESC, observed DESC, id DESC",
        "id-wins-ties": "observed DESC, id DESC, available DESC",
        "insertion-first": "rowid DESC",
    }[order]

    def latest(db, asset, channel, lower, tick, value):
        return db.execute(
            "SELECT id, observed, available, value FROM signals "
            f"WHERE asset=? AND channel=? AND {window_sql} AND {knowledge_sql} "
            f"ORDER BY {order_sql} LIMIT 1",
            (asset, channel, lower, tick, value),
        ).fetchone()

    return latest


# 每个缺陷对应的可审查输入：列出“应失败”的 (端, 资产, 刻度)。
CASES = {
    "window-exclusive": {
        "variant": {"window": "exclusive"},
        "boundary": "窗口下界写成开区间",
        "hits": [("freeze", "spindle-2", 24), ("infer", "spindle-2", 24)],
    },
    "knowledge-strict": {
        "variant": {"knowledge": "strict"},
        "boundary": "知识时点写成 <",
        "hits": [("freeze", "spindle-4", 24), ("infer", "spindle-4", 24)],
        # 恰好同点的行在两端都整列缺失，评分会整批拒绝而不是返回行。
        "rejects": True,
    },
    "arrival-first": {
        "variant": {"order": "arrival-first"},
        "boundary": "到达时间排到 observed 之前",
        "hits": [("freeze", "spindle-12", 30), ("infer", "spindle-12", 30)],
    },
    "id-wins-ties": {
        "variant": {"order": "id-wins-ties"},
        "boundary": "同点时 id 排到 available 之前",
        "hits": [("freeze", "spindle-8", 52), ("infer", "spindle-8", 52)],
    },
    "insertion-first": {
        "variant": {"order": "insertion-first"},
        "boundary": "同点时退化为按插入顺序",
        "hits": [("freeze", "spindle-6", 50), ("infer", "spindle-6", 50)],
    },
}


class SharedDefectTest(unittest.TestCase):
    def replay(self, variant):
        """注入缺陷，尽量走完生命周期；冻结或评分被拒绝时记录拒绝本身。"""
        original = signals.latest
        signals.latest = _variant(**variant)
        try:
            with support.live() as harness:
                harness.seed()
                try:
                    dataset = harness.freeze_ok()
                except RuntimeError as rejected:
                    # 缺陷可能让冻结因可用行不足而失败；这本身就是可审查的偏差。
                    return None, None, None, f"冻结被拒：{rejected}"
                harness.seal_model(harness.train())
                harness.publish()
                try:
                    batch = harness.infer_ok(fixtures.INFER_BATCH)
                except RuntimeError as rejected:
                    if "422" not in str(rejected):
                        raise
                    detail_rows = harness.call(
                        "/api/infer", {"lane": "line", "samples": fixtures.INFER_BATCH,
                                       "expected": harness.release["epoch"]},
                        expected=422)["details"]["rows"]
                    return dataset, None, detail_rows, f"评分整批被拒：{rejected}"
                return dataset, batch, batch["rows"], None
        finally:
            signals.latest = original

    def deviations(self, dataset, detail_rows):
        """按独立验算列出冻结端与评分端的行级偏差。"""
        problems = []
        for sample in fixtures.SAMPLES:
            row = next(item for item in dataset["rows"]
                       if (item["asset"], item["tick"], item["knowledge"]) ==
                       (sample["asset"], sample["tick"], sample.get("knowledge", sample["tick"])))
            expected = support.oracle(sample)
            if support.evidence(row) != reference.evidence_ids(expected) \
                    or row["missing"] != expected["missing"]:
                problems.append(("freeze", sample["asset"], sample["tick"]))
        for sample in fixtures.INFER_BATCH:
            matching = [row for row in detail_rows
                        if (row["asset"], row["tick"]) == (sample["asset"], sample["tick"])]
            if not matching:
                continue
            row = matching[0]
            expected = support.oracle(sample)
            if support.evidence(row) != reference.evidence_ids(expected) \
                    or row["missing"] != expected["missing"]:
                problems.append(("infer", sample["asset"], sample["tick"]))
        return problems

    def test_control_canonical_selection_has_no_deviations(self):
        """对照组：规格实现下两端零偏差，避免把噪声误当失败。"""
        dataset, batch, detail_rows, refused = self.replay({})
        self.assertIsNone(refused)
        self.assertIsNotNone(batch)
        self.assertEqual(self.deviations(dataset, detail_rows), [])

    def check(self, name):
        case = CASES[name]
        dataset, batch, detail_rows, refused = self.replay(case["variant"])
        problems = self.deviations(dataset, detail_rows) if dataset is not None else []
        if refused is not None:
            # 冻结或评分被拒同样说明选择偏离规格；记在两端名下。
            problems.extend(case["hits"])
        self.assertTrue(problems, f"{name} 未被任何断言发现")
        for hit in case["hits"]:
            self.assertIn(hit, problems, f"{name} 未在 {hit} 暴露")
        return problems, refused

    def test_window_lower_bound_made_exclusive_is_caught_on_both_ends(self):
        """把 ``observed >= lower`` 写成 ``>``：窗口下界行在冻结与评分都缺值。"""
        problems, _ = self.check("window-exclusive")
        self.assertEqual({item[0] for item in problems}, {"freeze", "infer"})

    def test_knowledge_boundary_made_strict_is_caught(self):
        """把 ``available <= knowledge`` 写成 ``<``：恰好同点的行两端都缺值。"""
        _, refused = self.check("knowledge-strict")
        self.assertIsNotNone(refused, "同点行整列缺失时冻结应因可用行不足被拒")

    def test_arrival_ranked_before_observed_is_caught(self):
        """把 ``available DESC`` 提到 ``observed`` 之前：更近但后到的观测被错选。"""
        problems, _ = self.check("arrival-first")
        self.assertEqual({item[0] for item in problems}, {"freeze", "infer"})

    def test_id_ranked_before_arrival_is_caught(self):
        """同点时把 ``id DESC`` 提到 ``available DESC`` 之前：应选更晚到达的记录。"""
        problems, _ = self.check("id-wins-ties")
        self.assertEqual({item[0] for item in problems}, {"freeze", "infer"})

    def test_id_tie_break_replaced_by_insertion_order_is_caught(self):
        """退化为按插入顺序择一：同点并列选中了另一个编号，两端都错。"""
        problems, _ = self.check("insertion-first")
        self.assertEqual({item[0] for item in problems}, {"freeze", "infer"})

    def test_two_sided_comparison_alone_would_not_catch_the_defect(self):
        """对照说明：同点优先级缺陷下两端读到的编号彼此一致，只有独立验算才区分得出。

        这里选用不造成缺值的缺陷（按插入顺序择一），因此冻结与评分都能正常产出，
        端点互比会认为“两端一致”而放过，但独立验算能指出应选 tie-b 却选了 tie-a。
        """
        dataset, batch, detail_rows, refused = self.replay({"order": "insertion-first"})
        self.assertIsNone(refused)
        frozen = {(row["asset"], row["tick"]): support.evidence(row) for row in dataset["rows"]}
        scored = {(row["asset"], row["tick"]): support.evidence(row) for row in batch["rows"]}
        shared = set(frozen) & set(scored)
        self.assertTrue(shared)
        self.assertEqual({key: frozen[key] for key in shared},
                         {key: scored[key] for key in shared},
                         "缺陷下两端一致，说明只做端点互比不会失败")
        # 两端对 spindle-6@50 都选了 tie-a，独立验算要求 tie-b。
        self.assertEqual(frozen[("spindle-6", 50)]["vibration"], "tie-a")
        self.assertEqual(scored[("spindle-6", 50)]["vibration"], "tie-a")
        self.assertEqual(reference.evidence_ids(support.oracle({"asset": "spindle-6", "tick": 50}))
                         ["vibration"], "tie-b")
        self.assertTrue(self.deviations(dataset, detail_rows), "独立验算才暴露共享的误选")


if __name__ == "__main__":
    unittest.main()
