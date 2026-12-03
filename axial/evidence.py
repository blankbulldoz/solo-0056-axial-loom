"""Paired release audit.

A replacement is approved against the model that is serving at the moment of
the audit. Both models are scored on the *same* frozen evaluation samples and
the *same* label revisions; what differs is which rows each model can encode
at all. The record therefore keeps two views apart:

* the paired view: rows both models score, compared for quality;
* the coverage view: rows only one side can score, compared for what a
  replacement would add or drop.

The audit is evidence for exactly one pair of model artifacts and one frozen
evaluation set. It is bound to one release generation when used.
"""

from . import artifacts, features, lanes, metrics, prediction
from .faults import Rejected
from .wire import integer, number, obj, token


# Defaults; an operator may tighten or relax them in the audit request.
POLICY = {
    "min_paired": 8,
    "min_gain": 1,
    "max_coverage_loss": {"bench": 0.25, "line": 0.10},
    "max_correct_lost": {"bench": 1, "line": 0},
}


def contract_of(db, model):
    return artifacts.find(db, "contract", model["contract"])


def _side(db, model, contract, sample):
    row = features.vector(db, contract, sample)
    scored = row["vector"] is not None
    side = {"model": model["id"], "contract": contract["id"], "scored": scored,
            "missing": row["missing"], "features": row["evidence"]}
    if scored:
        side.update(prediction.compute(model, row["vector"]))
    return side


def _label(row):
    label = row.get("label")
    if label is None:
        return None
    return {"id": label.get("id"), "available": label.get("available"), "value": label["value"]}


def _bounds(lane, request):
    merged = {"min_paired": POLICY["min_paired"], "min_gain": POLICY["min_gain"],
              "max_coverage_loss": POLICY["max_coverage_loss"][lane],
              "max_correct_lost": POLICY["max_correct_lost"][lane]}
    for name in ("min_paired", "min_gain", "max_correct_lost"):
        if name in request:
            merged[name] = integer(request[name], name)
    if "max_coverage_loss" in request:
        merged["max_coverage_loss"] = number(request["max_coverage_loss"], "max_coverage_loss", 0, 1)
    return merged


def compare(db, payload):
    """Score the candidate and the current model on one frozen evaluation set."""
    obj(payload, ("lane", "candidate", "dataset"), ("policy",))
    lane = lanes.parse(payload["lane"])
    current = lanes.lookup(db, lane)
    if current is None:
        raise Rejected("空通道首次发布没有可配对的现行模型", status=409)
    candidate = artifacts.find(db, "model", token(payload["candidate"], "candidate"))
    dataset = artifacts.find(db, "dataset", token(payload["dataset"], "dataset"))
    if dataset.get("purpose") != "evaluation":
        raise Rejected("配对比较需要用途为 evaluation 的冻结评估集", status=409,
                       details={"dataset": dataset["id"], "purpose": dataset.get("purpose", "train")})
    active_model = artifacts.find(db, "model", current["model"])
    bounds = _bounds(lane, payload.get("policy", {}))
    dataset_contract = artifacts.find(db, "contract", dataset["contract"])
    active_contract = contract_of(db, active_model)
    candidate_contract = contract_of(db, candidate)
    rows = []
    for frozen in dataset["rows"]:
        sample = {"asset": frozen["asset"], "tick": frozen["tick"], "knowledge": frozen["knowledge"]}
        label = _label(frozen)
        rows.append({"asset": sample["asset"], "tick": sample["tick"], "knowledge": sample["knowledge"],
                     "label": label,
                     "active": _side(db, active_model, active_contract, sample),
                     "candidate": _side(db, candidate, candidate_contract, sample)})
    # A row counts as coverage only when the frozen evaluation set could
    # encode it at all; a channel the evaluation contract never saw is
    # already excluded at freeze time.
    labeled = [row for row in rows if row["label"] is not None]
    paired = [row for row in labeled if row["active"]["scored"] and row["candidate"]["scored"]]
    active_only = [row for row in labeled if row["active"]["scored"] and not row["candidate"]["scored"]]
    candidate_only = [row for row in labeled if row["candidate"]["scored"] and not row["active"]["scored"]]
    both_unscored = [row for row in labeled if not row["active"]["scored"] and not row["candidate"]["scored"]]
    active_metrics = metrics.summarize((row["label"]["value"], row["active"]["decision"], row["active"]["probability"])
                                       for row in paired)
    candidate_metrics = metrics.summarize((row["label"]["value"], row["candidate"]["decision"],
                                           row["candidate"]["probability"]) for row in paired)
    wins = sum(1 for row in paired if row["candidate"]["decision"] == row["label"]["value"]
               and row["active"]["decision"] != row["label"]["value"])
    losses = sum(1 for row in paired if row["active"]["decision"] == row["label"]["value"]
                 and row["candidate"]["decision"] != row["label"]["value"])
    correct_lost = sum(1 for row in active_only if row["active"]["decision"] == row["label"]["value"])
    coverage_loss = len(active_only) / len(labeled) if labeled else 1.0
    counts = {"rows": len(rows), "labeled": len(labeled), "paired": len(paired),
              "active_only": len(active_only), "candidate_only": len(candidate_only),
              "both_unscored": len(both_unscored), "unlabeled": len(rows) - len(labeled)}
    active_correct = active_metrics["tp"] + active_metrics["tn"]
    candidate_correct = candidate_metrics["tp"] + candidate_metrics["tn"]
    checks = [
        {"code": "candidate_accuracy", "passed": candidate["validation"]["accuracy"] >= lanes.MIN_ACCURACY[lane],
         "value": candidate["validation"]["accuracy"], "limit": lanes.MIN_ACCURACY[lane]},
        {"code": "paired_samples", "passed": len(paired) >= bounds["min_paired"],
         "value": len(paired), "limit": bounds["min_paired"]},
        {"code": "paired_gain", "passed": candidate_correct - active_correct >= bounds["min_gain"],
         "value": candidate_correct - active_correct, "limit": bounds["min_gain"]},
        {"code": "coverage_loss", "passed": coverage_loss <= bounds["max_coverage_loss"],
         "value": coverage_loss, "limit": bounds["max_coverage_loss"]},
        {"code": "correct_lost", "passed": correct_lost <= bounds["max_correct_lost"],
         "value": correct_lost, "limit": bounds["max_correct_lost"]},
    ]
    record = {
        "lane": lane,
        "active": {"epoch": current["epoch"], "model": active_model["id"], "contract": active_contract["id"],
                   "validation": active_model["validation"]},
        "candidate": {"model": candidate["id"], "contract": candidate_contract["id"],
                      "validation": candidate["validation"]},
        "evaluation": {"dataset": dataset["id"], "contract": dataset_contract["id"],
                       "purpose": dataset["purpose"], "label_cutoff": dataset["label_cutoff"],
                       "counts": dataset["counts"]},
        "policy": {"lane_minimum_accuracy": lanes.MIN_ACCURACY[lane], **bounds},
        "counts": counts,
        "metrics": {"active": active_metrics, "candidate": candidate_metrics},
        "wins": wins, "losses": losses, "correct_lost": correct_lost, "coverage_loss": coverage_loss,
        "unscored": {"active_only": active_only, "candidate_only": candidate_only},
        "checks": checks, "approved": all(check["passed"] for check in checks),
        "rows": rows,
    }
    return artifacts.seal(db, "evidence", record)


