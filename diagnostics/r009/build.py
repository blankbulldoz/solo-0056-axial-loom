#!/usr/bin/env python3
"""R009 复现第一步：从零构建诊断数据库并完成全部线上登记动作。

通过 examples.connection.endpoint 启动真实 AxialServer（真实 HTTP socket +
axial.httpd.Handler -> axial.api.act 事务派发），与官方 walkthrough 同一入口栈。
产出：
  work/r009.sqlite3                 诊断数据库（.gitignore 忽略 sqlite 文件，可由本脚本重建）
  work/state.json                   两个契约/数据集/运行/制品/发布代的编号
  evidence/setup-log.json           每一步关键响应（含训练游标、留出指标、发布代）
"""
from __future__ import annotations

import shutil
import sys

from lib_r009 import (ANCHORS_PATH, DB_PATH, EVIDENCE, EXPERIMENT_PATH, REPO_ROOT,
                      WORK, load_json, write_json)

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from examples.connection import endpoint  # noqa: E402


def main() -> int:
    experiment = load_json(EXPERIMENT_PATH)
    anchors = load_json(ANCHORS_PATH)

    # 每次构建都是干净复现：删除旧库及其 sidecar。
    for suffix in ("", "-wal", "-shm", "-journal"):
        path = WORK / f"r009.sqlite3{suffix}"
        if path.exists():
            path.unlink()

    log: dict = {"steps": []}

    def record(stage: str, response):
        log["steps"].append({"stage": stage, "response": response})
        print(f"[build] {stage}: id={response.get('id', '') if isinstance(response, dict) else ''}")

    with endpoint(str(DB_PATH)) as call:
        # 1) 演示主轴数据（直接取与 GET /api/demo-inputs 同一函数的结果，保证来源可溯）。
        seed = call("/api/demo-inputs")
        record("demo-inputs", {"signal_count": len(seed["signals"]),
                               "label_count": len(seed["labels"]),
                               "sample_count": len(seed["samples"]),
                               "split": seed["split"], "label_cutoff": seed["label_cutoff"],
                               "contract": seed["contract"]})

        # 2) 导入演示观测与标签。
        record("ingest-demo-signals", call("/api/signals", {"signals": seed["signals"]}))
        record("ingest-demo-labels", call("/api/labels", {"labels": seed["labels"]}))

        # 3) 追加 R009 锚定信号与标签。
        record("ingest-anchor-signals",
               call("/api/signals", {"signals": anchors["anchor_signals"]}))
        record("ingest-anchor-labels",
               call("/api/labels", {"labels": anchors["anchor_labels"]}))

        # 4) 登记两个“仅 vibration 窗口长度不同”的契约（投影为接口字段形状）。
        def contract_payload(spec):
            return {"name": spec["name"], "channels": spec["channels"]}

        contract_long = call("/api/contracts", contract_payload(experiment["contracts"]["long"]))
        contract_short = call("/api/contracts", contract_payload(experiment["contracts"]["short"]))
        record("contract-long", contract_long)
        record("contract-short", contract_short)

        # 5) 同一份冻结样本清单 = 18 条演示样本 + 3 条锚定训练样本；同 split / 标签水位。
        freeze_samples = [{"asset": item["asset"], "tick": item["tick"]}
                          for item in seed["samples"]]
        freeze_samples.extend(anchors["extra_training_samples"])
        freeze_body = {
            "split": experiment["base_data"]["freeze_split"],
            "label_cutoff": experiment["base_data"]["freeze_label_cutoff"],
            "samples": freeze_samples,
        }

        state = {"contracts": {"long": contract_long["id"], "short": contract_short["id"]},
                 "artifacts": {}, "lanes": {}}

        for key, contract in (("long", contract_long), ("short", contract_short)):
            dataset = call("/api/datasets", {
                **freeze_body,
                "name": f"r009-dataset-{key}",
                "contract": contract["id"],
            })
            record(f"dataset-{key}", {"id": dataset["id"], "counts": dataset["counts"],
                                      "contract": dataset["contract"]})
            run = call("/api/train", {
                "dataset": dataset["id"],
                "steps": experiment["training"]["steps"],
                "rate": experiment["training"]["rate"],
                "threshold": experiment["training"]["threshold"],
            })
            run = call("/api/advance", {
                "run": run["id"],
                "expected_cursor": 0,
                "count": experiment["training"]["steps"],
            })
            assert run["state"] == "complete" and run["cursor"] == experiment["training"]["steps"], run
            record(f"run-{key}", {"id": run["id"], "state": run["state"], "cursor": run["cursor"],
                                  "weights": run["weights"], "bias": run["bias"],
                                  "stats": run["stats"], "holdout_metrics": run["holdout"]["metrics"]})
            model = call("/api/models", {"run": run["id"]})
            record(f"model-{key}", model)
            state["artifacts"][key] = {"dataset": dataset["id"], "run": run["id"], "model": model["id"],
                                       "threshold": model["threshold"],
                                       "validation": model["validation"]}

            lane = experiment["lanes"][key]
            release = call("/api/publish", {
                "lane": lane,
                "model": model["id"],
                "expected": experiment["lanes"]["publish_expected_epoch"],
            })
            record(f"publish-{key}->{lane}", release)
            state["lanes"][key] = {"lane": lane, "epoch": release["epoch"],
                                   "model": release["model"], "release_id": f"{lane}#{release['epoch']}"}

        catalog = call("/api/catalog")
        record("catalog-after-publish", {"lanes": catalog["lanes"],
                                         "models": [item["id"] for item in catalog["model"]]})

    write_json(EVIDENCE / "setup-log.json", log)
    write_json(WORK / "state.json", state)
    print("[build] 完成。state:", json_dumps(state))
    return 0


def json_dumps(payload) -> str:
    import json
    return json.dumps(payload, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    raise SystemExit(main())
