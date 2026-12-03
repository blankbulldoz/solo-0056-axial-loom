"""多折前向验证计划。

在既有 ``datasets.freeze`` 的单时点切分之外，本模块把一次样本清单、一组贯穿
整个计划隔离的预留设备和若干折（各自的训练截止、标签截止与验证区间）编排成
一个不可变计划制品：

* 每一折都物化为一个与 ``datasets.freeze`` 同形的 ``dataset`` 制品，可直接交给
  既有 ``POST /api/train`` 入口；
* 预留设备的样本永远不进入任何折的训练区；落在该折验证区间内的预留样本构成
  该折留出（holdout）；
* 每一折的特征按样本自身知晓刻度联结，标签只取 ``available <= 该折标签截止``
  的最晚修订——早折看不到的迟到标签在晚折可以可见；
* 每个清单样本都在计划的 ``ledger`` 中留下纳入/排除依据和原因码，数据集行内
  同时保留向量来源与标签来源。

计划与折数据集都是内容寻址制品：相同规格与相同可见修订得到相同身份；后来到达
的修订只要晚于某折标签截止，就不会改变已冻结的折。
"""

import json

from . import artifacts, features, labels, samples
from .faults import Rejected
from .wire import identity, integer, obj, token

POLICY = "rolling-validation-1"
MAX_FOLDS = 12
MAX_RESERVED = 16
MAX_STEPS = 20000
DEFAULT_STEPS = 120

# 计划折状态：ready 与既有冻结门槛同义（训练两类齐全且验证至少两条可用）。
STATUS_LABELS = {
    "ready": "可训练",
    "single_class": "训练区只剩单一类别",
    "no_train_rows": "训练区没有可用标签",
    "insufficient_validation": "预留验证样本不足两条",
}

REASON_LABELS = {
    "label_not_visible": "标签在该折标签截止时不可见",
    "feature_channels_missing": "特征契约通道在知晓刻度前未齐备",
    "reserved_device_isolated": "预留设备贯穿计划隔离，不进入训练",
    "reserved_outside_validation_interval": "预留设备样本不在该折验证区间",
    "after_train_cutoff": "非预留样本晚于该折训练截止",
}


def parse_interval(raw, field="validation"):
    obj(raw, ("start", "end"))
    start = integer(raw["start"], f"{field}.start")
    end = integer(raw["end"], f"{field}.end")
    if start >= end:
        raise Rejected("验证区间为半开区间 [start, end)，需要 start < end",
                       details={"start": start, "end": end})
    return {"start": start, "end": end}


def parse_fold(raw, index):
    if not isinstance(raw, dict):
        raise Rejected(f"folds[{index}] 需要是对象")
    obj(raw, ("name", "train_cutoff", "label_cutoff", "validation"), ("key",))
    key = token(raw.get("key") or f"f{index + 1}", f"folds[{index}].key")
    name = raw["name"]
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 40:
        raise Rejected(f"folds[{index}].name 需要是 1 至 40 字的显示名称")
    train_cutoff = integer(raw["train_cutoff"], f"folds[{index}].train_cutoff")
    label_cutoff = integer(raw["label_cutoff"], f"folds[{index}].label_cutoff")
    interval = parse_interval(raw["validation"], f"folds[{index}].validation")
    return {"key": key, "name": name.strip(), "train_cutoff": train_cutoff,
            "label_cutoff": label_cutoff, "validation": interval}


def parse_reserved(raw):
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_RESERVED:
        raise Rejected(f"reserved 需要 1 至 {MAX_RESERVED} 个预留设备标识")
    assets = [token(item, "reserved") for item in raw]
    if len(set(assets)) != len(assets):
        raise Rejected("预留设备标识不能重复")
    return assets


def _class_counts(rows, partition):
    counts = {0: 0, 1: 0}
    for row in rows:
        if row["partition"] == partition and row["usable"] and row["label"] is not None:
            value = row["label"]["value"]
            counts[value] = counts.get(value, 0) + 1
    return counts


