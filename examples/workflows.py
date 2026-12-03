from .lifecycle import advance, begin, detail, freeze, infer, model, publish, setup
from .validation_flow import run_validation_story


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
    assert fixed["counts"] == {"train": 11, "holdout": 7, "excluded": 0}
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
    second = publish(call, model(call, dataset, threshold=0.65), first["epoch"])
    call("/api/restore", {"lane": "line", "epoch": 99, "expected": second["epoch"]}, expected=404)
    restored = call("/api/restore", {"lane": "line", "epoch": first["epoch"], "expected": second["epoch"]})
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
    assert "前向验证" in ui and "导入验证演示" in ui
    for asset in ("style.css", "app.js", "forms.js", "views.js"):
        assert call(f"/{asset}")
    assert call("/api/demo-inputs")["split"] == 130
    assert len(call("/api/validation-demo")["plan"]["folds"]) == 3
    call("/missing", expected=404)
    print("工作台：四个操作阶段及静态资源、两套演示输入和未知入口可访问")


def validation(call):
    run_validation_story(call)
    print("验证计划：多折冻结身份稳定、预留设备全程隔离、单类别折被标记、其余折可训练且统计随折变化、迟到修订与重叠折成本可追查")


CHECKS = {"ingest": ingest, "contract": contract, "probe": probe, "snapshot": snapshot, "start": start,
          "register": register, "rollout": rollout, "restore": restore, "serving": serving, "review": review,
          "experience": experience, "validation": validation}