def assert_usable(db, record, lane, model_id, current):
    """Reject an audit that no longer describes the pair being replaced."""
    if record["lane"] != lane:
        raise Rejected("证据属于其他推理通道", status=409)
    if record["candidate"]["model"] != model_id:
        raise Rejected("证据审核的是另一个候选制品", status=409,
                       details={"evidence": record["candidate"]["model"], "requested": model_id})
    if record["active"]["epoch"] != current["epoch"] or record["active"]["model"] != current["model"]:
        raise Rejected("审核后通道已经发布了其他版本，旧证据失效", status=409,
                       details={"evidence": {"epoch": record["active"]["epoch"], "model": record["active"]["model"]},
                                "current": {"epoch": current["epoch"], "model": current["model"]}})
    if not record["approved"]:
        failed = [check["code"] for check in record["checks"] if not check["passed"]]
        raise Rejected("配对审核未通过，候选不能替换现行模型", details={"failed": failed, "checks": record["checks"]})
    used = db.execute("SELECT lane, epoch FROM releases WHERE evidence=?", (record["id"],)).fetchone()
    if used is not None:
        raise Rejected("该证据已经用于另一个发布代", status=409,
                       details={"lane": used["lane"], "epoch": used["epoch"]})


def bind(db, record, lane, epoch):
    """Record that this audit admitted exactly one release generation."""
    db.execute("INSERT OR IGNORE INTO evidence_bindings VALUES (?, ?, ?)", (record["id"], lane, epoch))


def bindings(db, evidence_id):
    return [dict(row) for row in db.execute(
        "SELECT lane, epoch FROM evidence_bindings WHERE evidence=? ORDER BY lane, epoch", (evidence_id,)).fetchall()]


def release_audit(db, release):
    """The actual comparison recorded for a release, or why there was none."""
    if release.get("evidence") is None:
        return {"mode": "unpaired",
                "reason": "restore" if release.get("restored_from") else "first_release"}
    record = artifacts.find(db, "evidence", release["evidence"])
    return {"mode": "paired", "evidence": record["id"],
            "evaluation": record["evaluation"], "counts": record["counts"],
            "metrics": record["metrics"], "coverage_loss": record["coverage_loss"],
            "correct_lost": record["correct_lost"], "approved": record["approved"],
            "bindings": bindings(db, record["id"])}
