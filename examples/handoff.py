"""两机制品交接端到端核验（经真实 HTTP 出入口，两个独立 SQLite 工作站）。

运行：

    python3 -m examples.handoff                # 临时目录，跑完即清
    python3 -m examples.handoff --workdir DIR  # 保留两端数据库、交接包与证据报告

脚本完整演练任务要求的序列：

1. 训练机走通演示训练并登记/发布演示模型，回放同一批观测留存基准评分；
2. 现场工作站独立入库同一批观测，登记“同名但通道顺序相反”的契约，
   其现行模型绑定反序契约并已有早期评分；
3. 训练机导出只含模型/契约/验证摘要的交接包（样本、标签、数据库不出机）；
4. 工作站登记带外信任锚，导入合格包得到“已核验来源候选”，重复导入结果一致；
5. 只抬高验证准确率的篡改包（原封不动 / 重新封成自洽新包）都只能登记为
   “来源未核验候选”，现有 /api/publish 一律拦截，且不能沿用原制品核验；
6. 合格候选走现有发布入口与预期代校验成为生产通道新代；
7. 两端用同一批观测回放，逐项核对向量顺序、引用观测、归一化、概率与阈值决定，
   并与工作站反序契约上的早先评分对照（顺序相反、概率一致）；
8. 契约内容与引用不一致的包导入失败并留下拒绝记录；随后再导有效包，
   确认现行代、新旧批次、契约与来源谱系全部仍可查。
"""

import argparse
import copy
import hmac
import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from axial.wire import encode, identity

from .connection import endpoint
from .lifecycle import freeze, infer, model, publish
from axial.demo_data import inputs


def step(text):
    print(f"交接核验 · {text}", flush=True)


def check(condition, message):
    if not condition:
        raise AssertionError(f"核验失败：{message}")
    print(f"  ✓ {message}", flush=True)


# ---------------------------------------------------------------- 伪造包构造

def inflate_package(package, accuracy, *, reseal, secret="attacker-secret-key-0123456789",
                    key_id="sk-forged-0001", source_id="training-room"):
    """构造“只改高验证准确率”的包。

    reseal=False：只改模型里的准确率，保留原编号、原包号与原签名（最小篡改）。
    reseal=True：把篡改内容重新封成内容自洽的新包（重算模型/包身份，
    用攻击者自己的密钥签名），模拟重新封装的新包。
    """
    forged = copy.deepcopy(package)
    model_part = forged["parts"]["model"]
    model_part["validation"]["accuracy"] = accuracy
    if reseal:
        summary = forged["parts"]["validation_summary"]
        summary["metrics"]["accuracy"] = accuracy
        model_part["id"] = identity("model", {k: v for k, v in model_part.items() if k != "id"})
        summary["model_id"] = model_part["id"]
        forged["source"]["key_id"] = key_id
        forged["source"]["source_id"] = source_id
        forged.pop("attestation", None)
        body = {k: v for k, v in forged.items() if k != "package_id"}
        forged["package_id"] = f"handoff-{sha256(encode(body).encode()).hexdigest()}"
        signed = {**body, "package_id": forged["package_id"]}
        signature = hmac.new(secret.encode(), encode(signed).encode(), sha256).hexdigest()
        forged["attestation"] = {"alg": "hmac-sha256", "key_id": key_id, "signature": signature}
    return forged


def corrupt_contract_package(package):
    """契约内容被改动但编号与模型引用仍指向原契约 -> 内容与引用不一致。"""
    bad = copy.deepcopy(package)
    bad["parts"]["contract"]["channels"][0]["window"] = 9
    return bad


# ---------------------------------------------------------------- 回放核对

def evidence_tuples(row):
    return [(item["channel"], item["id"], item["observed"], item["available"], item["value"])
            for item in row["evidence"]]


