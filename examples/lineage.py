"""分叉续训、训练前缀重建与升级前运行兼容的核验流程。"""

import json

from axial.storage import Storage
from axial.wire import encode

from .lifecycle import advance, begin, begin_scheduled, detail, fork, replay, train


def forkline(call):
    seed, encoding = setup_fold(call)
    dataset, _ = freeze_demo(call, seed, encoding)

    # 原短计划：11 条训练样本循环 120 步，固定学习率 0.15；登记后保留原制品。
    root = train(call, dataset)
    original_model = call("/api/models", {"run": root["id"]})

    # 第一次分叉落在样本循环中途（40 不是 11 的整倍数），沿用父学习率安排。
    child = fork(call, root, 40, 80)
    assert child["lineage"] == {"parent": root["id"], "at": 40, "anchor": 40, "rate_changed": False}
    assert child["schedule"] == root["schedule"] and child["rate"] == root["rate"]
    # 分段推进到完成。
    child = advance(call, child, 37)
    child = advance(call, child, 43)
    assert child["state"] == "complete" and child["cursor"] == 80

    # 固定学习率下同数据同步数的逐项复算：分叉运行终态与父运行终态逐字段相等。
    for field in ("weights", "bias", "stats"):
        assert child[field] == root[field]
    assert child["holdout"]["metrics"] == root["holdout"]["metrics"]
    # replay 入口独立重算任意走过的前缀，包括分叉起点。
    prefix = replay(call, root, 40)
    assert prefix["absolute_step"] == 40 and prefix["basis"][-1] == {"run": root["id"], "step": 40}
    opened = detail(call, "run", child)
    assert replay(call, opened, 80)["weights"] == root["weights"]

    # 同一分叉请求重复提交，按内容身份得到同一运行。
    assert fork(call, root, 40, 80)["id"] == child["id"]
    # 过期游标仍被拒绝，且不改变状态。
    call("/api/advance", {"run": child["id"], "expected_cursor": 12, "count": 5}, expected=409)
    # 只能从已完成运行分叉，且分叉步不能越过父运行末步。
    running = advance(call, begin(call, dataset), 10)
    call("/api/fork", {"parent": running["id"], "at": 0, "steps": 5}, expected=409)
    call("/api/fork", {"parent": root["id"], "at": 121, "steps": 5}, expected=422)
    # 派生运行只能沿用父运行冻结集，指定不同冻结集被拒绝。
    other = freeze_demo(call, seed, encoding, name="other-fold")[0]
    call("/api/fork", {"parent": root["id"], "at": 10, "steps": 5, "dataset": other["id"]}, expected=422)

    # 第二次分叉：从第一次分叉的运行继续派生，落在样本循环中途。
    grand = fork(call, child, 33, 47)
    assert grand["lineage"]["anchor"] == 73 and grand["lineage"]["parent"] == child["id"]
    grand = advance(call, grand, 47)
    assert grand["state"] == "complete"
    # 绝对步数 120 的同轨迹复算：与原计划逐项相等。
    assert replay(call, grand, 47)["weights"] == root["weights"]
    assert grand["holdout"]["metrics"] == root["holdout"]["metrics"]

    # 换学习率后重启续跑的对照：从分叉步起改用 0.05，新边界写入 schedule。
    switched = fork(call, root, 40, 80, rate=0.05)
    assert switched["lineage"]["rate_changed"] is True
    assert switched["schedule"] == [{"from": 0, "rate": 0.15}, {"from": 40, "rate": 0.05}]
    switched = advance(call, switched, 80)
    assert switched["weights"] != root["weights"] and switched["holdout"] != root["holdout"]
    switched_model = call("/api/models", {"run": switched["id"]})
    assert switched_model["id"] != original_model["id"]
    # 原短计划登记出的制品仍然保留且身份不变。
    assert detail(call, "model", original_model) == original_model
    # 每个新制品的实际训练前缀可追查：链条、锚点和绝对步数齐备。
    for model in (original_model, switched_model):
        prefix = model["prefix"]
        assert prefix["dataset"] == dataset["id"] and prefix["chain"][0] == root["id"]
        assert prefix["absolute_step"] == prefix["anchor"] + prefix["step"]
    assert switched_model["prefix"]["chain"] == [root["id"], switched["id"]]
    print("分叉：两次中途分叉可逐项复算，换学习率产生边界与对照制品，重复派生幂等、过期游标和异冻结集被拒绝")