def build_fold(db, contract, manifest, reserved, fold, *, plan_name):
    """按折边界物化一行行证据与台账，但不写制品。

    返回数据集文档、台账、状态与计数。调用方负责 ``artifacts.seal``。
    """
    reserved_set = set(reserved)
    rows = []
    ledger = []
    reason_tally = {}
    train_keys = []
    validation_keys = []

    for sample in manifest:
        evidence_row = features.vector(db, contract, sample)
        label = labels.revision(db, evidence_row["asset"], evidence_row["tick"],
                                fold["label_cutoff"])
        asset = evidence_row["asset"]
        tick = evidence_row["tick"]
        is_reserved = asset in reserved_set
        in_train_window = tick < fold["train_cutoff"]
        window = fold["validation"]
        in_validation_window = window["start"] <= tick < window["end"]
        vector_ready = evidence_row["vector"] is not None
        label_ready = label is not None

        # 角色判定：验证区间内的预留样本优先成为验证区；非预留且在训练窗内的
        # 样本是训练候选；其余全部为排除项（仍保留完整证据）。
        if is_reserved and in_validation_window:
            role, partition = "validation", "holdout"
        elif not is_reserved and in_train_window:
            role, partition = "train", "train"
        else:
            role = "excluded"
            partition = "train" if in_train_window else "holdout"

        reason = None
        included = False
        if role in ("train", "validation"):
            if vector_ready and label_ready:
                included = True
                key = (asset, tick)
                if role == "train":
                    train_keys.append(key)
                else:
                    validation_keys.append(key)
            else:
                reason = ("label_not_visible" if not label_ready
                          else "feature_channels_missing")
        else:
            # 策略性排除：数据本身可能完整，但隔离/窗口政策不允许它进入该折。
            if is_reserved and in_train_window:
                reason = "reserved_device_isolated"
            elif is_reserved:
                reason = "reserved_outside_validation_interval"
            else:
                reason = "after_train_cutoff"

        if reason is not None:
            reason_tally[reason] = reason_tally.get(reason, 0) + 1

        # usable 与既有训练入口的过滤条件一致：只有真正可进入该分区的行才为
        # True。被策略排除的预留行即使向量和标签齐全也为 False，因此既有
        # training.partition 不会把它们吸进训练。
        row = {**evidence_row, "label": label, "partition": partition,
               "usable": included, "fold_role": role, "exclusion_reason": reason}
        rows.append(row)
        ledger.append({
            "asset": asset, "tick": tick, "knowledge": sample["knowledge"],
            "reserved": is_reserved,
            "in_train_window": in_train_window,
            "in_validation_window": in_validation_window,
            "vector_complete": vector_ready,
            "missing_channels": evidence_row["missing"],
            "label": label,
            "included": included,
            "target": role if included else None,
            "reason": reason,
            "reason_label": REASON_LABELS.get(reason) if reason else None,
        })

    train_class_counts = _class_counts(rows, "train")
    validation_class_counts = _class_counts(rows, "holdout")
    train_classes = sorted(value for value, count in train_class_counts.items() if count)
    train_total = sum(train_class_counts.values())
    validation_total = sum(validation_class_counts.values())
    excluded_total = len(rows) - train_total - validation_total

    if train_total == 0:
        status = "no_train_rows"
    elif len(train_classes) < 2:
        status = "single_class"
    elif validation_total < 2:
        status = "insufficient_validation"
    else:
        status = "ready"

    counts = {"train": train_total, "holdout": validation_total,
              "excluded": excluded_total, "reasons": reason_tally}
    document = {
        "name": f"{plan_name}/{fold['key']}",
        "contract": contract["id"],
        "policy": POLICY,
        "fold_key": fold["key"],
        "fold_name": fold["name"],
        "reserved": sorted(reserved_set),
        "validation_interval": fold["validation"],
        "split": fold["train_cutoff"],
        "train_cutoff": fold["train_cutoff"],
        "label_cutoff": fold["label_cutoff"],
        "rows": rows,
        "counts": counts,
    }
    return {
        "document": document,
        "ledger": ledger,
        "status": status,
        "counts": counts,
        "train_class_counts": train_class_counts,
        "validation_class_counts": validation_class_counts,
        "train_classes": train_classes,
        "train_keys": train_keys,
        "validation_keys": validation_keys,
        "dataset_identity": identity("dataset", document),
    }


