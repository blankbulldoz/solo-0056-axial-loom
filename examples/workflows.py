from .lifecycle import advance, begin, compare, detail, freeze, infer, model, paired_setup, publish, replay, setup, train_model


def ingest(call):
    seed, _ = setup(call)
    target = seed["signals"][0]
    assert call("/api/signals", {"signals": [target]})["inserted"] == 0
    new = {**target, "id": "must-not-commit"}
    call("/api/signals", {"signals": [new, {**target, "value": 0}]}, expected=409)
    assert call("/api/signals", {"signals": [new]})["inserted"] == 1
    label = seed["labels"][0]
    call("/api/labels", {"labels": [{**label, "value": 1}]}, expected=409)
    print("录入：相同观测可重送；冲突拒绝全部未提交项")


def contract(call):
    seed, existing = setup(call)
    payload = seed["contract"]
    assert call("/api/contracts", payload) == existing
    call("/api/contracts", {**payload, "channels": [payload["channels"][0]] * 2}, expected=422)
    assert call("/api/contracts", {**payload, "channels": payload["channels"][::-1]})["id"] != existing["id"]
    print("契约：同内容同身份，顺序不同产生不同编码契约")


def probe(call):
    seed, encoding = setup(call)
    request = {"contract": encoding["id"], "sample": seed["samples"][0]}
    now = call("/api/probe", request)
    assert now["evidence"][0]["id"] == "revision-b"
    before = call("/api/probe", {**request, "sample": {**request["sample"], "knowledge": 19}})
    assert before["evidence"][0]["id"] == "r0-vibration"
    missing = call("/api/probe", {**request, "sample": {**request["sample"], "knowledge": 18}})
    assert missing["vector"] is None and len(missing["missing"]) == 3
    print("取数：20 用 revision-b，19 用原信号，18 缺全部通道")


def snapshot(call):
    seed, encoding = setup(call)
    fixed, request = freeze(call, seed, encoding)
    updated = call("/api/datasets", {**request, "label_cutoff": 204})
    assert fixed["counts"] == {"train": 11, "holdout": 7, "evaluation": 0, "excluded": 0}
    assert fixed["rows"][14]["label"]["value"] == 0 and updated["rows"][14]["label"]["value"] == 1
    assert detail(call, "dataset", fixed) == fixed
    call("/api/datasets", {**request, "label_cutoff": 22}, expected=422)
    print("冻结：11 条训练，7 条留出；更新后的标签水位带来新快照")


def start(call):
    seed, encoding = setup(call)
    dataset, _ = freeze(call, seed, encoding)
    run = begin(call, dataset)
    assert run["cursor"] == 0 and run["state"] == "ready"
    assert run["stats"]["centers"][2] == 1400 and run["stats"]["scales"][2] == 1
    call("/api/models", {"run": run["id"]}, expected=409)
    print("训练计划：常量转速列尺度为 1，待训练计划不能登记为模型")


def resume(database, endpoint):
    with endpoint(database) as call:
        seed, encoding = setup(call)
        dataset, _ = freeze(call, seed, encoding)
        initial = begin(call, dataset)
        partial = advance(call, initial, 31)
        call("/api/advance", {"run": initial["id"], "expected_cursor": 0, "count": 31}, expected=409)
        assert partial["state"] == "training" and partial["holdout"] is None
    with endpoint(database) as call:
        recovered = detail(call, "run", partial)
        completed = advance(call, recovered, 100)
        uninterrupted = advance(call, begin(call, dataset), 120)
        assert completed["cursor"] == 120 and completed["state"] == "complete"
        for field in ("bias", "weights", "stats", "holdout"):
            assert completed[field] == uninterrupted[field]
        print("续训：重启后从游标 31 接续，训练和留出结果逐字段相等")


def register(call):
    seed, encoding = setup(call)
    dataset, _ = freeze(call, seed, encoding)
    artifact = model(call, dataset)
    assert artifact["validation"]["accuracy"] == 1.0 and artifact["contract"] == encoding["id"]
    assert call("/api/models", {"run": artifact["run"]}) == artifact
    call("/api/models", {"run": "unknown"}, expected=404)
    print("登记：封存留出证据和训练参数，同一运行重复登记得到同一身份")