def boundary(call):
    seed, encoding = setup_fold(call)
    dataset, _ = freeze_demo(call, seed, encoding)
    # 多段学习率计划，边界位于绝对步 50。
    root = begin_scheduled(call, dataset, 120, 0.2, [{"from": 0, "rate": 0.2}, {"from": 50, "rate": 0.08}])
    root = advance(call, root, 120)

    # 边界之前（绝对 30）分叉，沿用安排；完成后与同轨迹重算一致。
    before = fork(call, root, 30, 90)
    assert before["schedule"] == root["schedule"]
    before = advance(call, before, 90)
    assert replay(call, before, 90)["weights"] == replay(call, root, 120)["weights"]

    # 从该运行在边界之后（本地 40 = 绝对 70）再次分叉，落在父运行换学习率边界的另一侧。
    after = fork(call, before, 40, 30)
    assert after["lineage"]["anchor"] == 70
    assert after["rate"] == 0.08 and after["schedule"] == root["schedule"]
    after = advance(call, after, 30)
    assert replay(call, after, 30)["weights"] == replay(call, root, 100)["weights"]

    # 换学习率边界落在分段两侧：边界前 20 改率与边界后 70 改率各自修剪 schedule。
    early = fork(call, root, 20, 60, rate=0.05)
    assert early["schedule"] == [{"from": 0, "rate": 0.2}, {"from": 20, "rate": 0.05}]
    late = fork(call, before, 40, 20, rate=0.03)
    assert late["schedule"] == [{"from": 0, "rate": 0.2}, {"from": 50, "rate": 0.08},
                                {"from": 70, "rate": 0.03}]
    # 非法 schedule 入口同样被拒绝。
    bad = {"dataset": dataset["id"], "steps": 10, "rate": 0.2, "threshold": 0.5,
           "schedule": [{"from": 5, "rate": 0.2}]}
    call("/api/train", bad, expected=422)
    print("边界：后续分叉可落在换学习率边界任意一侧，改率修剪安排并可跨代复算")


def restart(database, endpoint):
    with endpoint(database) as call:
        seed, encoding = setup_fold(call)
        dataset, _ = freeze_demo(call, seed, encoding)
        root = train(call, dataset)
        child = fork(call, root, 40, 80, rate=0.05)
        child = advance(call, child, 25)
        call("/api/advance", {"run": child["id"], "expected_cursor": 9, "count": 10}, expected=409)
    # 进程重启后从同一游标继续，并能重建任意已走过前缀。
    with endpoint(database) as call:
        recovered = detail(call, "run", child)
        assert recovered["cursor"] == 25 and recovered["lineage"]["anchor"] == 40
        continued = advance(call, recovered, 55)
        assert continued["state"] == "complete" and continued["cursor"] == 80
        # 分叉起点（本地第 0 步）重算即父运行第 40 步前缀；本地第 25 步则已包含换率更新。
        assert replay(call, continued, 0)["weights"] == replay(call, root, 40)["weights"]
        assert replay(call, continued, 25)["weights"] != replay(call, root, 65)["weights"]
        # 重启后重复派生仍按内容身份返回同一运行。
        assert fork(call, root, 40, 80, rate=0.05)["id"] == child["id"]
    print("重启：派生运行跨进程续训，游标、学习率边界和前缀复算保持一致")


def legacy(database, endpoint):
    with endpoint(database) as call:
        seed, encoding = setup_fold(call)
        dataset, _ = freeze_demo(call, seed, encoding)
        root = train(call, dataset)

    # 模拟升级前就完成的运行：只有终态和原冻结数据，没有 schedule/lineage 字段。
    storage = Storage(database)
    with storage.transaction(write=True) as db:
        row = db.execute("SELECT document FROM artifacts WHERE kind='run' AND id=?", (root["id"],)).fetchone()
        old = json.loads(row[0])
        old.pop("schedule", None)
        db.execute("UPDATE artifacts SET document=? WHERE kind='run' AND id=?", (encode(old), root["id"],))

    with endpoint(database) as call:
        # 证据充分：升级前运行的任意已走过前缀都可由冻结数据从原点确定性重建。
        rebuilt = replay(call, root, 60)
        assert rebuilt["schedule"] == [{"from": 0, "rate": 0.15}] and rebuilt["basis"]
        assert replay(call, root, 120)["weights"] == root["weights"]
        call("/api/replay", {"run": root["id"], "step": 121}, expected=422)
        # 升级前运行也可作为分叉父运行，分叉后补全 schedule 与血缘。
        child = fork(call, root, 60, 60)
        child = advance(call, child, 60)
        assert child["weights"] == root["weights"] and child["lineage"]["rate_changed"] is False

    # 证据不足：删除派生运行依赖的祖先运行后，前缀无法重建。
    with storage.transaction(write=True) as db:
        db.execute("DELETE FROM artifacts WHERE kind='run' AND id=?", (root["id"],))
    with endpoint(database) as call:
        failure = call("/api/replay", {"run": child["id"], "step": 10}, expected=409)
        assert failure["details"]["missing_run"] == root["id"]
        call("/api/fork", {"parent": child["id"], "at": 5, "steps": 5}, expected=409)
    print("升级前运行：终态加冻结数据足以重建已走过前缀；祖先缺失时明确报告证据不足")


def setup_fold(call):
    from .lifecycle import setup
    return setup(call)


def freeze_demo(call, seed, contract, *, name="demo-fold"):
    body = {"name": name, "contract": contract["id"],
            **{key: seed[key] for key in ("samples", "split", "label_cutoff")}}
    return call("/api/datasets", body), body


CHECKS = {"forkline": forkline, "boundary": boundary}
RESUME = {"restart": restart, "legacy": legacy}
