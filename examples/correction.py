"""End-to-end arrival-time correction preview demonstration.

Runs entirely through the HTTP surface against a throwaway database:

* ``squeeze-in``  — an observation never referenced by the original evidence
  becomes visible after an earlier arrival and pushes into a sealed batch.
* ``equal-exit``  — the originally selected observation exits the visible set
  while the backup carries the identical numeric value (probability must not
  move even though the evidence id changes).
* ``backfill``    — an observation imported only after the scoring snapshot
  claims an early arrival; the snapshot watermark keeps it out of the
  counterfactual instead of rewriting history.
* ``missing``     — a corrected arrival leaves a channel without any visible
  observation, turning a scored row into an unscoreable one.
* ``legacy``      — a batch sealed before signal watermarks existed can only
  yield confirmed structure-level conclusions; replay outcomes are unknown.
* ``scope``       — unrelated historical batches stay out of the candidate
  range and never inflate the number of re-encoded rows.
"""

import json
import sqlite3
from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

from .connection import endpoint
from .lifecycle import freeze, infer, model, publish, setup

FIXTURE_SIGNALS = [
    # Equal-value backup for the equal-exit scenario: same observed and arrival
    # tick as the demo's revision-b, identical value; id order makes it winner.
    {"id": "revision-c", "asset": "spindle-1", "channel": "vibration", "observed": 18, "available": 20, "value": 2.2},
    # Post-snapshot backfill lives in its own fixture group below: it is only
    # imported after the scoring batch is sealed.
    {"id": "solo-vibe", "asset": "spindle-1", "channel": "vibration", "observed": 208, "available": 209, "value": 3.3},
    {"id": "solo-temp", "asset": "spindle-1", "channel": "temperature", "observed": 208, "available": 209, "value": 44.0},
    {"id": "solo-rpm", "asset": "spindle-1", "channel": "rpm", "observed": 208, "available": 209, "value": 1400},
    # Non-vibration channels at tick 200 (vibration stays r18-vibration).
    {"id": "v200-vibe", "asset": "spindle-1", "channel": "vibration", "observed": 197, "available": 198, "value": 2.8},
    {"id": "t200-temp", "asset": "spindle-1", "channel": "temperature", "observed": 195, "available": 196, "value": 46.0},
    {"id": "t200-rpm", "asset": "spindle-1", "channel": "rpm", "observed": 195, "available": 196, "value": 1400},
    # Non-vibration channels at tick 210.
    {"id": "t210-temp", "asset": "spindle-1", "channel": "temperature", "observed": 208, "available": 209, "value": 43.0},
    {"id": "t210-rpm", "asset": "spindle-1", "channel": "rpm", "observed": 208, "available": 209, "value": 1400},
    # Same asset, tick 220: outside every corrected window, stays out of scope.
    {"id": "far-vibe", "asset": "spindle-1", "channel": "vibration", "observed": 218, "available": 219, "value": 2.7},
    {"id": "far-temp", "asset": "spindle-1", "channel": "temperature", "observed": 218, "available": 219, "value": 37.0},
    {"id": "far-rpm", "asset": "spindle-1", "channel": "rpm", "observed": 218, "available": 219, "value": 1400},
    # Unrelated device, never touched by any correction.
    {"id": "other-vibe", "asset": "spindle-9", "channel": "vibration", "observed": 158, "available": 159, "value": 2.4},
    {"id": "other-temp", "asset": "spindle-9", "channel": "temperature", "observed": 158, "available": 159, "value": 38.0},
    {"id": "other-rpm", "asset": "spindle-9", "channel": "rpm", "observed": 158, "available": 159, "value": 1400},
    # Device that never appears in any scored batch: its correction has an
    # inspectable but empty candidate range.
    {"id": "ghost-vibe", "asset": "spindle-7", "channel": "vibration", "observed": 300, "available": 301, "value": 2.9},
]

SPINDLE_160 = {"asset": "spindle-1", "tick": 160}
SPINDLE_200 = {"asset": "spindle-1", "tick": 200}
SPINDLE_210 = {"asset": "spindle-1", "tick": 210}
SPINDLE_220 = {"asset": "spindle-1", "tick": 220}
SPINDLE9_160 = {"asset": "spindle-9", "tick": 160}


def _preview(call, signal_id, new_available):
    return call("/api/previews", {"signal": signal_id, "new_available": new_available})


def _strip_watermark(database, batch_id):
    """Simulate a batch sealed before signal watermarks existed."""
    with sqlite3.connect(database) as db:
        row = db.execute("SELECT document FROM artifacts WHERE kind='batch' AND id=?", (batch_id,)).fetchone()
        document = json.loads(row[0])
        document.pop("signal_watermark", None)
        encoded = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        db.execute("UPDATE artifacts SET document=? WHERE kind='batch' AND id=?", (encoded, batch_id))


