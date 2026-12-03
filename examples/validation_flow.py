"""多折前向验证计划的端到端叙事与断言（经真实 HTTP 出入口）。

被 ``examples/walkthrough.py validation`` 检查和 ``examples/validation_plan.py``
演示脚本共用。所有断言同时也是对新入口契约的核验；``emit`` 负责打印工程师
视角的身份、边界、比较与成本故事。
"""

from axial.validation_demo import scenario

from .lifecycle import detail


def sid(value, length=12):
    return value[-length:] if isinstance(value, str) else value


def table(headers, rows):
    lines = ["  " + " | ".join(headers)]
    for row in rows:
        lines.append("  " + " | ".join("—" if cell is None else str(cell) for cell in row))
    return "\n".join(lines)


def class_text(counts):
    # 经 JSON 往返后计数对象的键是 "0"/"1"，直接取值即可。
    return f"0:{counts.get('0', counts.get(0, 0))} / 1:{counts.get('1', counts.get(1, 0))}"


def run_validation_story(call, emit=print):
    sc = scenario()
    emit("=" * 78)
    emit("轴谱 · 多折前向验证计划演示")
    emit("=" * 78)
    emit("场景：同一批设备日志跨班次反复出现；spindle-1/2/3 为演示三台主轴，")
    emit("新增采样量明显偏大的 spindle-4（56 个刻度 × 3 通道）作为贯穿全计划的")
    emit("预留设备，用于独立设备泛化检验。")

    signals = call("/api/signals", {"signals": sc["signals"]})
    tags = call("/api/labels", {"labels": sc["labels"]})
    contract = call("/api/contracts", sc["contract"])
    emit(f"\n[1] 录入日志：信号 {signals['inserted']} 条、标签修订 {tags['inserted']} 条；"
         f"契约 {sid(contract['id'])}（通道顺序参与身份）")

    payload = {**sc["plan"], "contract": contract["id"]}
    plan = call("/api/validation-plans", payload)
    repeated = call("/api/validation-plans", payload)
    assert repeated["id"] == plan["id"], "重复提交同一计划必须得到同一计划身份"
    emit(f"\n[2] 建立验证计划 {sid(plan['id'], 16)}（{len(plan['folds'])} 折，"
         f"预留设备 {plan['reserved']}）")
    emit("    重复提交同一计划 → 计划身份与各折数据集身份完全不变（内容寻址 + 幂等封存）")

    folds = {fold["key"]: fold for fold in plan["folds"]}
    assert [fold["status"] for fold in plan["folds"]] == ["single_class", "ready", "ready"]
    assert folds["f1"]["train_classes"] == [0]
    emit(table(
        ["折", "状态", "训练截止", "标签截止", "验证区间", "训练(类计数)", "验证", "排除"],
        [[f["key"], f["status_label"], f["train_cutoff"], f["label_cutoff"],
          f"[{f['validation']['start']},{f['validation']['end']})",
          class_text(f["train_class_counts"]),
          f["counts"]["holdout"], f["counts"]["excluded"]]
         for f in plan["folds"]]))
    emit("    f1 过滤后训练区只剩负类（single_class）；f2/f3 两类齐全、验证样本充足。")

    def ledger_entry(fold, asset, tick):
        return next(item for item in fold["ledger"]
                    if item["asset"] == asset and item["tick"] == tick)

    special = sc["special_label"]
    e1 = ledger_entry(folds["f1"], special["asset"], special["tick"])
    e2 = ledger_entry(folds["f2"], special["asset"], special["tick"])
    e3 = ledger_entry(folds["f3"], special["asset"], special["tick"])
    assert e1["label"] is None and e1["reason"] == "label_not_visible"
    assert e2["included"] and e2["label"]["id"] == special["id"] and e2["label"]["value"] == 1
    assert e3["label"]["id"] == special["id"]
    emit(f"\n[3] 同一条标签 {special['id']}（{special['asset']}@{special['tick']}，"
         f"到达 {special['available']}，正类）：")
    emit(f"    f1 标签截止 200：不可见 → 台账原因 label_not_visible，样本排除；")
    emit(f"    f2 标签截止 240：可见且纳入训练 → f1 缺失的正类在 f2 恢复；f3 同样可见。")

    isolated = [e for e in folds["f1"]["ledger"] if e["reason"] == "reserved_device_isolated"]
    v1 = [e for e in folds["f1"]["ledger"] if e["target"] == "validation"]
    assert len(isolated) == 13 and all(e["asset"] == sc["reserved_asset"] for e in isolated)
    assert len(v1) == 10 and all(e["reserved"] and 120 <= e["tick"] < 180 for e in v1)
    assert any(e["reserved"] and e["in_train_window"] for e in folds["f1"]["ledger"])
    emit(f"\n[4] 预留设备隔离（以 f1 为例）：spindle-4 在训练时间窗 tick<100 内有 "
         f"{len(isolated)} 条样本，数据完整但仍以 reserved_device_isolated 排除出训练；")
    emit(f"    同一设备在验证区间 [120,180) 的 {len(v1)} 条样本构成 f1 留出；"
         f"另有 {folds['f1']['counts']['reasons'].get('reserved_outside_validation_interval', 0)} 条"
         f"落在两区间之外并记录原因。设备贯穿全计划隔离，且其日志同时横跨训练/验证区间。")

    # 输入边界拒绝路径
    call("/api/validation-plans",
         {**payload, "folds": [payload["folds"][0], payload["folds"][0]]}, expected=422)
    bad_interval = {**payload, "folds": [{**payload["folds"][0],
                                          "validation": {"start": 180, "end": 120}}]}
    call("/api/validation-plans", bad_interval, expected=422)
    call("/api/validation-plans/compare", {"plan": "plan-does-not-exist"}, expected=404)
    call("/api/validation-plans/cost",
         {"plan": plan["id"], "fold": {"key": "x", "name": "坏区间", "train_cutoff": 1,
                                       "label_cutoff": 1, "validation": {"start": 1, "end": 1}}},
         expected=422)
    emit("\n[5] 重复折标识、倒置验证区间、未知计划等输入均被 422/404 拒绝，不落任何制品。")

    def train_fold(fold, steps=160):
        run = call("/api/train",
                   {"dataset": fold["dataset"], "steps": steps, "rate": 0.15, "threshold": 0.5})
        assert run["state"] == "ready" and run["cursor"] == 0
        run = call("/api/advance",
                   {"run": run["id"], "expected_cursor": 0, "count": steps})
        assert run["state"] == "complete" and run["cursor"] == steps and run["holdout"]
        model = call("/api/models", {"run": run["id"]})
        assert call("/api/models", {"run": run["id"]}) == model
        return run, model

    emit("\n[6] 各折冻结数据集直接交给既有训练入口（/api/train → /api/advance → /api/models）：")
    runs, models = {}, {}
    for key in ("f1", "f2", "f3"):
        run, model = train_fold(folds[key])
        runs[key], models[key] = run, model
        metrics = model["validation"]
        emit(f"    {key} {folds[key]['status_label']}：run {sid(run['id'])} → model {sid(model['id'])}；"
             f"预留验证准确率 {metrics['accuracy']}（tp={metrics['tp']} tn={metrics['tn']} "
             f"fp={metrics['fp']} fn={metrics['fn']}）；"
             f"振动列归一化 center={run['stats']['centers'][0]:.3f} scale={run['stats']['scales'][0]:.3f}")
    assert models["f1"]["validation"]["accuracy"] == 0.6
    assert models["f2"]["validation"]["accuracy"] == 1.0
    assert models["f3"]["validation"]["accuracy"] == 1.0
    assert runs["f2"]["stats"]["centers"] != runs["f3"]["stats"]["centers"]
    assert runs["f1"]["stats"]["scales"][0] < runs["f2"]["stats"]["scales"][0]
    emit("    f1 仅用单一类别拟合，归一化尺度异常小，预留设备上 4 条正类全部漏报（准确率 0.6）；")
    emit("    f2/f3 两类齐全且信号分离充分，预留设备准确率均为 1.0；两折训练行集合不同，")
    emit("    归一化 center/scale 随折变化——比较各折必须连同统计量与边界一起看。")

    compare = call("/api/validation-plans/compare", {"plan": plan["id"]})
    compared = {item["key"]: item for item in compare["folds"]}
    assert compared["f1"]["run"]["id"] == runs["f1"]["id"]
    assert compared["f2"]["model"]["id"] == models["f2"]["id"]
    overlap_map = {(item["a"], item["b"]): item["shared_train_rows"] for item in compare["overlap"]}
    assert overlap_map[("f1", "f2")] == 7 and overlap_map[("f1", "f3")] == 7
    assert overlap_map[("f2", "f3")] == 14
    emit(f"\n[7] 比较入口 POST /api/validation-plans/compare：汇总每折状态、归一化统计、")
    emit(f"    运行游标/模型与预留指标，并给出跨折训练样本键重叠：f1∩f2=7、f1∩f3=7、f2∩f3=14。")

    cost = call("/api/validation-plans/cost",
                {"plan": plan["id"], "fold": sc["candidate"]["fold"],
                 "steps": sc["candidate"]["steps"]})
    overlap_cost = {item["key"]: item["shared_train_rows"] for item in cost["overlap"]}
    assert overlap_cost == {"f1": 7, "f2": 14, "f3": 20}
    assert cost["counts"]["train"] == 22 and cost["counts"]["holdout"] == 10
    assert set(cost["rerun"]["unchanged_fold_datasets"]) == {f["dataset"] for f in plan["folds"]}
    replacement = call("/api/validation-plans/cost",
                       {"plan": plan["id"],
                        "fold": {**sc["candidate"]["fold"], "key": "f1", "train_cutoff": 110},
                        "steps": 160})
    assert replacement["rerun"]["replaces_existing"]["identity_changed"] is True
    c = cost["cost"]
    emit(f"\n[8] 新增重叠折 f4（训练截止 240、标签截止 360、验证 [300,360)）的重跑成本估算：")
    emit(table(["已有折", "已有训练行", "与 f4 共享", "f4 训练行"],
               [[o["key"], o["existing_train_rows"], o["shared_train_rows"],
                 o["candidate_train_rows"]] for o in cost["overlap"]]))
    emit(f"    运算量（确定性特征格/更新）：物化 {c['materialize_feature_cells']} + 拟合 "
         f"{c['fit_feature_cells']} + {c['planned_updates']} 次更新×{c['channels']} 列="
         f"{c['gradient_feature_cells']} + 验证打分 {c['score_feature_cells']}，"
         f"合计 {c['total_feature_cells']} 特征格。")
    emit("    重跑范围：f4 是新内容身份，只需新冻一个 dataset、新跑一次训练；f1-f3 的数据集、")
    emit("    运行与模型按内容身份保持不变，无需重跑。若用同 key 改边界替换旧折，成本入口会")
    emit("    指出 dataset 身份变化、该折运行必须重跑，其余折不变。")

    late = call("/api/labels", {"labels": [sc["late_revision"]]})
    assert late["inserted"] == 1
    reopened = detail(call, "plan", plan)
    assert reopened == plan
    f1_reopened = next(f for f in reopened["folds"] if f["key"] == "f1")
    d1 = call(f"/api/artifact/dataset/{f1_reopened['dataset']}")
    row70 = next(r for r in d1["rows"] if r["asset"] == sc["flip_target"]["asset"]
                 and r["tick"] == sc["flip_target"]["tick"])
    assert row70["label"]["id"] == sc["flip_target"]["original_id"] and row70["label"]["value"] == 0
    assert call("/api/validation-plans", payload)["id"] == plan["id"]
    emit(f"\n[9] 后来加入迟到修订 {sc['late_revision']['id']}（{sc['flip_target']['asset']}@"
         f"{sc['flip_target']['tick']}，available=320，0→1 翻转）：")
    emit("    重新打开已冻结计划 → 计划 id、f1-f3 数据集 id 与逐行标签证据全部不变；")
    emit("    该翻转晚于 f1/f2/f3 的标签截止（200/240/300），旧折边界不受影响；")
    emit("    此刻重复提交原计划仍得到同一身份（迟到修订对这些截止不可见）。")

    ext_payload = {**sc["plan_extended"], "contract": contract["id"]}
    plan_b = call("/api/validation-plans", ext_payload)
    assert plan_b["id"] != plan["id"]
    fb = {fold["key"]: fold for fold in plan_b["folds"]}
    for key in ("f1", "f2", "f3"):
        assert fb[key]["dataset"] == folds[key]["dataset"]
    f4 = fb["f4"]
    d4 = call(f"/api/artifact/dataset/{f4['dataset']}")
    row70_4 = next(r for r in d4["rows"] if r["asset"] == sc["flip_target"]["asset"]
                   and r["tick"] == sc["flip_target"]["tick"])
    assert row70_4["label"]["id"] == sc["flip_target"]["revision_id"]
    assert row70_4["label"]["value"] == 1
    v4 = [r for r in d4["rows"] if r["partition"] == "holdout" and r["usable"]]
    assert len(v4) == 10 and {r["asset"] for r in v4} == {sc["reserved_asset"]}
    assert [r["tick"] for r in v4] == list(range(300, 360, 6))
    r4, m4 = train_fold(f4)
    assert m4["validation"]["accuracy"] == 1.0
    compare_b = call("/api/validation-plans/compare", {"plan": plan_b["id"]})
    cm_b = {item["key"]: item for item in compare_b["folds"]}
    assert cm_b["f1"]["run"]["id"] == runs["f1"]["id"]
    assert cm_b["f2"]["run"]["id"] == runs["f2"]["id"]
    assert cm_b["f3"]["run"]["id"] == runs["f3"]["id"]
    assert cm_b["f4"]["model"]["id"] == m4["id"]
    catalog = call("/api/catalog")
    assert [item["fold_count"] for item in catalog["plan"]] == [4, 3]
    demo_bundle = call("/api/validation-demo")
    assert len(demo_bundle["signals"]) == len(sc["signals"])
    emit(f"\n[10] 提交含 f4 的扩展计划 {sid(plan_b['id'], 16)}（新计划身份）：")
    emit(f"     f1-f3 引用的数据集身份与原计划逐一致（{sid(folds['f1']['dataset'])} 等），"
         f"f4 是新数据集 {sid(f4['dataset'])}；")
    emit(f"     f4 标签截止 360 已见到翻转修订（{sc['flip_target']['revision_id']}=1），"
         f"其验证区为 spindle-4 在 [300,360) 的 10 条样本，训练后预留准确率 1.0；")
    emit("     扩展计划的比较入口直接复用 f1-f3 既有 run/model——新增重叠折的真实重跑")
    emit("     成本只有 f4 一次训练，与 [8] 的估算一致。目录中两个计划分别显示 4 折与 3 折。")

    report = {"plan": plan["id"], "plan_extended": plan_b["id"],
              "fold_datasets": {k: folds[k]["dataset"] for k in folds},
              "f4_dataset": f4["dataset"],
              "models": {k: models[k]["id"] for k in models},
              "f4_model": m4["id"], "cost": cost["cost"]}
    emit("\n结论：验证计划入口把“一次清单 + 预留设备 + 多折边界”编译为可训练的冻结")
    emit("数据集与可追查台账；工程师用 compare 横向比较各折统计与预留指标，用 cost")
    emit("在提交前估算重叠新折的运算量与重跑范围；所有身份与边界都可经制品详情追溯。")
    return report