def compare_replay(train_rows, station_rows):
    check(len(train_rows) == len(station_rows) == 4, "两端回放均为同一批 4 条观测")
    for index, (left, right) in enumerate(zip(train_rows, station_rows)):
        check((left["asset"], left["tick"]) == (right["asset"], right["tick"]),
              f"第 {index} 行设备与刻度一致：{left['asset']}@{left['tick']}")
        check(left["vector"] == right["vector"],
              f"第 {index} 行向量按训练契约顺序逐值一致：{left['vector']}")
        check(evidence_tuples(left) == evidence_tuples(right),
              f"第 {index} 行引用的观测编号/时间/数值完全一致："
              f"{[e[1] for e in evidence_tuples(right)]}")
        check(left["encoded"] == right["encoded"], f"第 {index} 行归一化值一致")
        check(left["margin"] == right["margin"] and left["probability"] == right["probability"],
              f"第 {index} 行线性分值与概率一致：p={right['probability']:.12f}")
        check(left["decision"] == right["decision"], f"第 {index} 行阈值决定一致：{right['decision']}")
    check([row["decision"] for row in station_rows] == [0, 1, 0, 1],
          "阈值 0.5 下四条决定为 [0,1,0,1]，与既有演示工作流相同")


def compare_order_with_old(new_rows, old_rows):
    forward_order = ["vibration", "temperature", "rpm"]
    reverse_order = ["rpm", "temperature", "vibration"]
    for index, (new, old) in enumerate(zip(new_rows, old_rows)):
        check([e["channel"] for e in new["evidence"]] == forward_order,
              f"新导入模型第 {index} 行证据按训练契约正序 {forward_order}")
        check([e["channel"] for e in old["evidence"]] == reverse_order,
              f"工作站现行反序契约第 {index} 行证据顺序为 {reverse_order}")
        check(old["vector"] == list(reversed(new["vector"])),
              f"第 {index} 行反序契约向量恰为正序向量的逆序：{old['vector']}")
        check(old["probability"] == new["probability"] and old["decision"] == new["decision"],
              f"第 {index} 行通道换序后概率与阈值决定不变：p={new['probability']:.6f}")


# ---------------------------------------------------------------- 主场景