def run(call):
    seed, contract = setup(call)
    fixed, _ = freeze(call, seed, contract)
    publish(call, model(call, fixed), 0)

    # Demo evidence batch at knowledge=tick (the late vibration is invisible at
    # its tick-19 event point because it only arrives at 22).
    batch_zero = infer(call, seed)
    row_160 = next(row for row in batch_zero["rows"] if row["tick"] == 160)
    assert row_160["evidence"][0]["id"] == "r14-vibration"

    call("/api/signals", {"signals": FIXTURE_SIGNALS})
    # Historical batch covering spindle-1 at tick 20, where the late-tilt and
    # revision-b/c signals actually live; revision-c wins the id tie-break.
    batch_twenty = call("/api/infer", {"lane": "line", "expected": 1,
                                       "samples": [{"asset": "spindle-1", "tick": 20}]})
    row_20 = batch_twenty["rows"][0]
    assert row_20["evidence"][0]["id"] == "revision-c"

    batch_one = call("/api/infer", {"lane": "line", "expected": 1,
                                    "samples": [SPINDLE_200, SPINDLE_210, SPINDLE_220]})
    row_200 = next(row for row in batch_one["rows"] if row["tick"] == 200)
    row_210 = next(row for row in batch_one["rows"] if row["tick"] == 210)
    assert row_200["evidence"][0]["id"] == "v200-vibe"
    assert row_210["evidence"][0]["id"] == "solo-vibe"

    # Imported only after the snapshot: it claims an arrival (208) that would
    # win the tick-210 vibration channel if history were rewritten naively.
    BACKFILL = [{"id": "backfill-vibe", "asset": "spindle-1", "channel": "vibration",
                 "observed": 207, "available": 230, "value": 9.8}]
    call("/api/signals", {"signals": BACKFILL})

    # Five unrelated batches: another device and other time periods.
    unrelated = []
    for index in range(5):
        tick = 240 + 10 * index
        call("/api/signals", {"signals": [
            {"id": f"u{index}-vibe", "asset": "spindle-9", "channel": "vibration",
             "observed": tick - 2, "available": tick - 1, "value": 2.5},
            {"id": f"u{index}-temp", "asset": "spindle-9", "channel": "temperature",
             "observed": tick - 2, "available": tick - 1, "value": 38.5},
            {"id": f"u{index}-rpm", "asset": "spindle-9", "channel": "rpm",
             "observed": tick - 2, "available": tick - 1, "value": 1400},
        ]})
        unrelated.append(call("/api/infer", {"lane": "line", "expected": 1,
                                             "samples": [{"asset": "spindle-9", "tick": tick}]}))
    other_batch = call("/api/infer", {"lane": "line", "expected": 1, "samples": [SPINDLE9_160]})

    # --- Scenario A: late vibration corrected to an earlier arrival. --------
    squeeze = _preview(call, "late-tilt", 19)
    assert squeeze["scope"]["batches_scanned"] == 9
    assert [item["batch"] for item in squeeze["scope"]["candidate_batches"]] == [batch_twenty["id"]]
    assert squeeze["scope"]["reencoded_rows"] == 1
    assert squeeze["scope"]["affected_rows"] == squeeze["scope"]["reencoded_rows"]
    reasons = {item["batch"]: item["reason"] for item in squeeze["scope"]["out_of_scope"]}
    assert reasons[batch_zero["id"]] == "批次内没有同设备且窗口覆盖该观测的请求"
    assert reasons[other_batch["id"]] == "批次内没有同设备且窗口覆盖该观测的请求"
    target = next(item for item in squeeze["rows"] if item["tick"] == 20)
    assert target["original"]["evidence"][0]["id"] == "revision-c"
    assert target["counterfactual"]["evidence"][0]["id"] == "late-tilt"
    assert target["recheck_matches"] is True
    assert "evidence-changed" in target["change_kinds"]
    assert "probability-changed" in target["change_kinds"]
    assert squeeze["conclusion"]["kind_counts"]["观测证据变化"] >= 1
    # The backfill observation does not exist yet at this point, so no row can
    # list it as an excluded post-snapshot observation.
    assert all(item["id"] != "backfill-vibe"
               for row in squeeze["rows"] for item in row["excluded_observations"])

    # --- Scenario B: selected observation exits, backup has the same value. --
    equal_exit = _preview(call, "revision-c", 22)
    target = next(item for item in equal_exit["rows"] if item["tick"] == 20)
    assert target["original"]["evidence"][0]["id"] == "revision-c"
    assert target["counterfactual"]["evidence"][0]["id"] == "revision-b"
    assert "evidence-changed" in target["change_kinds"]
    assert "probability-changed" not in target["change_kinds"]
    assert "decision-flipped" not in target["change_kinds"]
    assert target["original"]["probability"] == target["counterfactual"]["probability"]

    # --- Scenario C: post-snapshot backfill claiming an early arrival. -------
    backfill = _preview(call, "backfill-vibe", 208)
    target = next(item for item in backfill["rows"] if item["tick"] == 210)
    assert target["corrected_signal_within_watermark"] is False
    assert target["counterfactual"]["evidence"][0]["id"] == "solo-vibe"
    assert target["change_kinds"] == []
    assert target["excluded_observations"][0]["id"] == "backfill-vibe"
    assert backfill["scope"]["affected_rows"] == 0

    # --- Scenario D: correction makes a channel unscoreable. -----------------
    missing = _preview(call, "solo-vibe", 230)
    target = next(item for item in missing["rows"] if item["tick"] == 210)
    assert "became-missing" in target["change_kinds"]
    assert target["counterfactual"]["vector"] is None
    assert target["counterfactual"]["missing"] == ["vibration"]
    assert target["counterfactual"]["decision"] is None

    # --- Scale check: unrelated batches do not inflate re-encoded rows. ------
    assert unrelated and squeeze["scope"]["reencoded_rows"] == 1
    assert backfill["scope"]["reencoded_rows"] == 1
    assert all(item["batch"] in {batch_twenty["id"], batch_one["id"]}
               for item in backfill["scope"]["candidate_batches"])

    # --- Empty scope: a correction outside every scored window still returns
    # the inspectable candidate range and zero re-encoded rows. ---------------
    empty = _preview(call, "ghost-vibe", 305)
    assert empty["scope"]["candidate_rows"] == 0
    assert empty["scope"]["reencoded_rows"] == 0
    assert empty["scope"]["batches_scanned"] == squeeze["scope"]["batches_scanned"]
    assert len(empty["scope"]["out_of_scope"]) == empty["scope"]["batches_scanned"]
    assert empty["conclusion"]["affected"] == []

    return {
        "batch_zero": batch_zero, "batch_twenty": batch_twenty, "batch_one": batch_one,
        "unrelated": unrelated, "other_batch": other_batch, "squeeze": squeeze,
        "equal_exit": equal_exit, "backfill": backfill, "missing": missing,
    }


