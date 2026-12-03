"""冻结入口的时点选择回归：``POST /api/datasets``。

冻结与评分共用 ``features.vector``。这里检查冻结行实际引用了哪些观测、缺了哪些通道、
落在哪个分区、是否可用，以及期望如何从输入推出。
"""

from . import fixtures, reference, support


class FreezeSelectionTest(support.LiveCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dataset = cls.harness.freeze_ok()

    def rows(self):
        return {(row["asset"], row["tick"], row["knowledge"]): row for row in self.dataset["rows"]}

    def test_every_frozen_row_matches_independent_recompute(self):
        """逐行比对证据编号、缺失通道、向量与分区。"""
        support.assert_matches_rows(self.dataset, fixtures.SAMPLES)

    def test_partition_and_usability_follow_split_and_missing(self):
        """``tick < split`` 为训练区；缺通道或缺标签的行不可用但仍保留证据。"""
        rows = self.rows()
        self.assertEqual(rows[("spindle-2", 24, 24)]["partition"], "train")
        self.assertTrue(rows[("spindle-2", 24, 24)]["usable"])
        self.assertEqual(rows[("holdout-pos", 62, 62)]["partition"], "holdout")
        # 单通道缺失：不可用，但已有证据保留。
        missing = rows[("spindle-9", 70, 70)]
        self.assertFalse(missing["usable"])
        self.assertEqual(support.evidence(missing), {"vibration": "gap-v", "rpm": "gap-r"})
        self.assertEqual(missing["missing"], ["temperature"])
        # 标签尚未到达：不可用，但向量完整。
        late_label = rows[("spindle-11", 64, 64)]
        self.assertFalse(late_label["usable"])
        self.assertIsNone(late_label["label"])
        self.assertEqual(support.evidence(late_label)["vibration"], "wm-v")

    def test_counts_are_derived_from_the_same_inputs(self):
        """计数由独立验算推出：训练、留出可用行与排除行各自由输入决定。"""
        rows = self.rows()
        expected = {"train": 0, "holdout": 0, "excluded": 0}
        for sample in fixtures.SAMPLES:
            row = rows[(sample["asset"], sample["tick"], sample.get("knowledge", sample["tick"]))]
            label = reference.label_revision(fixtures.LABELS, sample["asset"], sample["tick"],
                                             fixtures.LABEL_CUTOFF)
            usable = support.oracle(sample)["vector"] is not None and label is not None
            expected[row["partition"] if usable else "excluded"] += 1
        self.assertEqual(self.dataset["counts"], expected)
        self.assertEqual(expected, {"train": 7, "holdout": 3, "excluded": 4})

    def test_boundary_and_priority_rows_are_materialised(self):
        """冻结行把选择结果写进来源：同点 id、窗口下界、知识时点、到达顺序都可回查。"""
        rows = self.rows()
        self.assertEqual(support.evidence(rows[("spindle-6", 50, 50)])["vibration"], "tie-b")
        self.assertEqual(support.evidence(rows[("spindle-7", 50, 50)])["vibration"], "copy-b")
        self.assertEqual(support.evidence(rows[("spindle-2", 24, 24)])["vibration"], "win-v-lower")
        self.assertEqual(rows[("spindle-5", 24, 24)]["missing"], ["vibration"])
        self.assertEqual(support.evidence(rows[("spindle-8", 52, 52)])["vibration"], "alpha-late")
        self.assertEqual(support.evidence(rows[("spindle-12", 30, 30)])["vibration"], "rank-near")
