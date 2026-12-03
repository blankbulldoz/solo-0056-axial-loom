#!/usr/bin/env python3
"""R009 复现第二步：对运行中的真实 Axial 服务执行固定清单诊断。

做的事：
  1. 经 GET /api/artifact 取两个真实登记制品与契约文档；
  2. 对清单每条请求 × 两个契约调用真实 POST /api/probe，逐通道保存选中观测；
  3. 用同一份清单经真实 POST /api/infer 回放：长通道全量成功、短通道全量 422 整批拒绝；
     另对共同可评分子集在短通道补发一批，作为短制品真实提交分数的交叉核对；
  4. 经真实 POST /api/review 在两个标签水位复核长批次、在 330 水位复核短共同批次；
  5. 用仓库自身 axial.prediction 对 probe 向量 + 制品做对照评分（阈值 0.5/0.6），
     并与已提交批次的概率逐行核对；
  6. 输出逐请求证据 JSON/CSV、analysis.json、summary.json 与 generated-tables.md。
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from lib_r009 import (DIR, EVIDENCE, WORK, Client, HttpError, decision, load_json,
                      manifest_requests, shapley_and_orders, wire_samples,
                      write_json, import_prediction)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8761")
    args = parser.parse_args()

    experiment = load_json(DIR / "experiment.json")
    state = load_json(WORK / "state.json")
    requests = manifest_requests()
    t0 = experiment["policies"]["baseline_threshold"]
    t1 = experiment["policies"]["trial_threshold"]

    client = Client(args.base_url)
    client.wait_ready()
    prediction = import_prediction()

    # ---- 0) 取真实制品与契约 ----
    model_long = client.get(f"/api/artifact/model/{state['artifacts']['long']['model']}")
    model_short = client.get(f"/api/artifact/model/{state['artifacts']['short']['model']}")
    contract_long = client.get(f"/api/artifact/contract/{state['contracts']['long']}")
    contract_short = client.get(f"/api/artifact/contract/{state['contracts']['short']}")
    write_json(EVIDENCE / "artifact-model-long.json", model_long)
    write_json(EVIDENCE / "artifact-model-short.json", model_short)
    write_json(EVIDENCE / "contract-long.json", contract_long)
    write_json(EVIDENCE / "contract-short.json", contract_short)

    # ---- 1) 逐请求 × 双契约 probe（真实取数入口） ----
    probe_results: dict[str, dict] = {}
    for req in requests:
        sample = {"asset": req["asset"], "tick": req["tick"], "knowledge": req["knowledge"]}
        for key, cid in (("long", state["contracts"]["long"]),
                         ("short", state["contracts"]["short"])):
            probe_results[f"{req['id']}::{key}"] = client.post(
                "/api/probe", {"contract": cid, "sample": sample})
    supplementary = []
    for spec in experiment.get("supplementary_probes", []):
        req = next(item for item in requests if item["id"] == spec["request_id"])
        sample = {"asset": req["asset"], "tick": req["tick"], "knowledge": spec["knowledge"]}
        entry = {"spec": spec, "results": {}}
        for key, cid in (("long", state["contracts"]["long"]),
                         ("short", state["contracts"]["short"])):
            resp = client.post("/api/probe", {"contract": cid, "sample": sample})
            entry["results"][key] = resp
            probe_results[f"{req['id']}::supp-k{spec['knowledge']}::{key}"] = resp
        supplementary.append(entry)
    write_json(EVIDENCE / "probe-results.json", probe_results)
    write_json(EVIDENCE / "supplementary-probes.json", supplementary)

    # ---- 2) 真实批量入口回放同一份清单 ----
    wire = wire_samples(requests)
    catalog_start = client.get("/api/catalog")
    batch_ids_start = {item["id"] for item in catalog_start["batch"]}

    long_lane = state["lanes"]["long"]["lane"]
    long_epoch = state["lanes"]["long"]["epoch"]
    batch_long = client.post("/api/infer", {"lane": long_lane, "expected": long_epoch,
                                            "samples": wire})
    write_json(EVIDENCE / "batch-long-manifest.json", batch_long)

    catalog_after_long = client.get("/api/catalog")
    batch_ids_after_long = {item["id"] for item in catalog_after_long["batch"]}
    assert batch_long["id"] in batch_ids_after_long

    short_lane = state["lanes"]["short"]["lane"]
    short_epoch = state["lanes"]["short"]["epoch"]
    catalog_before_short_reject = client.get("/api/catalog")
    batch_ids_before_short = {item["id"] for item in catalog_before_short_reject["batch"]}
    try:
        unexpected = client.post("/api/infer", {"lane": short_lane, "expected": short_epoch,
                                                "samples": wire})
        raise AssertionError(f"短通道全量清单应当被整批拒绝，却成功提交批次 {unexpected.get('id')}")
    except HttpError as exc:
        if exc.status != 422:
            raise
        short_reject = exc.body
    write_json(EVIDENCE / "replay-short-manifest-rejected.json", short_reject)

    catalog_after_short = client.get("/api/catalog")
    batch_ids_after_short = {item["id"] for item in catalog_after_short["batch"]}
    rejection_created_no_batch = batch_ids_before_short == batch_ids_after_short
    catalog_replay_check = {
        "batch_ids_at_start": sorted(batch_ids_start),
        "long_manifest_batch_id": batch_long["id"],
        "batch_ids_before_short_replay": sorted(batch_ids_before_short),
        "batch_ids_after_short_replay": sorted(batch_ids_after_short),
        "short_replay_status": 422,
        "short_replay_created_batch": not rejection_created_no_batch,
        "rejection_created_no_batch": rejection_created_no_batch,
        "rejected_missing_rows": short_reject.get("details", {}).get("rows", []),
    }
    write_json(EVIDENCE / "catalog-replay-check.json", catalog_replay_check)

    # 共同可评分子集（由短契约 probe 结果客观确定）在短通道补发真实批次做交叉核对。
    common_ids = [req["id"] for req in requests
                  if probe_results[f"{req['id']}::short"]["vector"] is not None]
    common_requests = [req for req in requests if req["id"] in set(common_ids)]
    batch_short_common = client.post("/api/infer", {
        "lane": short_lane, "expected": short_epoch,
        "samples": wire_samples(common_requests)})
    write_json(EVIDENCE / "batch-short-common.json", batch_short_common)

    # ---- 3) 真实复核入口 + 标签水位 ----
    review_long_273 = client.post("/api/review", {"batch": batch_long["id"], "label_cutoff": 273})
    review_long_330 = client.post("/api/review", {"batch": batch_long["id"], "label_cutoff": 330})
    review_short_330 = client.post("/api/review",
                                    {"batch": batch_short_common["id"], "label_cutoff": 330})
    write_json(EVIDENCE / "review-long-water273.json", review_long_273)
    write_json(EVIDENCE / "review-long-water330.json", review_long_330)
    write_json(EVIDENCE / "review-short-common-water330.json", review_short_330)

    # ---- 4) 逐请求证据 + 对照评分 ----
    per_request = []
    selection_csv_rows = []
    score_csv_rows = []
    max_diff_long = 0.0
    max_diff_short_common = 0.0
    long_batch_by_key = {(row["asset"], row["tick"]): row for row in batch_long["rows"]}
    short_batch_by_key = {(row["asset"], row["tick"]): row for row in batch_short_common["rows"]}

    for req in requests:
        rid = req["id"]
        pl = probe_results[f"{rid}::long"]
        ps = probe_results[f"{rid}::short"]
        rec = {"id": rid, "scenario": req["scenario"], "asset": req["asset"], "tick": req["tick"],
               "knowledge": req["knowledge"], "note": req.get("note", ""),
               "long": {"missing": pl["missing"], "evidence": pl["evidence"], "vector": pl["vector"]},
               "short": {"missing": ps["missing"], "evidence": ps["evidence"], "vector": ps["vector"]}}

        def winner(probe, channel):
            for item in probe["evidence"]:
                if item["channel"] == channel:
                    return item
            return None

        channel_compare = []
        for spec in contract_long["channels"]:
            ch = spec["name"]
            wl, ws = winner(pl, ch), winner(ps, ch)
            same = bool(wl and ws and wl["id"] == ws["id"])
            channel_compare.append({
                "channel": ch,
                "long_window": next(c["window"] for c in contract_long["channels"] if c["name"] == ch),
                "short_window": next(c["window"] for c in contract_short["channels"] if c["name"] == ch),
                "long_selected": None if wl is None else {k: wl[k] for k in ("id", "observed", "available", "value")},
                "short_selected": None if ws is None else {k: ws[k] for k in ("id", "observed", "available", "value")},
                "selected_id_same": same,
            })
            for contract_key, window, winner_row in (("long", channel_compare[-1]["long_window"], wl),
                                                    ("short", channel_compare[-1]["short_window"], ws)):
                selection_csv_rows.append({
                    "request_id": rid, "scenario": req["scenario"], "knowledge": req["knowledge"],
                    "contract": contract_key, "channel": ch, "window": window,
                    "selected_id": "" if winner_row is None else winner_row["id"],
                    "observed": "" if winner_row is None else winner_row["observed"],
                    "available": "" if winner_row is None else winner_row["available"],
                    "value": "" if winner_row is None else winner_row["value"],
                    "missing_in_contract": ch in (pl["missing"] if contract_key == "long" else ps["missing"]),
                })
        rec["channel_compare"] = channel_compare
        rec["selection_changed_on_request"] = any(
            not item["selected_id_same"] for item in channel_compare
            if item["long_selected"] is not None and item["short_selected"] is not None)

        if pl["vector"] is not None:
            sc_l = prediction.compute(model_long, pl["vector"])
            rec["score_long_artifact"] = {k: sc_l[k] for k in ("encoded", "margin", "probability", "decision")}
            committed = long_batch_by_key[(req["asset"], req["tick"])]
            max_diff_long = max(max_diff_long, abs(sc_l["probability"] - committed["probability"]))
            assert sc_l["decision"] == committed["decision"]
        else:
            rec["score_long_artifact"] = None
        if ps["vector"] is not None:
            sc_s = prediction.compute(model_short, ps["vector"])
            rec["score_short_artifact"] = {k: sc_s[k] for k in ("encoded", "margin", "probability", "decision")}
            committed_s = short_batch_by_key.get((req["asset"], req["tick"]))
            if committed_s is not None:
                max_diff_short_common = max(max_diff_short_common,
                                            abs(sc_s["probability"] - committed_s["probability"]))
                assert sc_s["decision"] == committed_s["decision"]
        else:
            rec["score_short_artifact"] = None

        p_l = rec["score_long_artifact"]["probability"] if rec["score_long_artifact"] else None
        p_s = rec["score_short_artifact"]["probability"] if rec["score_short_artifact"] else None
        score_csv_rows.append({
            "request_id": rid, "scenario": req["scenario"],
            "long_scoreable": p_l is not None, "short_scoreable": p_s is not None,
            "p_long_artifact": "" if p_l is None else round(p_l, 12),
            "p_short_artifact": "" if p_s is None else round(p_s, 12),
            "decision_long_t0.5": "" if p_l is None else decision(p_l, t0),
            "decision_long_t0.6": "" if p_l is None else decision(p_l, t1),
            "decision_short_t0.5": "" if p_s is None else decision(p_s, t0),
            "decision_short_t0.6": "" if p_s is None else decision(p_s, t1),
        })
        per_request.append(rec)

    write_json(EVIDENCE / "per-request-evidence.json", per_request)

    with (EVIDENCE / "selection-evidence.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(selection_csv_rows[0].keys()))
        writer.writeheader()
        writer.writerows(selection_csv_rows)
    with (EVIDENCE / "score-attribution.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(score_csv_rows[0].keys()))
        writer.writeheader()
        writer.writerows(score_csv_rows)

    # ---- 5) 集合划分与 2x2 顺序归因 ----
    long_ids = [r["id"] for r in per_request if r["score_long_artifact"] is not None]
    short_ids = [r["id"] for r in per_request if r["score_short_artifact"] is not None]
    coverage_loss_ids = [r["id"] for r in per_request
                         if r["score_long_artifact"] is not None and r["score_short_artifact"] is None]
    common = [r for r in per_request if r["score_long_artifact"] is not None
              and r["score_short_artifact"] is not None]
    common_rows = [{"id": r["id"],
                    "p_long": r["score_long_artifact"]["probability"],
                    "p_short": r["score_short_artifact"]["probability"]} for r in common]
    attribution = shapley_and_orders(common_rows, t0, t1)

    selection_changed_common = [r["id"] for r in common if r["selection_changed_on_request"]]
    score_diff_common = [r["id"] for r in common
                         if abs(r["score_long_artifact"]["probability"]
                                - r["score_short_artifact"]["probability"]) > 1e-12]
    threshold_flip_cases = []
    for r in common:
        p_l = r["score_long_artifact"]["probability"]
        if decision(p_l, t0) == 1 and decision(p_l, t1) == 0:
            threshold_flip_cases.append({"request_id": r["id"], "artifact": model_long["id"],
                                         "probability": p_l, "t0": t0, "t1": t1})

    def review_brief(report):
        return {"batch": report["batch"], "label_cutoff": report["label_cutoff"],
                "metrics": report["metrics"], "coverage": report["metrics"]["coverage"],
                "labeled_rows": [{"asset": x["asset"], "tick": x["tick"],
                                   "label": x["label"], "decision": x["decision"],
                                   "probability": x["probability"]} for x in report["rows"]]}

    analysis = {
        "manifest_id": experiment["task_id"],
        "thresholds": {"baseline": t0, "trial": t1},
        "contract_diff": {
            "long": contract_long, "short": contract_short,
            "channel_windows": [
                {"channel": ch["name"],
                 "long_window": next(c["window"] for c in contract_long["channels"] if c["name"] == ch["name"]),
                 "short_window": next(c["window"] for c in contract_short["channels"] if c["name"] == ch["name"])}
                for ch in contract_long["channels"]
            ],
        },
        "sets": {"manifest_size": len(requests), "long_scoreable": long_ids,
                 "short_scoreable": short_ids, "coverage_loss": coverage_loss_ids,
                 "common_scorable": [r["id"] for r in common]},
        "selection_invariant": {
            "changed_on_common": selection_changed_common,
            "holds": len(selection_changed_common) == 0,
            "reason": "选择按 observed DESC, available DESC, id DESC 取首项；短窗区间是长窗区间的嵌套子集且下界含端点 tick-2，"
                      "短窗内若存在合格行，其最高排序行必然也是长窗的最高排序行。",
        },
        "score_difference_on_common": score_diff_common,
        "threshold_flip_cases_fixed_long_model": threshold_flip_cases,
        "attribution": attribution,
        "batch_replay": {
            "long_full_manifest": {"lane": long_lane, "epoch": long_epoch, "http_status": 200,
                                   "batch_id": batch_long["id"], "size": batch_long["size"]},
            "short_full_manifest": {"lane": short_lane, "epoch": short_epoch, "http_status": 422,
                                    "error": short_reject.get("error"),
                                    "missing_row_count": len(catalog_replay_check["rejected_missing_rows"]),
                                    "missing_rows": catalog_replay_check["rejected_missing_rows"],
                                    "created_batch": catalog_replay_check["short_replay_created_batch"],
                                    "usable_scores_from_this_entry": 0},
            "short_common_subset": {"lane": short_lane, "epoch": short_epoch, "http_status": 200,
                                    "batch_id": batch_short_common["id"], "size": batch_short_common["size"]},
            "catalog_check": catalog_replay_check,
        },
        "crosscheck": {"max_abs_prob_diff_diagnostic_vs_long_batch": max_diff_long,
                       "max_abs_prob_diff_diagnostic_vs_short_common_batch": max_diff_short_common},
        "reviews": {"long_water273": review_brief(review_long_273),
                    "long_water330": review_brief(review_long_330),
                    "short_common_water330": review_brief(review_short_330)},
    }
    write_json(EVIDENCE / "analysis.json", analysis)

    summary = {
        "task": experiment["task_id"],
        "manifest_size": len(requests),
        "coverage_loss_count": len(coverage_loss_ids),
        "coverage_loss_ids": coverage_loss_ids,
        "common_scorable_count": len(common),
        "selection_changed_on_common_count": len(selection_changed_common),
        "score_differ_on_common_count": len(score_diff_common),
        "threshold_flip_cases": threshold_flip_cases,
        "alert_totals_2x2": attribution["alert_totals"],
        "net_alert_change_common_S_t1_vs_L_t0": attribution["net_trial_vs_baseline"],
        "attribution_order_model_first": attribution["order_model_first"],
        "attribution_order_threshold_first": attribution["order_threshold_first"],
        "shapley": attribution["shapley"],
        "interaction_count": attribution["interaction_count"],
        "order_dependent": attribution["order_dependent"],
        "batch_replay": {
            "long_full_committed_size": batch_long["size"],
            "short_full_http_status": 422,
            "short_full_committed_scores": 0,
            "short_full_missing_rows": len(catalog_replay_check["rejected_missing_rows"]),
            "rejection_created_no_batch": rejection_created_no_batch,
            "short_common_subset_committed_size": batch_short_common["size"],
        },
        "crosscheck_max_prob_diff": max(max_diff_long, max_diff_short_common),
        "reviews": {
            "long_273": {"known": review_long_273["metrics"]["known"],
                         "coverage": review_long_273["metrics"]["coverage"],
                         "accuracy": review_long_273["metrics"]["accuracy"],
                         "confusion": {k: review_long_273["metrics"][k] for k in ("tp", "tn", "fp", "fn")}},
            "long_330": {"known": review_long_330["metrics"]["known"],
                         "coverage": review_long_330["metrics"]["coverage"],
                         "accuracy": review_long_330["metrics"]["accuracy"],
                         "confusion": {k: review_long_330["metrics"][k] for k in ("tp", "tn", "fp", "fn")}},
            "short_common_330": {"known": review_short_330["metrics"]["known"],
                                 "coverage": review_short_330["metrics"]["coverage"],
                                 "accuracy": review_short_330["metrics"]["accuracy"],
                                 "confusion": {k: review_short_330["metrics"][k] for k in ("tp", "tn", "fp", "fn")}},
        },
    }
    write_json(EVIDENCE / "summary.json", summary)
    write_generated_tables(analysis, per_request, attribution)

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("\n[diagnose] 证据已写入", EVIDENCE)
    return 0


def write_generated_tables(analysis, per_request, attribution) -> None:
    lines = ["# R009 诊断生成表（由 diagnose.py 从真实服务响应计算）\n"]
    lines.append("## 逐请求：双契约选中观测与两个制品概率\n")
    lines.append("| 请求 | 场景 | knowledge | 长契约选中 vibration | 短契约选中 vibration | 共同集选择是否一致 | p(ML,长向量) | d@.5 | d@.6 | p(MS,短向量) | d@.5 | d@.6 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for rec in per_request:
        def vib_id(side):
            for item in rec[side]["evidence"]:
                if item["channel"] == "vibration":
                    return f"{item['id']}@{item['observed']}/a{item['available']}={item['value']}"
            return "缺失"
        sl = rec["score_long_artifact"]
        ss = rec["score_short_artifact"]
        same = "—" if rec["id"] in analysis["sets"]["coverage_loss"] else (
            "是" if not rec["selection_changed_on_request"] else "否")
        p_l = f"{sl['probability']:.4f}" if sl else ""
        p_s = f"{ss['probability']:.4f}" if ss else ""
        d_l1 = decision(sl["probability"], analysis["thresholds"]["trial"]) if sl else ""
        d_s1 = decision(ss["probability"], analysis["thresholds"]["trial"]) if ss else ""
        lines.append(
            f"| {rec['id']} | {rec['scenario']} | {rec['knowledge']} | {vib_id('long')} | {vib_id('short')} "
            f"| {same} | {p_l} | {'' if sl is None else sl['decision']} | {d_l1} "
            f"| {p_s} | {'' if ss is None else ss['decision']} | {d_s1} |")
    lines.append("\n> 表中 d@.5 为制品封存阈值判定；d@.6 为诊断对照阈值重判。完整精度见 "
                 "`evidence/score-attribution.csv` 与 `per-request-evidence.json`。\n")

    totals = attribution["alert_totals"]
    lines.append("## 共同可评分集合（8 条）2×2 告警计数\n")
    lines.append("| 模型/契约链 | 阈值 t0=0.5 | 阈值 t1=0.6 |")
    lines.append("| --- | --- | --- |")
    lines.append(f"| 长制品 ML + 长契约取数 (L) | {totals['L_t0']} | {totals['L_t1']} |")
    lines.append(f"| 短制品 MS + 短契约取数 (S) | {totals['S_t0']} | {totals['S_t1']} |\n")

    lines.append("## 两种切换顺序的逐步归因（告警数 delta）\n")
    lines.append("| 顺序 | 步骤 | 前 | 后 | delta |")
    lines.append("| --- | --- | --- | --- | --- |")
    for step in attribution["order_model_first"]:
        lines.append(f"| 先模型后阈值 | {step['step']} | {step['from']} | {step['to']} | {step['delta']:+d} |")
    for step in attribution["order_threshold_first"]:
        lines.append(f"| 先阈值后模型 | {step['step']} | {step['from']} | {step['to']} | {step['delta']:+d} |")
    lines.append(f"\n净变化 (S,t1)-(L,t0) = **{attribution['net_trial_vs_baseline']:+d}**；"
                 f"Shapley 平均归因：模型/窗口因子 {attribution['shapley']['model_window_factor']:+.1f}，"
                 f"阈值因子 {attribution['shapley']['threshold_factor']:+.1f}；"
                 f"交互项 {attribution['interaction_count']:+d}；顺序相关={attribution['order_dependent']}。\n")

    lines.append("## 覆盖与批量回放\n")
    lines.append(f"- 清单 {analysis['sets']['manifest_size']} 条；长可评分 {len(analysis['sets']['long_scoreable'])}，"
                 f"短可评分 {len(analysis['sets']['short_scoreable'])}，覆盖损失 {analysis['sets']['coverage_loss']}。")
    lines.append(f"- 共同集上选择发生变化的请求：{analysis['selection_invariant']['changed_on_common']}。")
    br = analysis["batch_replay"]
    lines.append(f"- 长通道全量回放：HTTP {br['long_full_manifest']['http_status']}，提交批次 {br['long_full_manifest']['batch_id']}（{br['long_full_manifest']['size']} 行）。")
    lines.append(f"- 短通道全量回放：HTTP {br['short_full_manifest']['http_status']}（{br['short_full_manifest']['error']}），"
                 f"缺失行 {br['short_full_manifest']['missing_row_count']}，未产生批次={br['short_full_manifest']['created_batch'] is False}，"
                 f"该入口最终可用评分 0。")
    lines.append(f"- 短通道共同子集补发：HTTP {br['short_common_subset']['http_status']}，批次 {br['short_common_subset']['batch_id']}（{br['short_common_subset']['size']} 行）。")
    lines.append(f"- 诊断重算与真实批次概率最大偏差：{analysis['crosscheck']['max_abs_prob_diff_diagnostic_vs_long_batch']:.2e} / "
                 f"{analysis['crosscheck']['max_abs_prob_diff_diagnostic_vs_short_common_batch']:.2e}。\n")

    lines.append("## 标签水位复核（真实 /api/review）\n")
    for key, title in (("long_water273", "长全量批次 @label_cutoff=273"),
                       ("long_water330", "长全量批次 @label_cutoff=330"),
                       ("short_common_water330", "短共同子集批次 @label_cutoff=330")):
        rev = analysis["reviews"][key]
        m = rev["metrics"]
        acc = "None" if m["accuracy"] is None else f"{m['accuracy']:.3f}"
        lines.append(f"- {title}: known={m['known']}, coverage={rev['coverage']:.3f}, "
                     f"accuracy={acc}, confusion=tp{m['tp']}/tn{m['tn']}/fp{m['fp']}/fn{m['fn']}, "
                     f"log_loss={m['log_loss']:.4f}")
    (EVIDENCE / "generated-tables.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
