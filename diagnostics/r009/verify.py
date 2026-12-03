#!/usr/bin/env python3
"""R009 可复查断言：从 evidence/ 中的真实响应与汇总核对诊断结论。

运行：python3 diagnostics/r009/verify.py
全部通过退出 0，并把逐项结果写入 evidence/checks.json。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib_r009 import EVIDENCE, DIR, load_json, write_json  # noqa: E402


def main() -> int:
    experiment = load_json(DIR / "experiment.json")
    summary = load_json(EVIDENCE / "summary.json")
    analysis = load_json(EVIDENCE / "analysis.json")
    checks = []

    def check(name: str, ok: bool, detail=None):
        checks.append({"check": name, "passed": bool(ok), "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail is not None and not ok else ""))
        return ok

    ok_all = True

    # 1) 两个契约只在 vibration 窗口长度上有差异。
    diffs = analysis["contract_diff"]["channel_windows"]
    ok = (len(diffs) == 3
          and [(d["channel"], d["long_window"], d["short_window"]) for d in diffs]
          == [("vibration", 4, 2), ("temperature", 5, 5), ("rpm", 5, 5)])
    ok_all &= check("契约仅 vibration 窗口 4->2，其余通道与顺序相同", ok, diffs)
    cl = load_json(EVIDENCE / "contract-long.json")
    cs = load_json(EVIDENCE / "contract-short.json")
    ok = [c["name"] for c in cl["channels"]] == [c["name"] for c in cs["channels"]] == [
        "vibration", "temperature", "rpm"]
    ok_all &= check("通道名称与顺序一致", ok)

    # 2) 清单固定且每条知识水位合法。
    manifest = load_json(DIR / "manifest.json")
    reqs = manifest["requests"]
    ok = len(reqs) == 10 and len({(r["asset"], r["tick"]) for r in reqs}) == 10
    ok_all &= check("清单 10 条且 (asset,tick) 唯一", ok, len(reqs))
    ok = all(isinstance(r["knowledge"], int) and 0 <= r["knowledge"] <= r["tick"] for r in reqs)
    ok_all &= check("每条请求 knowledge 为不超过 tick 的整数水位", ok)

    # 3) 三类必备覆盖。
    designed = experiment["designed_coverage"]
    ok = summary["coverage_loss_ids"] == designed["coverage_loss_under_short"]
    ok_all &= check("短窗口缺值覆盖 = 设计的 R01/R02", ok, summary["coverage_loss_ids"])
    ok = summary["common_scorable_count"] == 8 and set(summary and analysis["sets"]["common_scorable"]) == set(
        designed["common_scorable"])
    ok_all &= check("共同可评分集合 = R03-R10（8 条）", ok, analysis["sets"]["common_scorable"])
    ok = summary["score_differ_on_common_count"] >= 1
    ok_all &= check("共同集合上两个制品分数存在差异", ok, summary["score_differ_on_common_count"])
    flip_ids = [c["request_id"] for c in summary["threshold_flip_cases"]]
    ok = designed["threshold_flip_request"] in flip_ids and len(flip_ids) >= 1
    ok_all &= check("固定长模型仅改阈值 0.5->0.6 出现告警翻转（R05）", ok, flip_ids)

    # 4) 选择不变式：共同集上两契约逐通道选中同一观测。
    ok = analysis["selection_invariant"]["holds"] and analysis["selection_invariant"]["changed_on_common"] == []
    ok_all &= check("缩短窗口未改变共同可评分请求的任何通道选中观测", ok,
                    analysis["selection_invariant"]["changed_on_common"])

    # 5) 真实批量回放：长成功全量、短 422 整批拒绝且无批次落库。
    br = summary["batch_replay"]
    ok = br["long_full_committed_size"] == 10
    ok_all &= check("长通道真实批量回放 200 且提交 10 行", ok, br)
    rejected = load_json(EVIDENCE / "replay-short-manifest-rejected.json")
    ok = rejected.get("error") and len(rejected.get("details", {}).get("rows", [])) == 2
    ok_all &= check("短通道同清单回放 422 且错误细节列出 2 条缺失行", ok,
                    rejected.get("error"))
    ok = br["short_full_http_status"] == 422 and br["short_full_committed_scores"] == 0 \
        and br["rejection_created_no_batch"] is True
    ok_all &= check("整批拒绝后短入口该清单最终可用评分=0 且无新批次", ok, br)
    cli_long = load_json(EVIDENCE / "cli-replay-long.json")
    cli_short = load_json(EVIDENCE / "cli-replay-short.json")
    ok = cli_long["http_status"] == 200 and cli_long["response"]["size"] == 10
    ok_all &= check("独立 CLI 进程回放长通道成功（cli-replay-long）", ok, cli_long["http_status"])
    ok = cli_short["http_status"] == 422 and len(cli_short["response"]["details"]["rows"]) == 2
    ok_all &= check("独立 CLI 进程回放短通道被整批拒绝（cli-replay-short）", ok, cli_short["http_status"])

    # 6) 诊断重算与生产批次一致。
    ok = summary["crosscheck_max_prob_diff"] < 1e-12
    ok_all &= check("诊断重算概率与真实提交批次逐行一致（<1e-12）", ok,
                    summary["crosscheck_max_prob_diff"])

    # 7) 归因算术自洽且顺序依赖性被观测到。
    attr = analysis["attribution"]
    t = attr["alert_totals"]
    ok = (t == {"L_t0": 5, "L_t1": 2, "S_t0": 6, "S_t1": 4})
    ok_all &= check("2x2 告警计数为 L(.5)=5 L(.6)=2 S(.5)=6 S(.6)=4", ok, t)
    ok = attr["net_trial_vs_baseline"] == -1
    ok_all &= check("共同集净变化 (S,.6)-(L,.5) = -1", ok, attr["net_trial_vs_baseline"])
    mf = [s["delta"] for s in attr["order_model_first"]]
    tf = [s["delta"] for s in attr["order_threshold_first"]]
    ok = mf == [1, -2] and tf == [-3, 2]
    ok_all &= check("两种顺序逐步 delta 分别为 [模型+1, 阈值-2] 与 [阈值-3, 模型+2]", ok,
                    {"model_first": mf, "threshold_first": tf})
    ok = abs(attr["shapley"]["model_window_factor"] - 1.5) < 1e-9 and \
        abs(attr["shapley"]["threshold_factor"] - -2.5) < 1e-9
    ok_all &= check("Shapley 平均归因 模型/窗口 +1.5、阈值 -2.5（合计 -1）", ok, attr["shapley"])
    ok = attr["interaction_count"] == 1 and attr["order_dependent"] is True
    ok_all &= check("存在模型×阈值交互（+1），归因受切换顺序影响", ok,
                    {"interaction": attr["interaction_count"], "order_dependent": attr["order_dependent"]})

    # 8) 复核证据水位。
    rev = summary["reviews"]
    ok = rev["long_273"]["known"] == 5 and rev["long_273"]["coverage"] == 0.5
    ok_all &= check("长批次 @273 水位已知标签 5/10", ok, rev["long_273"])
    ok = rev["long_330"]["known"] == 10 and rev["long_330"]["accuracy"] == 1.0
    ok_all &= check("长批次 @330 水位 10/10 已知且含 R05 翻标", ok, rev["long_330"])
    ok = rev["short_common_330"]["known"] == 8 and rev["short_common_330"]["confusion"]["fp"] == 1
    ok_all &= check("短共同批次 @330 复核 8 条且 R07 为 FP", ok, rev["short_common_330"])

    write_json(EVIDENCE / "checks.json", {"all_passed": ok_all, "checks": checks})
    print(f"\nverify: {'ALL CHECKS PASSED' if ok_all else 'CHECKS FAILED'} ({len(checks)} 项)")
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
