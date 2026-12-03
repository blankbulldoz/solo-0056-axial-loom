"""探查入口的时点选择回归：``POST /api/probe``。

每条检查只回答一件事：在给定的 ``(asset, tick, knowledge)`` 下，公开入口实际引用了
哪些观测、哪些通道缺失。期望来自 ``tests/reference.py`` 对原始输入的独立验算；
失败信息会带上实际证据与缺失通道，便于判断问题出在窗口边界、知识时点还是同点优先级。
"""

from . import fixtures, support


class ProbeSelectionTest(support.LiveCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.responses = support.by_case([cls.harness.probe(probe["sample"])
                                         for probe in fixtures.PROBES])

    def result(self, case):
        return self.responses[case]

    # 边界：窗口下界 -----------------------------------------------------
    def test_window_lower_bound_inclusive(self):
        """观测恰好在 ``tick-window`` 上必须入选。"""
        sample = {"asset": "spindle-2", "tick": 24}
        support.assert_matches(self.result(("window-lower-inclusive", 24)),
                               support.oracle(sample), "窗口下界包含")

    def test_window_lower_bound_exclusive(self):
        """比下界早一格必须排除；该通道没有别的候选，因此整体缺值。"""
        sample = {"asset": "spindle-3", "tick": 24}
        result = self.result(("window-lower-exclusive", 24))
        support.assert_matches(result, support.oracle(sample), "窗口下界排除")
        self.assertEqual(result["missing"], ["vibration"])
        self.assertIsNone(result["vector"])

    # 边界：知识时点 -----------------------------------------------------
    def test_knowledge_boundary_inclusive(self):
        """``available == knowledge == tick`` 必须可见。"""
        sample = {"asset": "spindle-4", "tick": 24}
        support.assert_matches(self.result(("knowledge-equal", 24)),
                               support.oracle(sample), "知识时点包含")

    def test_knowledge_boundary_exclusive(self):
        """更近的观测若晚于知识时点到达，当时不可见。"""
        sample = {"asset": "spindle-5", "tick": 24}
        result = self.result(("knowledge-past", 24))
        support.assert_matches(result, support.oracle(sample), "知识时点排除")
        self.assertEqual(result["missing"], ["vibration"])

    # 演示主轴：迟到与同点修订 -------------------------------------------
    def test_late_arrival_visibility_tracks_tick(self):
        """更近的迟到观测在 tick=20 不可见，把刻度推进到 22 才入选。"""
        sample = {"asset": "spindle-1", "tick": 20}
        early = self.result(("demo-late-arrival", 19))
        support.assert_matches(early, support.oracle({**sample, "knowledge": 19}), "迟到观测 k=19")
        self.assertEqual(support.evidence(early)["vibration"], "r0-vibration")
        on_time = self.result(("demo-same-point-revision", 20))
        support.assert_matches(on_time, support.oracle(sample), "同点修订 k=20")
        self.assertEqual(support.evidence(on_time)["vibration"], "revision-b")
        late = self.result(("demo-late-arrival", 22))
        support.assert_matches(late, support.oracle({"asset": "spindle-1", "tick": 22}), "迟到观测 tick=22")
        self.assertEqual(support.evidence(late)["vibration"], "late-tilt")

    def test_same_point_revision_prefers_larger_id(self):
        """revision-a/revision-b 同刻到达，按 id 降序选 revision-b。"""
        result = self.result(("demo-same-point-revision", 20))
        self.assertEqual(support.evidence(result)["vibration"], "revision-b")

    # 优先级：同点并列 ---------------------------------------------------
    def test_same_point_id_tie_break(self):
        """tie-a/tie-b 同刻同到达，id 降序选 tie-b（值 6 而非 5）。"""
        result = self.result(("tie-id-desc", 50))
        support.assert_matches(result, support.oracle({"asset": "spindle-6", "tick": 50}), "同点 id 并列")
        self.assertEqual(support.evidence(result)["vibration"], "tie-b")

    def test_same_point_identical_readings_differ_only_by_id(self):
        """copy-a/copy-b 读数完全相同；选中编号是唯一可审查的痕迹。"""
        result = self.result(("tie-identical-id", 50))
        support.assert_matches(result, support.oracle({"asset": "spindle-7", "tick": 50}), "同点同值并列")
        self.assertEqual(support.evidence(result)["vibration"], "copy-b")

    def test_same_point_later_arrival_beats_smaller_id(self):
        """observed 相同则比较 available；alpha-late 后到但 id 更小，仍应选中。"""
        result = self.result(("tie-arrival-late", 52))
        support.assert_matches(result, support.oracle({"asset": "spindle-8", "tick": 52}), "同点到达优先")
        self.assertEqual(support.evidence(result)["vibration"], "alpha-late")

    def test_same_point_earlier_arrival_overrides_larger_id(self):
        """knowledge=50 时 alpha-late 尚未到达，只能选 zeta-early。"""
        sample = {"asset": "spindle-8", "tick": 52, "knowledge": 50}
        result = self.result(("tie-arrival-early", 50))
        support.assert_matches(result, support.oracle(sample), "同点较早到达")
        self.assertEqual(support.evidence(result)["vibration"], "zeta-early")

    # 优先级：observed 先于 available -----------------------------------
    def test_observed_rank_beats_arrival_order(self):
        """29 比 28 更近；即使 29 到得更晚，也必须按 observed 优先选 29。"""
        result = self.result(("ranking-observed-first", 30))
        support.assert_matches(result, support.oracle({"asset": "spindle-12", "tick": 30}), "observed 优先")
        self.assertEqual(support.evidence(result)["vibration"], "rank-near")

    # 完整性：缺通道保留已有证据 ----------------------------------------
    def test_missing_channel_keeps_other_evidence(self):
        """温度全在窗口外：振动与转速照常引用，温度进缺失列表。"""
        result = self.result(("missing-channel", 70))
        support.assert_matches(result, support.oracle({"asset": "spindle-9", "tick": 70}), "单通道缺失")
        self.assertEqual(support.evidence(result), {"vibration": "gap-v", "rpm": "gap-r"})
        self.assertEqual(result["missing"], ["temperature"])

    def test_knowledge_before_any_arrival_misses_everything(self):
        """knowledge=18 早于三个通道的所有到达：三通道全缺，没有向量。"""
        sample = {"asset": "spindle-1", "tick": 20, "knowledge": 18}
        result = self.result(("missing-all", 18))
        support.assert_matches(result, support.oracle(sample), "全部缺失")
        self.assertIsNone(result["vector"])
        self.assertEqual(result["missing"], ["vibration", "temperature", "rpm"])