def plan(db, payload):
    obj(payload, ("name", "contract", "reserved", "samples", "folds"))
    name = token(payload["name"], "name")
    contract = artifacts.find(db, "contract", token(payload["contract"], "contract"))
    reserved = parse_reserved(payload["reserved"])
    # 归一化排序使同一清单的身份与提交顺序无关。
    manifest = sorted(samples.batch(payload["samples"], 1000),
                      key=lambda item: (item["tick"], item["asset"]))
    raw_folds = payload["folds"]
    if not isinstance(raw_folds, list) or not 1 <= len(raw_folds) <= MAX_FOLDS:
        raise Rejected(f"folds 需要 1 至 {MAX_FOLDS} 个折")
    fold_specs = []
    fold_keys = set()
    for index, raw_fold in enumerate(raw_folds):
        fold = parse_fold(raw_fold, index)
        if fold["key"] in fold_keys:
            raise Rejected("折标识在同一计划内不能重复", details={"key": fold["key"]})
        fold_keys.add(fold["key"])
        fold_specs.append(fold)

    fold_entries = []
    for fold in fold_specs:
        materialized = build_fold(db, contract, manifest, reserved, fold, plan_name=name)
        dataset = artifacts.seal(db, "dataset", materialized["document"])
        fold_entries.append({
            "key": fold["key"], "name": fold["name"],
            "train_cutoff": fold["train_cutoff"], "label_cutoff": fold["label_cutoff"],
            "validation": fold["validation"],
            "dataset": dataset["id"], "status": materialized["status"],
            "status_label": STATUS_LABELS[materialized["status"]],
            "counts": materialized["counts"],
            "train_class_counts": materialized["train_class_counts"],
            "validation_class_counts": materialized["validation_class_counts"],
            "train_classes": materialized["train_classes"],
            "ledger": materialized["ledger"],
        })

    document = {
        "name": name,
        "contract": contract["id"],
        "policy": POLICY,
        "reserved": reserved,
        "samples": manifest,
        "folds": fold_entries,
    }
    # 内容寻址：相同计划规格在相同可见数据上重复提交得到同一 plan 与同一批
    # fold dataset 身份；seal 的 INSERT OR IGNORE 保证重复提交不产生新记录。
    return artifacts.seal(db, "plan", document)


def plan_detail(db, plan_id):
    return artifacts.find(db, "plan", token(plan_id, "plan"))


def _all_artifacts(db, kind):
    rows = db.execute(
        "SELECT document FROM artifacts WHERE kind=? ORDER BY rowid", (kind,)).fetchall()
    return [json.loads(row[0]) for row in rows]


def compare(db, payload):
    """汇总一个计划各折的冻结边界、已建运行/模型与跨折训练集重叠。"""
    obj(payload, ("plan",))
    plan = plan_detail(db, token(payload["plan"], "plan"))
    runs = _all_artifacts(db, "run")
    models = _all_artifacts(db, "model")
    runs_by_dataset = {}
    for run in runs:
        runs_by_dataset.setdefault(run["dataset"], []).append(run)
    models_by_run = {}
    for model in models:
        models_by_run.setdefault(model["run"], []).append(model)

    folds_out = []
    train_key_sets = {}
    for fold in plan["folds"]:
        dataset = artifacts.find(db, "dataset", fold["dataset"])
        train_keys = {(row["asset"], row["tick"]) for row in dataset["rows"]
                      if row["partition"] == "train" and row["usable"]}
        train_key_sets[fold["key"]] = train_keys
        fold_runs = runs_by_dataset.get(fold["dataset"], [])
        latest_run = fold_runs[-1] if fold_runs else None
        latest_model = None
        if latest_run is not None:
            fold_models = models_by_run.get(latest_run["id"], [])
            latest_model = fold_models[-1] if fold_models else None
        folds_out.append({
            "key": fold["key"], "name": fold["name"],
            "status": fold["status"], "status_label": fold["status_label"],
            "train_cutoff": fold["train_cutoff"], "label_cutoff": fold["label_cutoff"],
            "validation": fold["validation"], "counts": fold["counts"],
            "train_classes": fold["train_classes"],
            "train_class_counts": fold["train_class_counts"],
            "validation_class_counts": fold["validation_class_counts"],
            "dataset": fold["dataset"], "run_count": len(fold_runs),
            "run": None if latest_run is None else {
                "id": latest_run["id"], "state": latest_run["state"],
                "cursor": latest_run["cursor"], "steps": latest_run["steps"],
                "rate": latest_run["rate"], "threshold": latest_run["threshold"],
                "stats": latest_run["stats"],
                "metrics": (latest_run.get("holdout") or {}).get("metrics"),
            },
            "model": None if latest_model is None else {
                "id": latest_model["id"], "validation": latest_model["validation"]},
        })

    overlap = []
    keys = [fold["key"] for fold in plan["folds"]]
    for index, key_a in enumerate(keys):
        for key_b in keys[index + 1:]:
            shared = train_key_sets[key_a] & train_key_sets[key_b]
            overlap.append({"a": key_a, "b": key_b,
                            "shared_train_rows": len(shared)})

    return {
        "kind": "validation-compare", "plan": plan["id"], "name": plan["name"],
        "policy": plan.get("policy"), "reserved": plan["reserved"],
        "folds": folds_out, "overlap": overlap,
        "guidance": (
            "各折归一化中心与尺度只由该折训练区拟合，随折边界和标签水位变化；"
            "比较指标时先核对状态、cutoff 与验证区间。折数据集内容寻址且不可变，"
            "为计划新增折不会改变既有折的数据集、运行或模型身份。"),
    }


