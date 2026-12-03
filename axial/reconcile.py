import math

from . import artifacts, labels, metrics
from .faults import Rejected
from .wire import integer, obj, token

METRIC_KEYS = ("tp", "tn", "fp", "fn", "known", "accuracy", "log_loss", "loss_sum", "coverage")


def row_item(row, label):
    return {"asset": row["asset"], "tick": row["tick"], "label": label,
            "decision": row["decision"], "probability": row["probability"]}


def loss_sum_of(rows):
    return math.fsum(metrics.row_loss(row["label"]["value"], row["probability"])
                     for row in rows if row["label"] is not None)


def full(db, batch, cutoff):
    items = [row_item(row, labels.revision(db, row["asset"], row["tick"], cutoff)) for row in batch["rows"]]
    report = metrics.summarize((row["label"]["value"], row["decision"], row["probability"])
                               for row in items if row["label"] is not None)
    report["coverage"] = report["known"] / batch["size"]
    return artifacts.seal(db, "review", {"batch": batch["id"], "release": batch["release"],
                                         "label_cutoff": cutoff, "rows": items, "metrics": report})


def classify(old, new, base_cutoff):
    if old is None:
        kind = "first_known"  # 未知 → 首现
    elif new is None:
        kind = "withdrawn"    # 已知 → 撤回（水位只进不退，属防御分支）
    else:
        kind = "revised"      # 已知 → 新修订胜出（含翻转）
    late = new is not None and new["available"] <= base_cutoff
    return kind, bool(old and new and old["value"] != new["value"]), late


def explain(kind, flipped, late, old, new, base_cutoff, cutoff):
    if kind == "first_known":
        reason = f"标签在新水位 {cutoff} 首次可见（修订 {new['id']} 的可见时点 {new['available']}）"
    elif kind == "withdrawn":
        reason = f"修订 {old['id']} 在新水位下不再可见"
    else:
        reason = (f"修订 {new['id']}（可见时点 {new['available']}）按可见时点降序、同刻按编号降序，"
                  f"取代旧修订 {old['id']}（可见时点 {old['available']}）")
        if flipped:
            reason += f"，标签取值由 {old['value']} 翻转为 {new['value']}"
        else:
            reason += f"，取值仍为 {new['value']}"
    if late:
        reason += (f"；该修订在上一版封存（水位 {base_cutoff}）之后才写入，但声明的可见时点 {new['available']} "
                  f"不晚于旧水位，旧版封存报告保持原样，本轮才纳入它")
    return reason


def advance(db, payload):
    obj(payload, ("based_on", "label_cutoff"), ("batch",))
    base = artifacts.find(db, "review", token(payload["based_on"], "based_on"))
    cutoff = integer(payload["label_cutoff"], "label_cutoff")
    if cutoff < base["label_cutoff"]:
        raise Rejected("标签水位只能向前推进，不能低于封存版本的水位",
                       details={"cutoff_before": base["label_cutoff"], "cutoff_requested": cutoff})
    if "batch" in payload and payload["batch"] != base["batch"]:
        raise Rejected("推进所依据的评分批次与封存复核不一致", status=409,
                       details={"batch_base": base["batch"], "batch_requested": payload["batch"]})
    batch = artifacts.find(db, "batch", base["batch"])
    if len(base["rows"]) != batch["size"] or any(
            left["asset"] != right["asset"] or left["tick"] != right["tick"]
            for left, right in zip(base["rows"], batch["rows"])):
        raise Rejected("封存复核与原评分批次的行不再一致", status=409)

    counts = {key: base["metrics"][key] for key in ("tp", "tn", "fp", "fn")}
    known = base["metrics"]["known"]
    items, changes, unapplied = [], [], []
    revisions_visible = 0
    seen_revisions = set()
    for sealed, scored in zip(base["rows"], batch["rows"]):
        old = sealed["label"]
        candidates = labels.visible(db, scored["asset"], scored["tick"], cutoff)
        revisions_visible += len(candidates)
        seen_revisions.update(item["id"] for item in candidates)
        new = candidates[0] if candidates else None
        winner = new
        for loser in candidates[1:]:  # 可见但按择一顺序落败的修订，全部留作证据
            if loser["available"] == winner["available"]:
                reason = f"同一可见时点 {winner['available']}，按修订编号降序 {winner['id']} 优先"
            else:
                reason = f"可见时点 {loser['available']} 早于现行修订的 {winner['available']}，按入站时间降序落败"
            unapplied.append({"asset": scored["asset"], "tick": scored["tick"],
                              "revision": loser, "winner": winner, "reason": reason})
        if new == old:
            items.append(sealed)  # 未受影响：直接沿用已封存的复核行
            continue

        kind, flipped, late = classify(old, new, base["label_cutoff"])
        outcome_before = metrics.outcome(old["value"], sealed["decision"]) if old else None
        outcome_after = metrics.outcome(new["value"], scored["decision"]) if new else None
        loss_before = metrics.row_loss(old["value"], sealed["probability"]) if old else None
        loss_after = metrics.row_loss(new["value"], scored["probability"]) if new else None
        if old:
            counts[outcome_before] -= 1
            known -= 1
        if new:
            counts[outcome_after] += 1
            known += 1
        changes.append({"asset": scored["asset"], "tick": scored["tick"], "kind": kind, "flipped": flipped,
                        "late": late, "old": old, "new": new,
                        "outcome_before": outcome_before, "outcome_after": outcome_after,
                        "loss_before": loss_before, "loss_after": loss_after,
                        "candidates": candidates,
                        "note": explain(kind, flipped, late, old, new, base["label_cutoff"], cutoff)})
        items.append(row_item(scored, new))

    # 混淆格与已知分母按增量加减；对数损失在已封存的同一批行上用 fsum 重新聚合，
    # 不重新取标签之外的数据、不重新打分，且与相同输入下从头复算逐位一致。
    report = metrics.redraw(counts, known, loss_sum_of(items), batch["size"])
    return artifacts.seal(db, "review", {
        "batch": batch["id"], "release": batch["release"], "label_cutoff": cutoff,
        "rows": items, "metrics": report,
        "advance": {"based_on": base["id"], "cutoff_before": base["label_cutoff"], "cutoff_after": cutoff,
                    "rows_scanned": batch["size"], "rows_touched": len(changes),
                    "rows_untouched": batch["size"] - len(changes),
                    "revisions_visible": revisions_visible, "distinct_revisions": len(seen_revisions),
                    "unapplied_revisions": unapplied,
                    "metrics_before": {key: base["metrics"][key] for key in METRIC_KEYS if key in base["metrics"]},
                    "changes": changes}})


def evaluate(db, payload):
    if "based_on" in payload:
        return advance(db, payload)
    obj(payload, ("batch", "label_cutoff"))
    batch = artifacts.find(db, "batch", token(payload["batch"], "batch"))
    cutoff = integer(payload["label_cutoff"], "label_cutoff")
    return full(db, batch, cutoff)
