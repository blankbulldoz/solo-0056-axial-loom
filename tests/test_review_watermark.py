"""复核入口与标签水位的回归：``POST /api/review``。

复核不重新取数或重新打分，只读取已发批次的证据并按标签水位纳入标签。这里检查：
已发批次在后来补录标签后仍指回原证据；同一批次在不同水位得到独立报告，覆盖分母
始终是全批。
"""

from . import fixtures, reference, support


class ReviewWatermarkTest(support.LiveCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.harness.freeze_ok()
        cls.harness.seal_model(cls.harness.train())
        cls.harness.publish()
        cls.batch = cls.harness.infer_ok(fixtures.INFER_BATCH)
        cls.report_low = cls.harness.review(fixtures.LABEL_CUTOFF)
        # 后到的标签修订在评分之后录入；复核应读取它而不重新打分。
        cls.harness.add_late_labels()
        cls.report_high = cls.harness.review(fixtures.LABEL_CUTOFF_LATE)

    def test_coverage_denominator_is_whole_batch(self):
        """水位 80 时 spindle-11 的标签尚未到达：它不算已知，但仍留在覆盖分母里。"""
        metrics = self.report_low["metrics"]
        self.assertEqual(metrics["known"], len(fixtures.INFER_BATCH) - 1)
        self.assertEqual(metrics["coverage"], metrics["known"] / len(fixtures.INFER_BATCH))
        late = [row for row in self.report_low["rows"] if row["asset"] == "spindle-11"][0]
        self.assertIsNone(late["label"])

    def test_metrics_recomputed_from_selected_labels(self):
        """按标签水位独立挑选标签后复算计数，应与报告一致。"""
        selected = []
        for row in self.batch["rows"]:
            label = reference.label_revision(fixtures.LABELS, row["asset"], row["tick"],
                                             fixtures.LABEL_CUTOFF)
            if label is not None:
                selected.append((label["value"], row["decision"], row["probability"]))
        expected = reference.metrics(selected)
        expected["coverage"] = expected["known"] / self.batch["size"]
        self.assertEqual(self.report_low["metrics"], expected)

    def test_later_label_revision_creates_independent_report(self):
        """水位 90 时 spindle-10@60 的标签被重判，产生独立报告且指标变化。"""
        low = {row["asset"]: row["label"] for row in self.report_low["rows"]}
        high = {row["asset"]: row["label"] for row in self.report_high["rows"]}
        self.assertEqual(low["spindle-10"]["value"], 0)
        self.assertEqual(high["spindle-10"]["value"], 1)
        self.assertNotEqual(self.report_low["id"], self.report_high["id"])
        self.assertLess(self.report_high["metrics"]["accuracy"], self.report_low["metrics"]["accuracy"])

    def test_reports_keep_predictions_not_rescored(self):
        """复核行沿用已发批次的概率与判定，不因新标签而重新打分。"""
        for report in (self.report_low, self.report_high):
            for row in report["rows"]:
                self.assertIn("probability", row)
                self.assertIn("decision", row)
                stored = [item for item in self.batch["rows"]
                          if (item["asset"], item["tick"]) == (row["asset"], row["tick"])][0]
                self.assertEqual(row["probability"], stored["probability"])
                self.assertEqual(row["decision"], stored["decision"])
