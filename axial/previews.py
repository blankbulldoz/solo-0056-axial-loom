"""Arrival-time correction previews for sealed inference batches.

A preview replays history *without* mutating it: the corrected signal keeps its
stored arrival tick, and each sealed batch is re-evaluated with the sample tick,
knowledge tick and the model generation that actually issued the score. The
batch signal watermark keeps observations imported after the batch was sealed
out of the counterfactual; batches sealed before watermarks existed get
explicitly unknown conclusions instead of guessed ones.
"""

from . import artifacts, prediction, signals
from .faults import Rejected
from .wire import integer, obj, token

PROBABILITY_TOLERANCE = 1e-12
CHANGE_KIND_LABELS = {
    "evidence-changed": "观测证据变化",
    "probability-changed": "概率变化",
    "decision-flipped": "决策翻转",
    "became-missing": "变为缺输入",
}


def _channel_windows(contract):
    return {spec["name"]: spec["window"] for spec in contract["channels"]}


def _sealed_vector(contract, row):
    values, missing = [], []
    for spec in contract["channels"]:
        pick = next((item for item in row["evidence"] if item["channel"] == spec["name"]), None)
        if pick is None:
            missing.append(spec["name"])
        else:
            values.append(pick["value"])
    return (None if missing else values), missing


def _excluded_in_window(db, signal_record, batch, row, window, corrected_arrival):
    """Observations the corrected timeline would surface but the snapshot bans."""
    if batch.get("signal_watermark") is None:
        return []
    watermark = batch["signal_watermark"]
    rows = db.execute(
        "SELECT id, observed, available, seq FROM signals WHERE asset=? AND channel=? "
        "AND observed BETWEEN ? AND ? AND seq>?",
        (signal_record["asset"], signal_record["channel"], row["tick"] - window, row["tick"], watermark),
    ).fetchall()
    return [{"id": item["id"], "observed": item["observed"], "available": item["available"], "seq": item["seq"]}
            for item in rows
            if (item["available"] if item["id"] != signal_record["id"] else corrected_arrival) <= row["knowledge"]]


def _replay_row(db, contract, model, batch, row, signal_record, corrected_arrival):
    windows = _channel_windows(contract)
    target_channel = signal_record["channel"]
    original_vector, original_missing = _sealed_vector(contract, row)
    original_scored = prediction.compute(model, original_vector) if original_vector is not None else None
    recheck_matches = (
        original_scored is not None
        and abs(original_scored["probability"] - row["probability"]) <= PROBABILITY_TOLERANCE
        and original_scored["decision"] == row["decision"]
    )
    original_pick = next((item for item in row["evidence"] if item["channel"] == target_channel), None)

    watermark = batch.get("signal_watermark")
    counterfactual_pick = signals.choose(
        db, signal_record["asset"], target_channel,
        row["tick"] - windows[target_channel], row["tick"], row["knowledge"],
        visibility={signal_record["id"]: corrected_arrival}, watermark=watermark,
    )
    excluded = _excluded_in_window(db, signal_record, batch, row, windows[target_channel], corrected_arrival)

    confidence = "confirmed"
    unknown_reasons = []
    if watermark is None and counterfactual_pick is not None and \
            (original_pick is None or counterfactual_pick["id"] != original_pick["id"]):
        # Without a snapshot watermark a different current-state winner might be
        # an observation that did not exist when the batch was sealed.
        confidence = "unknown"
        unknown_reasons.append("批次封存时尚无信号水位，无法排除快照后导入的观测顶替")

    cf_evidence = []
    cf_missing = []
    for spec in contract["channels"]:
        if spec["name"] == target_channel:
            pick = counterfactual_pick
        else:
            pick = next((item for item in row["evidence"] if item["channel"] == spec["name"]), None)
        if pick is None:
            cf_missing.append(spec["name"])
        cf_evidence.append(None if pick is None else {
            "channel": spec["name"], "id": pick["id"], "observed": pick["observed"],
            "available": pick["available"], "value": pick["value"]})

    counterfactual = {"evidence": cf_evidence, "missing": cf_missing,
                      "margin": None, "probability": None, "decision": None}
    if not cf_missing:
        cf_vector = [pick["value"] for pick in cf_evidence]
        scored = prediction.compute(model, cf_vector)
        counterfactual.update(scored)
        counterfactual["vector"] = cf_vector
    else:
        counterfactual["vector"] = None

    kinds = []
    cf_pick_id = None if counterfactual_pick is None else counterfactual_pick["id"]
    original_pick_id = None if original_pick is None else original_pick["id"]
    if original_pick_id != cf_pick_id:
        kinds.append("evidence-changed")
    if original_vector is not None and counterfactual["vector"] is None:
        kinds.append("became-missing")
    elif original_scored is not None and counterfactual["vector"] is not None:
        if abs(original_scored["probability"] - counterfactual["probability"]) > PROBABILITY_TOLERANCE:
            kinds.append("probability-changed")
        if original_scored["decision"] != counterfactual["decision"]:
            kinds.append("decision-flipped")

    original_record = {"evidence": row["evidence"], "vector": original_vector,
                       "missing": original_missing,
                       "margin": None, "probability": None, "decision": None}
    if original_scored is not None:
        original_record.update({key: original_scored[key] for key in ("margin", "probability", "decision")})
    else:
        original_record["probability"] = row.get("probability")
        original_record["decision"] = row.get("decision")

    return {
        "batch": batch["id"], "lane": batch["release"]["lane"], "epoch": batch["release"]["epoch"],
        "model": batch["release"]["model"], "asset": row["asset"], "tick": row["tick"],
        "knowledge": row["knowledge"], "confidence": confidence, "unknown_reasons": unknown_reasons,
        "change_kinds": kinds, "recheck_matches": recheck_matches,
        "corrected_signal_within_watermark": watermark is None or signal_record["seq"] <= watermark,
        "excluded_observations": excluded,
        "original": original_record,
        "counterfactual": counterfactual,
    }