def rollout(call):
    seed, encoding = setup(call)
    dataset, _ = freeze(call, seed, encoding)
    artifact = model(call, dataset)
    weak = model(call, dataset, threshold=0.999)
    call("/api/publish", {"lane": "line", "model": weak["id"], "expected": 0}, expected=422)
    first = publish(call, artifact, 0)
    call("/api/publish", {"lane": "line", "model": artifact["id"], "expected": 0}, expected=409)
    assert first["epoch"] == publish(call, artifact, 0, "bench")["epoch"] == 1
    print("发布：拒绝准确率不足和过期预期代；通道独立计代")


def restore(call):
    seed, encoding = setup(call)
    dataset, _ = freeze(call, seed, encoding)
    first = publish(call, model(call, dataset), 0)
    old_batch = infer(call, seed)
    second = call("/api/restore", {"lane": "line", "epoch": first["epoch"], "expected": first["epoch"]})
    assert second["model"] == first["model"] and second["restored_from"] == 1 and second["epoch"] == 2
    call("/api/restore", {"lane": "line", "epoch": 99, "expected": second["epoch"]}, expected=404)
    restored = call("/api/restore", {"lane": "line", "epoch": 1, "expected": second["epoch"]})
    assert restored["model"] == first["model"] and restored["restored_from"] == 1 and restored["epoch"] == 3
    assert detail(call, "batch", old_batch)["release"]["epoch"] == 1
    assert infer(call, seed, 3)["rows"] == old_batch["rows"]
    print("回退：代 3 引用代 1 模型，已有批次继续绑定代 1")


def serving(call):
    seed, encoding = setup(call)
    dataset, _ = freeze(call, seed, encoding)
    model_id = model(call, dataset)
    publish(call, model_id, 0)
    batch = infer(call, seed)
    assert batch["release"]["model"] == model_id["id"]
    assert [row["decision"] for row in batch["rows"]] == [0, 1, 0, 1]
    invalid = {"lane": "line", "samples": [seed["samples"][0], {"asset": "unknown", "tick": 160}]}
    rejected = call("/api/infer", invalid, expected=422)
    assert rejected["details"]["rows"][0]["asset"] == "unknown" and len(call("/api/catalog")["batch"]) == 1
    invalid["expected"] = 0
    call("/api/infer", invalid, expected=409)
    print("推理：保留四行顺序、决策和实际模型身份，混合缺值无部分提交")


def review(call):
    seed, encoding = setup(call)
    dataset, _ = freeze(call, seed, encoding)
    publish(call, model(call, dataset), 0)
    batch = infer(call, seed)
    assessments = [call("/api/review", {"batch": batch["id"], "label_cutoff": cutoff}) for cutoff in (150, 183, 204)]
    assert assessments[0]["metrics"]["accuracy"] is None
    assert assessments[1]["metrics"]["known"] == 3 and assessments[1]["metrics"]["accuracy"] == 1
    assert assessments[2]["metrics"]["known"] == 4 and assessments[2]["metrics"]["fn"] == 1
    assert detail(call, "review", assessments[1]) == assessments[1]
    print("评估：0/4 → 3/4 → 4/4，后到标签翻转产生一条漏报")


def experience(call):
    ui = call("/")
    assert 'lang="zh-CN"' in ui and "训练与发布" in ui and "执行与复核" in ui
    for asset in ("style.css", "app.js", "forms.js", "views.js"):
        assert call(f"/{asset}")
    assert call("/api/demo-inputs")["split"] == 130
    call("/missing", expected=404)
    print("工作台：三个操作阶段及静态资源、演示输入和未知入口可访问")


