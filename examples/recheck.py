"""接续封存复核的增量推进核验。

场景（同一批评分、同一发布身份，从同一版封存复核出发）：
1. 先未知、后首现：早期水位没有标签，推进后标签首次纳入分母。
2. 迟到修订：上一版复核封存以后才写入，但声明的可见时点早于上一版水位；
   旧版封存报告原样可打开，新版按时间线把它纳入。
3. 落败修订：新写入的修订按 (available 降序, id 降序) 仍输给现行标签，不触碰任何评分行。
4. 同输入重复推进得到同一身份；增量结果与从头复算的整份报告逐字段一致。
5. 在大量未变行的批次里，给出实际触碰评分行与标签的证据。
"""

from .lifecycle import detail, freeze, infer, model, publish, setup

RECHECK_ID = "late-160-witness"     # 迟到修订：写入晚、声明的可见时点 170（早于上一版水位 183）
LOSING_ID = "late-170-lower-id"     # 新写入但同刻按编号降序落败


def advance_review(call, base, cutoff):
    return call("/api/review", {"based_on": base["id"], "label_cutoff": cutoff})


def scratch_review(call, batch, cutoff):
    return call("/api/review", {"batch": batch["id"], "label_cutoff": cutoff})


def rereview(call):
    seed, encoding = setup(call)
    dataset, _ = freeze(call, seed, encoding)
    publish(call, model(call, dataset), 0)
    batch = infer(call, seed)  # 四条演示评分，发布身份与评分内容全程不变

    # 第一版：水位 150，四条全部未知
    unknown = scratch_review(call, batch, 150)
    assert unknown["metrics"]["known"] == 0 and unknown["metrics"]["accuracy"] is None

    # 接着已封存的一版推进到 183：先未知、后首现
    first = advance_review(call, unknown, 183)
    assert first["metrics"]["known"] == 3
    assert [change["kind"] for change in first["advance"]["changes"]] == ["first_known"] * 3
    assert first["advance"]["rows_scanned"] == 4 and first["advance"]["rows_touched"] == 3
    assert first["advance"]["rows_untouched"] == 1
    assert first["release"] == batch["release"]
    # 旧版封存复核仍可直接打开，内容没有被本轮改写
    assert detail(call, "review", unknown)["metrics"]["known"] == 0

    # 上一版封存以后才写入的两类修订
    call("/api/labels", {"labels": [
        {"id": RECHECK_ID, "asset": "spindle-3", "tick": 160, "available": 170, "value": 1},
        {"id": LOSING_ID, "asset": "spindle-1", "tick": 170, "available": 173, "value": 0},
    ]})

    # 推进到 190：迟到修订翻转一条；落败修订不产生受影响行
    moved = advance_review(call, first, 190)
    ledger = {change["tick"]: change for change in moved["advance"]["changes"]}
    assert set(ledger) == {160}
    late_change = ledger[160]
    assert late_change["kind"] == "revised" and late_change["flipped"] and late_change["late"]
    assert late_change["old"]["id"] == "tag-14" and late_change["new"]["id"] == RECHECK_ID
    assert late_change["new"]["available"] == 170 < first["label_cutoff"] == 183
    assert late_change["outcome_before"] == "tn" and late_change["outcome_after"] == "fn"
    losers = {row["revision"]["id"]: row for row in moved["advance"]["unapplied_revisions"]}
    assert LOSING_ID in losers and losers[LOSING_ID]["winner"]["id"] == "tag-15"
    assert moved["advance"]["rows_touched"] == 1 and moved["advance"]["rows_untouched"] == 3
    before, after = moved["advance"]["metrics_before"], moved["metrics"]
    assert before["tn"] - after["tn"] == 1 and after["fn"] - before["fn"] == 1
    assert before["tp"] == after["tp"] and before["known"] == after["known"] == 3
    # 混淆格与分母可以直接对上逐行加减
    assert late_change["loss_before"] is not None and late_change["loss_after"] > late_change["loss_before"]

    # 相同标签输入下从同一版重复推进：稳定身份、零变动（重复请求幂等）
    again = advance_review(call, first, 190)
    assert again["id"] == moved["id"] and again["metrics"] == moved["metrics"]
    assert again["rows"] == moved["rows"] and again["advance"] == moved["advance"]
    # 零变动推进：基于本轮新版再推一次同样水位，触碰为零且指标完全不动
    noop = advance_review(call, moved, 190)
    assert noop["metrics"] == moved["metrics"] and noop["rows"] == moved["rows"]
    assert noop["advance"]["rows_touched"] == 0 and noop["advance"]["rows_untouched"] == 4
    # 零变动推进同样幂等
    assert advance_review(call, moved, 190)["id"] == noop["id"]

    # 水位不能倒退
    call("/api/review", {"based_on": moved["id"], "label_cutoff": 150}, expected=422)

    # 部分变化与相同输入下从头复算一致：逐行标签、混淆计数、分母和指标完全相同
    fresh = scratch_review(call, batch, 190)
    assert fresh["rows"] == moved["rows"]
    for key in ("tp", "tn", "fp", "fn", "known", "accuracy", "log_loss", "loss_sum", "coverage"):
        assert fresh["metrics"][key] == moved["metrics"][key], key
    # 整批发布身份沿用原批次，评分本身从未重算
    assert fresh["release"] == moved["release"] == batch["release"]

    # 继续推进到 204，演示数据自带的重判标签也会生效
    final = advance_review(call, moved, 204)
    assert final["metrics"]["known"] == 4
    assert all(change["tick"] in (160, 190) for change in final["advance"]["changes"])
    print("增量复核：未知→首现→迟到翻转；落败修订零触碰；重复推进稳定；与从头复算逐字段一致")