def main(database):
    with endpoint(database) as call:
        outcome = run(call)

    # --- Legacy batch sealed before signal watermarks existed. ---------------
    _strip_watermark(database, outcome["batch_twenty"]["id"])
    with endpoint(database) as call:
        legacy = _preview(call, "late-tilt", 19)
        target = next(item for item in legacy["rows"] if item["tick"] == 20)
        assert target["confidence"] == "unknown"
        assert target["unknown_reasons"]
        assert legacy["scope"]["unknown_rows"] == legacy["scope"]["candidate_rows"]
        # Structure-level facts stay confirmable even on a legacy batch: the
        # stored winner identity and the re-encoded recheck need no watermark.
        assert target["original"]["evidence"][0]["id"] == "revision-c"
        assert target["recheck_matches"] is True
        # The modern (watermarked) preview of the same correction is confirmed.
        assert outcome["squeeze"]["rows"][0]["confidence"] == "confirmed"
        # Previews are content-addressed: repeat calls return the same record.
        assert _preview(call, "late-tilt", 19)["id"] == legacy["id"]
        # Invalid corrections are rejected without touching sealed evidence.
        call("/api/previews", {"signal": "late-tilt", "new_available": 22}, expected=409)
        call("/api/previews", {"signal": "missing-id", "new_available": 1}, expected=404)
        call("/api/previews", {"signal": "late-tilt", "new_available": 5}, expected=422)
    return outcome, legacy


def _summarize(name, preview):
    scope = preview["scope"]
    counts = preview["conclusion"]["kind_counts"]
    print(f"{name}: 扫描 {scope['batches_scanned']} 批，候选 {scope['candidate_rows']} 行，"
          f"重编码 {scope['reencoded_rows']} 行，受影响 {scope['affected_rows']} 行，"
          f"未知 {scope['unknown_rows']} 行；{counts}")


def main_cli():
    ArgumentParser(description="通过 HTTP 核验到达时间更正预览").parse_args()
    with TemporaryDirectory(prefix="axial-correction-") as folder:
        database = Path(folder) / "fixture.sqlite3"
        outcome, legacy = main(database)
    _summarize("挤入（迟到振动改早）", outcome["squeeze"])
    _summarize("同值退出（同发生时点修订）", outcome["equal_exit"])
    _summarize("后补观测被水位挡回", outcome["backfill"])
    _summarize("变为缺输入", outcome["missing"])
    _summarize("无水位旧批次", legacy)
    print("到达时间更正预览：四个变化分类、后补隔离、候选范围与未知结论全部核验通过")


if __name__ == "__main__":
    main_cli()