def evidence(call):
    """Audit two candidates that both score 1.0 on their own holdout."""
    seed, contracts, frozen = paired_setup(call)
    evaluation = frozen("frozen-eval", "long", seed["evaluation"], purpose="evaluation", cutoff=1000)
    live = train_model(call, frozen("live-train", "long", seed["training"], cutoff=seed["revision_cutoff"]))
    narrow = train_model(call, frozen("narrow-train", "narrow", seed["training"]))
    revised = train_model(call, frozen("revised-train", "long", seed["training"]))
    assert {item["validation"]["accuracy"] for item in (live, narrow, revised)} == {1.0}
    assert publish(call, live, 0)["epoch"] == 1
    skinny = compare(call, narrow, evaluation)
    better = compare(call, revised, evaluation)
    assert skinny["approved"] is False and better["approved"] is True
    assert [check["code"] for check in skinny["checks"] if not check["passed"]] == ["coverage_loss", "correct_lost"]
    assert skinny["coverage_loss"] > better["coverage_loss"] == 0.0
    assert skinny["counts"]["paired"] < better["counts"]["paired"]
    assert skinny["metrics"]["candidate"]["accuracy"] > better["metrics"]["candidate"]["accuracy"]
    call("/api/publish", {"lane": "line", "model": narrow["id"], "expected": 1, "evidence": skinny["id"]}, expected=422)
    call("/api/publish", {"lane": "line", "model": revised["id"], "expected": 1}, expected=409)
    call("/api/publish", {"lane": "line", "model": revised["id"], "expected": 1, "evidence": better["id"]})
    print("配对：两个候选自身留出均为 1.0；窄窗口丢 3 行含 2 行正确而被拦，修订候选配对增益被放行")


def stale(call):
    """An approved audit stops applying once somebody publishes another version."""
    seed, contracts, frozen = paired_setup(call)
    evaluation = frozen("frozen-eval", "long", seed["evaluation"], purpose="evaluation", cutoff=1000)
    live = publish(call, train_model(call, frozen("live-train", "long", seed["training"],
                                                   cutoff=seed["revision_cutoff"])), 0)
    first = train_model(call, frozen("revised-one", "long", seed["training"]))
    # A different artifact from the same corpus training: a second run is a
    # distinct identity even with equal weights.
    second = train_model(call, frozen("revised-two", "long", seed["training"]))
    approved = compare(call, first, evaluation)
    assert approved["approved"] is True
    other = compare(call, second, evaluation)
    assert other["approved"] is True
    call("/api/publish", {"lane": "line", "model": second["id"], "expected": live["epoch"],
                          "evidence": other["id"]})
    stale_error = call("/api/publish", {"lane": "line", "model": first["id"], "expected": 2,
                                        "evidence": approved["id"]}, expected=409)
    assert stale_error["details"]["evidence"]["epoch"] == live["epoch"]
    assert stale_error["details"]["current"]["epoch"] == 2
    audit = replay(call, "line", 2)
    assert audit["audit"]["mode"] == "paired"
    assert audit["audit"]["counts"]["labeled"] == other["counts"]["labeled"]
    assert audit["audit"]["evaluation"]["dataset"] == evaluation["id"]
    assert audit["audit"]["bindings"] == [{"lane": "line", "epoch": 2}]
    assert replay(call, "line", 1)["audit"]["mode"] == "unpaired"
    print("失效：审核后又发布另一版，旧证据被拒并指出当初比较代；回查发布代 2 仍见当时分母")


def fallback(call):
    """Restore keeps its prior-epoch evidence identity instead of a new audit."""
    seed, contracts, frozen = paired_setup(call)
    evaluation = frozen("frozen-eval", "long", seed["evaluation"], purpose="evaluation", cutoff=1000)
    live = train_model(call, frozen("live-train", "long", seed["training"], cutoff=seed["revision_cutoff"]))
    revised = train_model(call, frozen("revised-train", "long", seed["training"]))
    assert publish(call, live, 0)["epoch"] == 1
    audit = compare(call, revised, evaluation)
    second = call("/api/publish", {"lane": "line", "model": revised["id"], "expected": 1, "evidence": audit["id"]})
    restored = call("/api/restore", {"lane": "line", "epoch": 1, "expected": second["epoch"]})
    assert restored["model"] == live["id"] and restored["restored_from"] == 1 and restored["epoch"] == 3
    assert restored["evidence"] is None
    assert replay(call, "line", 3)["audit"]["reason"] == "restore"
    assert replay(call, "line", 2)["audit"]["evidence"] == audit["id"]
    print("回退：代 3 重新引用代 1 模型并沿用其无比较证据状态；代 2 的比较记录仍可回查")


CHECKS = {"ingest": ingest, "contract": contract, "probe": probe, "snapshot": snapshot, "start": start,
          "register": register, "rollout": rollout, "restore": restore, "serving": serving, "review": review,
          "experience": experience, "evidence": evidence, "stale": stale, "fallback": fallback}