def run_scenario(workdir=None):
    if workdir is None:
        temp = TemporaryDirectory(prefix="axial-handoff-")
        base = Path(temp.name)
    else:
        temp = None
        base = Path(workdir)
        base.mkdir(parents=True, exist_ok=True)
    package_dir = base / "packages"
    package_dir.mkdir(exist_ok=True)
    report = {"steps": []}

    def record(name, payload):
        report["steps"].append({"step": name, "result": payload})

    try:
        train_db = base / "train-machine.sqlite3"
        station_db = base / "field-station.sqlite3"
        seed = inputs()

        with endpoint(train_db) as train, endpoint(station_db) as station:
            # ---- 1. 训练机：完整演示流程并发布基准模型 ---------------------
            step("训练机导入演示观测、登记正序契约并训练登记演示模型")
            train("/api/signals", {"signals": seed["signals"]})
            train("/api/labels", {"labels": seed["labels"]})
            c_forward = train("/api/contracts", seed["contract"])
            dataset, dataset_body = freeze(train, seed, c_forward)
            good = model(train, dataset)
            check(good["validation"]["accuracy"] == 1.0, "训练机演示模型留出准确率 100%")
            check(good["contract"] == c_forward["id"], "演示模型绑定训练机正序契约")
            train_release = publish(train, good, 0)
            check(train_release["epoch"] == 1 and train_release["model"] == good["id"],
                  "训练机生产通道 line 第 1 代指向演示模型")
            train_batch = infer(train, seed, expected=1)
            train_rows = train_batch["rows"]
            record("train_baseline", {"model": good["id"], "contract": c_forward["id"],
                                      "batch": train_batch["id"],
                                      "decisions": [r["decision"] for r in train_rows]})

            # 弱阈值模型：准确率不足通道下限，作为“只改高准确率”攻击的原始包基底
            weak = model(train, dataset, threshold=0.999)
            check(weak["validation"]["accuracy"] < 0.75,
                  f"弱阈值模型留出准确率 {weak['validation']['accuracy']:.3f} 低于 line 下限 0.75")

            # ---- 2. 工作站：同一批观测 + 同名反序契约 + 现行模型与早期评分 ---
            step("现场工作站独立入库同一批观测，登记同名反序契约并保留现行模型")
            station("/api/signals", {"signals": seed["signals"]})
            station("/api/labels", {"labels": seed["labels"]})
            c_reverse = station("/api/contracts",
                                {**seed["contract"], "channels": seed["contract"]["channels"][::-1]})
            check(c_reverse["name"] == c_forward["name"] == "spindle-baseline",
                  "两端契约同名 spindle-baseline")
            check(c_reverse["id"] != c_forward["id"],
                  "通道顺序相反 -> 内容身份不同，工作站契约编号与训练机不同")
            rev_dataset = station("/api/datasets",
                                  {**dataset_body, "name": "demo-fold-reverse",
                                   "contract": c_reverse["id"]})
            reverse_model = model(station, rev_dataset)
            check(reverse_model["validation"]["accuracy"] == 1.0,
                  "反序契约上等价训练的现行模型同样达到 100%")
            station_release_1 = publish(station, reverse_model, 0)
            check(station_release_1["epoch"] == 1 and station_release_1["model"] == reverse_model["id"],
                  "工作站 line 现行第 1 代使用同名反序契约模型")
            old_batch = infer(station, seed, expected=1)
            old_rows = old_batch["rows"]
            check(old_batch["contract"] == c_reverse["id"],
                  "工作站早期评分批次绑定反序契约与第 1 代")
            record("station_existing", {"reverse_contract": c_reverse["id"],
                                        "current_model": reverse_model["id"],
                                        "old_batch": old_batch["id"],
                                        "decisions": [r["decision"] for r in old_rows]})

            # ---- 3. 训练机导出交接包 ---------------------------------------
            step("训练机导出交接包（模型 + 契约 + 验证摘要），落盘为交接文件")
            exported_good = train("/api/handoff/export", {"model": good["id"],
                                                          "source_id": "training-room"})
            pkg_good = exported_good["package"]
            exported_weak = train("/api/handoff/export", {"model": weak["id"],
                                                          "source_id": "training-room"})
            pkg_weak = exported_weak["package"]
            (package_dir / "good-package.json").write_text(
                json.dumps(pkg_good, ensure_ascii=False, indent=2), encoding="utf-8")
            (package_dir / "weak-package.json").write_text(
                json.dumps(pkg_weak, ensure_ascii=False, indent=2), encoding="utf-8")
            check(pkg_good["format"] == "axial-handoff-package/1", "交接包格式标识正确")
            check(set(pkg_good["parts"]) == {"contract", "model", "validation_summary"},
                  "包内恰为模型、输入契约、验证摘要三部分")
            package_text = json.dumps(pkg_good, ensure_ascii=False)
            # 契约名 spindle-baseline 属于输入契约本身，允许交接；这里只查样本级记录痕迹。
            for leaked in ("spindle-1", "spindle-2", "spindle-3", "r14-vibration",
                           "r0-temperature", "tag-14-recheck", "late-tilt", "revision-b",
                           '"rows"'):
                check(leaked not in package_text, f"交接包不含离站禁止的样本级记录：{leaked!r}")
            check(pkg_good["parts"]["model"]["run"] == good["run"]
                  and pkg_good["source"]["origin"]["dataset_id"] == good["dataset"],
                  "包内保留原训练运行/数据集的编号引用（仅引用，不含明细）")
            check(exported_good["trust_anchor"]["source_id"] == "training-room"
                  and len(exported_good["trust_anchor"]["secret"]) >= 32,
                  "导出同时给出带外信任锚材料")

            # ---- 4. 工作站登记信任锚并导入真实弱包/合格包 -----------------
            step("工作站登记训练来源信任锚，导入真实交接包登记候选")
            trust = station("/api/handoff/trust", exported_good["trust_anchor"])
            check(trust["trusted"] is True, "信任锚登记成功")
            trust_again = station("/api/handoff/trust", exported_good["trust_anchor"])
            check(trust_again.get("idempotent") is True, "同一信任锚重复登记幂等")
            conflict = {**exported_good["trust_anchor"], "secret": "x" * 48}
            station("/api/handoff/trust", conflict, expected=409)
            check(True, "同来源同密钥编号换秘密被 409 拒绝")

            weak_import = station("/api/handoff/import", pkg_weak)
            check(weak_import["source_verified"] is True and weak_import["outcome"] == "accepted",
                  "真实弱模型包登记为“来源已核验”候选")
            check(weak_import["model_id"] == weak["id"], "弱模型候选身份与训练机制品一致")
            # 已核验但准确率不足：现有发布入口的准确率闸门仍然生效
            weak_publish = station("/api/publish",
                                   {"lane": "line", "model": weak["id"], "expected": 1},
                                   expected=422)
            check(weak_publish["details"]["accuracy"] < 0.75,
                  "已核验的不合格候选仍被现有通道准确率下限拦截（422）")

            good_import_1 = station("/api/handoff/import", pkg_good)
            check(good_import_1["source_verified"] is True and good_import_1["integrity_ok"] is True,
                  "合格演示包通过全部内容与签名核验，成为已核验来源候选")
            check(good_import_1["model_id"] == good["id"]
                  and good_import_1["contract_id"] == c_forward["id"],
                  "导入候选沿用训练机内容身份（模型与正序契约编号一致）")
            check(good_import_1["publish"]["line"]["publishable"] is True,
                  "候选在 line 通道满足“已核验 + 准确率 100%”的可发布条件")

            # ---- 5. 篡改准确率攻击：原封篡改与重封自洽新包 ------------------
            step("构造只抬高验证准确率的篡改包并验证发布拦截")
            forged_raw = inflate_package(pkg_weak, 0.98, reseal=False)
            (package_dir / "forged-inflated-raw.json").write_text(
                json.dumps(forged_raw, ensure_ascii=False, indent=2), encoding="utf-8")
            raw_import = station("/api/handoff/import", forged_raw)
            check(raw_import["outcome"] == "accepted" and raw_import["source_verified"] is False,
                  "最小篡改包仍可登记为候选，但来源核验不通过")
            check(raw_import["checks"]["model_identity"] is False
                  and raw_import["checks"]["summary_binding"] is False
                  and raw_import["checks"]["signature"] is False,
                  "原封篡改导致模型身份/摘要绑定/签名逐项失配")
            forged_model_id = raw_import["model_id"]
            check(forged_model_id != weak["id"], "篡改内容按实际内容获得新身份，未挂在原制品编号下")
            raw_blocked = station("/api/publish",
                                 {"lane": "line", "model": forged_model_id, "expected": 1},
                                 expected=409)
            check(raw_blocked["details"]["source_verified"] is False,
                  "篡改准确率候选走现有发布入口被来源核验闸门拦截（409）")

            forged_resealed = inflate_package(pkg_weak, 0.98, reseal=True)
            (package_dir / "forged-inflated-resealed.json").write_text(
                json.dumps(forged_resealed, ensure_ascii=False, indent=2), encoding="utf-8")
            reseal_import = station("/api/handoff/import", forged_resealed)
            check(reseal_import["outcome"] == "accepted", "重新封装的自洽新包可登记候选")
            check(reseal_import["integrity_ok"] is True
                  and all(reseal_import["checks"][k] for k in
                          ("format", "envelope_id", "contract_identity", "model_identity",
                           "contract_reference", "summary_binding")),
                  "重封包内部全部内容身份与引用自洽")
            check(reseal_import["source_verified"] is False
                  and reseal_import["checks"]["trust_anchor"] is False
                  and reseal_import["checks"]["signature"] is False,
                  "重封包使用未登记密钥，签名/信任锚核验失败")
            check(reseal_import["package_id"] != pkg_weak["package_id"]
                  and reseal_import["model_id"] != weak["id"],
                  "重封包是全新包号与新模型身份")
            reseal_blocked = station("/api/publish",
                                    {"lane": "line", "model": reseal_import["model_id"], "expected": 1},
                                    expected=409)
            check(reseal_blocked["error"].find("来源") >= 0,
                  "自洽重封包同样被现有发布入口拦截，不能沿用原制品的来源核验")
            # 原弱模型候选的核验状态不受伪造包影响
            weak_candidate = station(f"/api/handoff/candidate/{weak['id']}")
            check(weak_candidate["candidate"]["source_verified"] == 1,
                  "原真实弱模型候选仍保持已核验状态，伪造包没有污染或继承其核验")
            forged_candidate = station(f"/api/handoff/candidate/{forged_model_id}")
            check(forged_candidate["candidate"]["source_verified"] == 0
                  and len(forged_candidate["imports"]) >= 2,
                  "伪造候选详情显示未核验及全部导入尝试，可复查")
            record("forgery", {"raw_candidate": forged_model_id,
                               "resealed_package": reseal_import["package_id"],
                               "blocked_status": 409})

            # ---- 6. 重复导入同一合格制品：同一结果 ---------------------------
            step("重复导入同一交接制品，核对可复查的同一结果")
            good_import_2 = station("/api/handoff/import", pkg_good)
            check(good_import_2["duplicate"] is True and good_import_2["import_count"] == 2,
                  "第二次导入识别为同一制品，候选导入计数为 2")
            for key in ("package_id", "model_id", "contract_id", "source_id",
                        "source_verified", "integrity_ok", "checks", "publish"):
                check(good_import_1[key] == good_import_2[key],
                      f"重复导入的 {key} 与首次完全相同")
            imports_journal = station("/api/handoff/imports")
            good_attempts = [item for item in imports_journal
                            if item["package_id"] == pkg_good["package_id"]]
            check(len(good_attempts) >= 2 and all(item["outcome"] == "accepted" for item in good_attempts),
                  "导入日志保留同一包的多次接受记录，结果可复查")

            # ---- 7. 合格候选走现有发布入口与代校验 ---------------------------
            step("合格候选经现有 /api/publish 发布，并核对预期代校验")
            station("/api/publish", {"lane": "line", "model": good["id"], "expected": 0}, expected=409)
            check(True, "过期预期代 0 被 409 拒绝并返回当前代 1")
            new_release = station("/api/publish",
                                  {"lane": "line", "model": good["id"], "expected": 1})
            check(new_release["epoch"] == 2 and new_release["model"] == good["id"],
                  "合格候选发布为工作站 line 第 2 代（沿用现有发布入口与通道计代）")
            stale = station("/api/publish",
                            {"lane": "line", "model": good["id"], "expected": 1}, expected=409)
            check(stale["details"]["epoch"] == 2, "发布后用旧预期代 1 被 409 拦截")
            repeat = station("/api/publish",
                             {"lane": "line", "model": good["id"], "expected": 2}, expected=409)
            check(repeat["error"].find("已经生效") >= 0, "同一模型重复设置被拒绝")

            # ---- 8. 双端同一批观测回放核对 ---------------------------------
            step("工作站用导入模型对同一批观测回放，与训练机基准逐项核对")
            station_batch = infer(station, seed, expected=2)
            station_rows = station_batch["rows"]
            check(station_batch["release"]["epoch"] == 2 and station_batch["release"]["model"] == good["id"],
                  "工作站新批次绑定第 2 代导入模型")
            compare_replay(train_rows, station_rows)
            compare_order_with_old(station_rows, old_rows)
            record("replay", {"train_batch": train_batch["id"], "station_batch": station_batch["id"],
                              "matched_rows": 4})

            # ---- 9. 契约内容与引用不一致的坏包：失败留痕 --------------------
            step("导入契约内容与引用不一致的包，验证失败状态留痕")
            catalog_before_bad = station("/api/catalog")
            candidate_state_before = {
                item["model_id"]: (item["import_count"], item["source_verified"])
                for item in catalog_before_bad["handoff_candidate"]}
            bad_contract = corrupt_contract_package(pkg_good)
            (package_dir / "bad-contract-mismatch.json").write_text(
                json.dumps(bad_contract, ensure_ascii=False, indent=2), encoding="utf-8")
            bad_rejection = station("/api/handoff/import", bad_contract, expected=422)
            check(bad_rejection["details"]["checks"]["contract_identity"] is False,
                  "坏包因契约内容哈希与编号不一致被 422 拒绝，检查项可查")
            journal_after_bad = station("/api/handoff/imports")
            rejected = [item for item in journal_after_bad if item["outcome"] == "rejected"]
            check(bool(rejected), "导入日志留下 rejected 失败记录")
            bad_attempt = rejected[0]
            bad_detail = station(f"/api/handoff/import/{bad_attempt['attempt_id']}")
            check(bad_detail["outcome"] == "rejected"
                  and "契约" in (bad_detail["reason"] or "")
                  and bad_detail["checks"]["contract_identity"] is False,
                  "失败尝试详情包含原因与逐项核验结果")
            catalog_after_bad = station("/api/catalog")
            candidate_state_after = {
                item["model_id"]: (item["import_count"], item["source_verified"])
                for item in catalog_after_bad["handoff_candidate"]}
            check(candidate_state_after == candidate_state_before,
                  "坏包事务回滚且仅留拒绝日志：候选集合、计数与核验状态均未改变")
            good_candidate_after_bad = station(f"/api/handoff/candidate/{good['id']}")
            check(good_candidate_after_bad["candidate"]["source_verified"] == 1
                  and good_candidate_after_bad["candidate"]["import_count"] == 2,
                  "失败导入不影响已核验合格候选（计数仍为 2）")

            # ---- 10. 随后导入有效包，确认现行模型与早先评分仍可查 ------------
            step("失败后重新导入有效包，并全面复查现行代与历史评分")
            # 从落盘文件读回有效包，证明交接文件本身可作为交接载体
            file_package = json.loads((package_dir / "good-package.json").read_text(encoding="utf-8"))
            good_import_3 = station("/api/handoff/import", file_package)
            check(good_import_3["source_verified"] is True and good_import_3["import_count"] == 3,
                  "坏包之后导入有效包仍成功核验（同一制品第三次导入）")
            catalog_final = station("/api/catalog")
            line = next(lane for lane in catalog_final["lanes"] if lane["name"] == "line")
            check(line["current"]["epoch"] == 2 and line["current"]["model"] == good["id"],
                  "工作站生产通道现行仍是第 2 代导入演示模型")
            history_models = {row["model"] for row in line["history"]}
            check({reverse_model["id"], good["id"]} <= history_models,
                  "通道代历史同时保留反序现行模型（第 1 代）与导入模型（第 2 代）")
            old_batch_reloaded = station(f"/api/artifact/batch/{old_batch['id']}")
            check(old_batch_reloaded["release"]["epoch"] == 1
                  and old_batch_reloaded["release"]["model"] == reverse_model["id"],
                  "早先评分批次仍绑定第 1 代反序模型")
            check(old_batch_reloaded["rows"] == old_rows, "早先评分的完整行证据与概率逐字段未变")
            new_batch_reloaded = station(f"/api/artifact/batch/{station_batch['id']}")
            check(new_batch_reloaded["rows"] == station_rows, "新回放批次记录同样可复查")
            contract_reloaded = station(f"/api/artifact/contract/{c_forward['id']}")
            check([channel["name"] for channel in contract_reloaded["channels"]]
                  == ["vibration", "temperature", "rpm"],
                  "工作站可查到随包输入契约及其正序通道")
            model_reloaded = station(f"/api/artifact/model/{good['id']}")
            check(model_reloaded["run"] == good["run"] and model_reloaded["dataset"] == good["dataset"],
                  "工作站可查到模型制品及其原训练来源编号")
            lineage = station(f"/api/handoff/lineage/{good['id']}")
            check(lineage["training_lineage"]["run"]["present_at_workstation"] is False
                  and lineage["training_lineage"]["dataset"]["present_at_workstation"] is False,
                  "训练明细未随包提供时，谱系查询清楚标记本站缺失")
            check("未包含" in lineage["training_lineage"]["run"]["message"],
                  "缺失的训练运行明细给出明确查询说明")
            station(f"/api/artifact/run/{good['run']}", expected=404)
            check(True, "工作站查询训练运行明细得到 404 与清楚错误")
            train_run = train(f"/api/artifact/run/{good['run']}")
            check(train_run["id"] == good["run"] and train_run["state"] == "complete",
                  "训练机上原训练运行明细仍可查（明细留在训练机）")
            report["final"] = {
                "train_db": str(train_db), "station_db": str(station_db),
                "forward_contract": c_forward["id"], "reverse_contract": c_reverse["id"],
                "good_model": good["id"], "reverse_model": reverse_model["id"],
                "weak_model": weak["id"], "forged_candidate": forged_model_id,
                "train_batch": train_batch["id"], "station_old_batch": old_batch["id"],
                "station_new_batch": station_batch["id"],
                "station_line_epochs": [dict(row) for row in line["history"]],
                "workdir": str(base),
            }

        report_path = base / "handoff-report.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        step(f"全部交接核验通过；证据报告：{report_path}")
        return report
    finally:
        if temp is not None:
            temp.cleanup()


def main(argv=None):
    parser = argparse.ArgumentParser(description="两机模型制品交接端到端核验")
    parser.add_argument("--workdir", default=None, help="保留两端数据库与交接包的目录")
    args = parser.parse_args(argv)
    run_scenario(args.workdir)


if __name__ == "__main__":
    main()