def crowded(call):
    seed, encoding = setup(call)
    dataset, _ = freeze(call, seed, encoding)
    publish(call, model(call, dataset), 0)
    # 18 条评分的大批次：默认标签全部可见后封存一版
    batch = call("/api/infer", {"lane": "line", "expected": 1, "samples": seed["samples"]})
    base = scratch_review(call, batch, 204)
    assert base["metrics"]["known"] == 18

    # 之后只写入两条会胜出的修订（同刻、编号更大），其余 16 行没有任何新标签
    call("/api/labels", {"labels": [
        {"id": "zz-tag-00", "asset": "spindle-1", "tick": 20, "available": 23, "value": 1},
        {"id": "zz-tag-01", "asset": "spindle-2", "tick": 30, "available": 33, "value": 0},
    ]})
    moved = advance_review(call, base, 204)  # 同水位也允许推进，用于纳入迟到修订
    assert moved["advance"]["rows_scanned"] == 18
    assert moved["advance"]["rows_touched"] == 2
    assert moved["advance"]["rows_untouched"] == 16
    touched = {(row["asset"], row["tick"]) for row in moved["advance"]["changes"]}
    assert touched == {("spindle-1", 20), ("spindle-2", 30)}
    # 扫描证据：每个标签修订只属于一个样本键，可见数等于不同编号数；
    # 演示自带 19 条修订（含 tag-14-recheck），本轮新增 2 条，共 21 个编号，其中三条行键各有 2 个候选
    expected_distinct = len(seed["labels"]) + 2
    assert moved["advance"]["distinct_revisions"] == expected_distinct
    assert moved["advance"]["revisions_visible"] == expected_distinct
    # 未触碰的 16 行与封存版逐行相同（同一对象被原样沿用）
    untouched = [row for row in moved["rows"] if (row["asset"], row["tick"]) not in touched]
    base_untouched = [row for row in base["rows"] if (row["asset"], row["tick"]) not in touched]
    assert untouched == base_untouched
    # 与从头复算对照
    fresh = scratch_review(call, batch, 204)
    assert fresh["rows"] == moved["rows"] and fresh["metrics"] == moved["metrics"]
    print("大批量复核：18 行只触碰 2 行，其余 16 行沿用封存；触碰标签编号与行级证据可核对")


def chain(call):
    seed, encoding = setup(call)
    dataset, _ = freeze(call, seed, encoding)
    publish(call, model(call, dataset), 0)
    batch = infer(call, seed)
    first = advance_review(call, scratch_review(call, batch, 150), 183)
    # 复核链：每版记住出发版本，全部历史版本都能打开
    second = advance_review(call, first, 204)
    assert second["advance"]["based_on"] == first["id"]
    assert detail(call, "review", first)["id"] == first["id"]
    assert detail(call, "review", second)["id"] == second["id"]
    catalog = call("/api/catalog")
    assert {item["id"] for item in catalog["review"]} >= {first["id"], second["id"]}
    # 不能拿别的批次当依据
    other = call("/api/infer", {"lane": "line", "expected": 1, "samples": seed["samples"][:4]})
    call("/api/review", {"based_on": first["id"], "label_cutoff": 204, "batch": other["id"]}, expected=409)
    print("复核链：每版记录出发版本，历史版本独立可打开，跨批次推进被拒绝")


CHECKS = {"rereview": rereview, "crowded": crowded, "chain": chain}