def preview(db, payload):
    obj(payload, ("signal", "new_available"))
    signal_id = token(payload["signal"], "signal")
    record = db.execute("SELECT * FROM signals WHERE id=?", (signal_id,)).fetchone()
    if record is None:
        raise Rejected("找不到对应观测编号", status=404)
    signal_record = dict(record)
    corrected_arrival = integer(payload["new_available"], "new_available")
    if corrected_arrival < signal_record["observed"]:
        raise Rejected("到达时间不能早于采集时间")
    if corrected_arrival == signal_record["available"]:
        raise Rejected("更正后的到达时间与现值相同，没有需要预览的变化", status=409)

    stored_batches = [artifacts.find(db, "batch", item[0]) for item in db.execute(
        "SELECT id FROM artifacts WHERE kind='batch' ORDER BY rowid")]
    candidate_batches, out_of_scope, replayed = [], [], []
    for batch in stored_batches:
        try:
            contract = artifacts.find(db, "contract", batch["contract"])
            model = artifacts.find(db, "model", batch["release"]["model"])
        except Rejected as exc:
            out_of_scope.append({"batch": batch["id"], "reason": f"引用制品不可读：{exc}"})
            continue
        windows = _channel_windows(contract)
        if signal_record["channel"] not in windows:
            out_of_scope.append({"batch": batch["id"], "reason": "契约不包含被更正通道"})
            continue
        window = windows[signal_record["channel"]]
        candidate_rows = [row for row in batch["rows"]
                          if row["asset"] == signal_record["asset"]
                          and row["tick"] - window <= signal_record["observed"] <= row["tick"]]
        if not candidate_rows:
            out_of_scope.append({"batch": batch["id"], "reason": "批次内没有同设备且窗口覆盖该观测的请求"})
            continue
        candidate_batches.append({
            "batch": batch["id"], "lane": batch["release"]["lane"], "epoch": batch["release"]["epoch"],
            "model": batch["release"]["model"], "signal_watermark": batch.get("signal_watermark"),
            "total_rows": batch["size"], "candidate_rows": len(candidate_rows),
            "matched": [{"asset": row["asset"], "tick": row["tick"], "knowledge": row["knowledge"]}
                        for row in candidate_rows]})
        for row in candidate_rows:
            replayed.append(_replay_row(db, contract, model, batch, row, signal_record, corrected_arrival))

    affected = [item for item in replayed if item["change_kinds"]]
    unknown_rows = [item for item in replayed if item["confidence"] == "unknown"]
    scope = {
        "batches_scanned": len(stored_batches),
        "candidate_batches": candidate_batches,
        "out_of_scope": out_of_scope,
        "candidate_rows": len(replayed),
        "reencoded_rows": len(replayed),
        "affected_rows": len(affected),
        "unknown_rows": len(unknown_rows),
    }
    conclusion = {
        "affected": [{"batch": item["batch"], "asset": item["asset"], "tick": item["tick"],
                      "change_kinds": item["change_kinds"], "confidence": item["confidence"]}
                     for item in affected],
        "decision_flips": [{"batch": item["batch"], "asset": item["asset"], "tick": item["tick"],
                            "from": item["original"]["decision"], "to": item["counterfactual"]["decision"],
                            "confidence": item["confidence"]}
                           for item in affected if "decision-flipped" in item["change_kinds"]],
        "unknown": [{"batch": item["batch"], "asset": item["asset"], "tick": item["tick"],
                     "unknown_reasons": item["unknown_reasons"]} for item in unknown_rows],
        "kind_counts": {label: sum(1 for item in replayed if kind in item["change_kinds"])
                        for kind, label in CHANGE_KIND_LABELS.items()},
    }
    document = {
        "name": f"arrival-correction:{signal_id}",
        "correction": {"signal": {key: signal_record[key] for key in
                                  ("id", "asset", "channel", "observed", "available", "value", "seq")},
                       "available_before": signal_record["available"],
                       "available_after": corrected_arrival},
        "scope": scope, "rows": replayed, "conclusion": conclusion,
    }
    return artifacts.seal(db, "preview", document)