def cost(db, payload):
    """估算向已有计划新增（或替换）一个重叠折的物化与重跑成本。

    只做纯函数预览，不写任何制品；返回与现有折的样本重叠、确定性运算量以及
    重跑范围结论。
    """
    obj(payload, ("plan", "fold"), ("steps",))
    plan = plan_detail(db, token(payload["plan"], "plan"))
    steps = integer(payload.get("steps", DEFAULT_STEPS), "steps", 1, MAX_STEPS)
    candidate = parse_fold(payload["fold"], len(plan["folds"]))
    contract = artifacts.find(db, "contract", plan["contract"])
    materialized = build_fold(db, contract, plan["samples"], plan["reserved"],
                             candidate, plan_name=plan["name"])

    overlap = []
    for fold in plan["folds"]:
        dataset = artifacts.find(db, "dataset", fold["dataset"])
        existing_keys = {(row["asset"], row["tick"]) for row in dataset["rows"]
                         if row["partition"] == "train" and row["usable"]}
        shared = existing_keys & set(materialized["train_keys"])
        overlap.append({
            "key": fold["key"], "name": fold["name"], "dataset": fold["dataset"],
            "existing_train_rows": len(existing_keys),
            "candidate_train_rows": materialized["counts"]["train"],
            "shared_train_rows": len(shared),
        })

    channels = len(contract["channels"])
    counts = materialized["counts"]
    cost_model = {
        "channels": channels,
        "manifest_samples": len(plan["samples"]),
        "train_rows": counts["train"],
        "validation_rows": counts["holdout"],
        "excluded_rows": counts["excluded"],
        "planned_updates": steps,
        "materialize_feature_cells": len(plan["samples"]) * channels,
        "fit_feature_cells": counts["train"] * channels,
        "gradient_feature_cells": steps * channels,
        "score_feature_cells": counts["holdout"] * channels,
    }
    cost_model["total_feature_cells"] = sum(
        cost_model[key] for key in ("materialize_feature_cells", "fit_feature_cells",
                                    "gradient_feature_cells", "score_feature_cells"))

    replaces = next((fold for fold in plan["folds"] if fold["key"] == candidate["key"]), None)
    rerun = {
        "new_fold_key": candidate["key"],
        "existing_fold_datasets": [fold["dataset"] for fold in plan["folds"]],
        "unchanged_fold_datasets": [fold["dataset"] for fold in plan["folds"]
                                   if fold["key"] != candidate["key"]],
        "new_dataset_identity": materialized["dataset_identity"],
        "new_run_required": True,
        "note": ("新增折只物化一个新 dataset 并需要一次新训练；既有折制品按内容"
                 "身份冻结，其运行游标和模型登记不受影响，无需重跑。"),
    }
    if replaces is not None:
        identity_changed = materialized["dataset_identity"] != replaces["dataset"]
        rerun["replaces_existing"] = {
            "key": replaces["key"], "old_dataset": replaces["dataset"],
            "candidate_dataset": materialized["dataset_identity"],
            "identity_changed": identity_changed,
            "rerun_old_fold": identity_changed,
        }
        if identity_changed:
            rerun["note"] = ("候选折复用了已有折标识但边界/可见修订不同，折数据集"
                             "身份变化，该折既有运行与模型必须按新数据集重跑；其余折不变。")

    return {
        "kind": "validation-cost", "plan": plan["id"], "plan_name": plan["name"],
        "candidate": candidate, "status": materialized["status"],
        "status_label": STATUS_LABELS[materialized["status"]],
        "counts": counts,
        "train_class_counts": materialized["train_class_counts"],
        "validation_class_counts": materialized["validation_class_counts"],
        "train_classes": materialized["train_classes"],
        "overlap": overlap, "cost": cost_model, "rerun": rerun,
        "reason_labels": REASON_LABELS,
    }
