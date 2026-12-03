"""评分入口的时点选择回归：``POST /api/infer``。

评分同样经 ``features.vector``。这里检查已发出批次实际引用哪些观测、缺一列时整批如何
被拒绝、以及后来补录观测后回查早先批次是否仍指向原证据。
"""

from . import fixtures, reference, support


class ServingSelectionTest(support.LiveCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dataset = cls.harness.freeze_ok()
        cls.harness.seal_model(cls.harness.train())
        cls.harness.publish()

    def row_map(self, batch):
        return {(row["asset"], row["tick"]): row for row in batch["rows"]}

    def test_both_ends_agree_on_shared_rows(self):
        """同一 (asset, tick) 在冻结集与评分批次里必须引用同一观测、同一缺失通道。"""
        batch = self.harness.infer_ok(fixtures.INFER_BATCH)
        frozen = {(row["asset"], row["tick"]): row for row in self.dataset["rows"]}
        scored = self.row_map(batch)
        shared = sorted(set(frozen) & set(scored))
        self.assertGreaterEqual(len(shared), 5)
        for key in shared:
            self.assertEqual(support.evidence(frozen[key]), support.evidence(scored[key]),
                             f"{key} 的两端证据不一致")
            self.assertEqual(frozen[key]["missing"], scored[key]["missing"],
                             f"{key} 的两端缺失通道不一致")
            self.assertEqual(frozen[key]["vector"], scored[key]["vector"],
                             f"{key} 的两端向量不一致")

    def test_scored_rows_reference_the_same_evidence_as_freeze(self):
        """评分行与独立验算逐行一致；训练冻结和线上评分必须读到同一批观测。"""
        batch = self.harness.infer_ok(fixtures.INFER_BATCH)
        rows = self.row_map(batch)
        for sample in fixtures.INFER_BATCH:
            expected = support.oracle(sample)
            row = rows[(sample["asset"], sample["tick"])]
            support.assert_matches({"evidence": row["evidence"], "missing": row["missing"],
                                    "vector": row["vector"]}, expected,
                                   f"评分 {sample['asset']}@{sample['tick']}")

    def test_batch_preserves_order_and_decisions(self):
        """结果按输入顺序返回，并且每一行的判定由独立复算给出。"""
        batch = self.harness.infer_ok(fixtures.INFER_BATCH)
        self.assertEqual([(row["asset"], row["tick"]) for row in batch["rows"]],
                         [(sample["asset"], sample["tick"]) for sample in fixtures.INFER_BATCH])
        self.assertEqual(batch["size"], len(fixtures.INFER_BATCH))
        self.assertEqual(batch["release"]["epoch"], self.harness.release["epoch"])
        for row in batch["rows"]:
            recomputed = reference.score(self.harness.model, row["vector"])
            self.assertEqual(row["decision"], recomputed["decision"])
            self.assertAlmostEqual(row["probability"], recomputed["probability"], places=12)

    def test_missing_channel_rejects_whole_batch_without_recording(self):
        """一行缺温度则整批拒绝；详情保留该行已选证据与缺失通道，且无批次落库。"""
        before = len(self.harness.batches())
        rejected = self.harness.call("/api/infer",
                                     {"lane": "line", "samples": fixtures.INFER_REJECT},
                                     expected=422)
        self.assertIn("全批未发出评分", rejected["error"])
        gap = [row for row in rejected["details"]["rows"] if row["asset"] == "spindle-9"][0]
        self.assertEqual(gap["missing"], ["temperature"])
        self.assertEqual(support.evidence(gap), {"vibration": "gap-v", "rpm": "gap-r"})
        self.assertIsNone(gap["vector"])
        self.assertEqual(len(self.harness.batches()), before, "拒绝的批次不应出现在目录中")

    def test_boundary_rows_are_not_silently_skipped(self):
        """窗口下界与知识时点的行必须正常评分，而不是因边界写偏被当成缺值。"""
        batch = self.harness.infer_ok(fixtures.INFER_BATCH)
        rows = self.row_map(batch)
        self.assertEqual(support.evidence(rows[("spindle-2", 24)])["vibration"], "win-v-lower")
        self.assertEqual(support.evidence(rows[("spindle-4", 24)])["vibration"], "edge-v-now")
        self.assertEqual(support.evidence(rows[("spindle-6", 50)])["vibration"], "tie-b")
        self.assertEqual(support.evidence(rows[("spindle-7", 50)])["vibration"], "copy-b")


class SealedHistoryTest(support.LiveCase):
    """补录后的回查：早先证据与已发批次都不应被新观测改写。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.harness.freeze_ok()
        cls.harness.seal_model(cls.harness.train())
        cls.harness.publish()
        cls.original_dataset = cls.harness.dataset
        cls.original_batch = cls.harness.infer_ok(fixtures.INFER_BATCH)
        cls.harness.add_backfill()
        cls.harness.add_late_labels()
        cls.after_dataset = cls.harness.freeze_ok(name="fixture-after",
                                                  label_cutoff=fixtures.LABEL_CUTOFF_LATE)

    def test_knowledge_cannot_exceed_tick(self):
        """知识时点不得晚于采样刻度：补录不可能通过抬高 knowledge 回写早先刻度。"""
        self.harness.call("/api/probe", {"contract": self.harness.contract["id"],
                                         "sample": {"asset": "spindle-10", "tick": 60,
                                                    "knowledge": 64}}, expected=422)

    def test_backfill_does_not_rewrite_earlier_tick(self):
        """spindle-10@60 的已封存证据保持 t-base；同样的观测要到 tick 64 才可见。"""
        probe_60 = self.harness.probe({"asset": "spindle-10", "tick": 60})
        self.assertEqual(support.evidence(probe_60)["temperature"], "seal-t-base")
        probe_64 = self.harness.probe({"asset": "spindle-10", "tick": 64})
        self.assertEqual(support.evidence(probe_64)["temperature"], "seal-t-back")

    def test_original_freeze_artifact_is_immutable(self):
        """补录后回查原冻结记录，逐字段仍等于封存时的内容。"""
        stored = self.harness.artifact("dataset", self.original_dataset)
        self.assertEqual(stored, self.original_dataset)
        stored_row = [row for row in stored["rows"]
                      if (row["asset"], row["tick"]) == ("spindle-10", 60)][0]
        self.assertEqual(support.evidence(stored_row)["temperature"], "seal-t-base")

    def test_original_batch_artifact_is_immutable(self):
        """补录后回查已发批次，证据与概率都仍指向原观测。"""
        stored = self.harness.artifact("batch", self.original_batch)
        self.assertEqual(stored, self.original_batch)
        row = [item for item in stored["rows"] if (item["asset"], item["tick"]) == ("spindle-10", 60)][0]
        self.assertEqual(support.evidence(row)["temperature"], "seal-t-base")

    def test_refreeze_keeps_earlier_rows_and_only_gains_new_ticks(self):
        """重新冻结时，tick 60 及更早的行不变；新可见的只有 tick 64 一类更晚刻度。"""
        before = {(row["asset"], row["tick"]): row for row in self.original_dataset["rows"]}
        after = {(row["asset"], row["tick"]): row for row in self.after_dataset["rows"]}
        for key, row in before.items():
            if key[1] <= 60:
                self.assertEqual(after[key]["evidence"], row["evidence"],
                                 f"{key} 的证据不应因补录而改变")
                self.assertEqual(after[key]["missing"], row["missing"])

    def test_new_scoring_run_sees_backfill_only_from_later_ticks(self):
        """补录后再发评分：tick 60 仍是旧证据，tick 64 才引用补录观测。"""
        batch = self.harness.infer_ok(fixtures.INFER_AFTER)
        rows = {(row["asset"], row["tick"]): row for row in batch["rows"]}
        self.assertEqual(support.evidence(rows[("spindle-10", 60)])["temperature"], "seal-t-base")
        self.assertEqual(support.evidence(rows[("spindle-10", 64)])["temperature"], "seal-t-back")
