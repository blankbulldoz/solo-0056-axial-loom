from uuid import uuid4

from . import artifacts, logistic, metrics, normalization, prediction
from .faults import Rejected
from .wire import integer, number, obj, token

RATE_LOW, RATE_HIGH = 0.000001, 1
STEP_HIGH = 20000


def partition(dataset, selection):
    return [row for row in dataset["rows"] if row["partition"] == selection and row["usable"]]


def normalize(run):
    """补上升级前运行文档缺省的学习率安排字段。"""
    if "schedule" not in run:
        run["schedule"] = [{"from": 0, "rate": run["rate"]}]
    return run


def anchor(run):
    """本运行第 0 个本地步对应的根系绝对步数。"""
    return run["lineage"]["anchor"] if run.get("lineage") else 0


def rate_at(run, absolute):
    """按绝对步数读取该运行生效的学习率，末段开放延续。"""
    active = run["schedule"][0]["rate"]
    for segment in run["schedule"]:
        if segment["from"] <= absolute:
            active = segment["rate"]
        else:
            break
    return active


def parse_schedule(payload, base_rate):
    if "schedule" not in payload:
        return [{"from": 0, "rate": base_rate}]
    value = payload["schedule"]
    if not isinstance(value, list) or not 1 <= len(value) <= 50:
        raise Rejected("schedule 需要包含 1 至 50 段学习率安排")
    schedule = []
    previous = -1
    for segment in value:
        if not isinstance(segment, dict) or set(segment) != {"from", "rate"}:
            raise Rejected("schedule 每段只能包含 from 与 rate")
        start = integer(segment["from"], "schedule.from", 0, STEP_HIGH)
        rate = number(segment["rate"], "schedule.rate", RATE_LOW, RATE_HIGH)
        if start <= previous:
            raise Rejected("schedule 的 from 需要严格递增")
        previous = start
        schedule.append({"from": start, "rate": rate})
    if schedule[0]["from"] != 0:
        raise Rejected("schedule 首段需要从 0 开始")
    if schedule[0]["rate"] != base_rate:
        raise Rejected("rate 需要与 schedule 首段学习率保持一致")
    return schedule


def start(db, payload):
    obj(payload, ("dataset", "steps", "rate", "threshold"), ("schedule",))
    dataset = artifacts.find(db, "dataset", token(payload["dataset"], "dataset"))
    rate = number(payload["rate"], "rate", RATE_LOW, RATE_HIGH)
    schedule = parse_schedule(payload, rate)
    stats = normalization.fit([row["vector"] for row in partition(dataset, "train")])
    return artifacts.seal(db, "run", {
        "seed": uuid4().hex, "dataset": dataset["id"], "contract": dataset["contract"],
        "steps": integer(payload["steps"], "steps", 1, STEP_HIGH),
        "rate": rate,
        "threshold": number(payload["threshold"], "threshold", 0.001, 0.999),
        "schedule": schedule,
        "stats": stats, "weights": [0.0] * len(stats["centers"]), "bias": 0.0,
        "cursor": 0, "state": "ready", "holdout": None,
    })


def assess(run, dataset):
    results = [{"asset": row["asset"], "tick": row["tick"], "label": row["label"],
                **prediction.compute(run, row["vector"])} for row in partition(dataset, "holdout")]
    return {"rows": results, "metrics": metrics.summarize(
        (row["label"]["value"], row["decision"], row["probability"]) for row in results)}


def prepared_rows(db, run):
    dataset = artifacts.find(db, "dataset", run["dataset"])
    prepared = [(normalization.apply(run["stats"], row["vector"]), row["label"]["value"])
                for row in partition(dataset, "train")]
    return dataset, prepared


def advance(db, payload):
    obj(payload, ("run", "expected_cursor", "count"))
    run = normalize(artifacts.find(db, "run", token(payload["run"], "run")))
    expected = integer(payload["expected_cursor"], "expected_cursor")
    count = integer(payload["count"], "count", 1, 2000)
    if run["cursor"] != expected:
        raise Rejected("训练游标已经变化", status=409, details={"cursor": run["cursor"]})
    if run["state"] == "complete":
        raise Rejected("训练已经完成", status=409)
    _, prepared = prepared_rows(db, run)
    base = anchor(run)
    stop = min(expected + count, run["steps"])
    for offset in range(expected, stop):
        absolute = base + offset
        vector, truth = prepared[absolute % len(prepared)]
        run["weights"], run["bias"] = logistic.step(
            run["weights"], run["bias"], vector, truth, rate_at(run, absolute))
    run["cursor"] = stop
    run["state"] = "complete" if stop == run["steps"] else "training"
    if run["state"] == "complete":
        dataset = artifacts.find(db, "dataset", run["dataset"])
        run["holdout"] = assess(run, dataset)
    artifacts.update(db, "run", run)
    return run


def _load_run(db, run_id):
    try:
        return normalize(artifacts.find(db, "run", run_id))
    except Rejected as exc:
        if exc.status == 404:
            raise Rejected("证据不足：缺少重建训练前缀所需的祖先运行", status=409,
                           details={"missing_run": run_id})
        raise


def reconstruct(db, run, step):
    """确定性重放到本运行本地第 step 步，返回权重、偏置与逐段血缘依据。"""
    run = normalize(run)
    lineage = run.get("lineage")
    if lineage is None:
        weights, bias, basis = [0.0] * len(run["stats"]["centers"]), 0.0, []
    else:
        parent = _load_run(db, lineage["parent"])
        weights, bias, basis = reconstruct(db, parent, lineage["at"])
    _, prepared = prepared_rows(db, run)
    base = anchor(run)
    for offset in range(step):
        absolute = base + offset
        vector, truth = prepared[absolute % len(prepared)]
        weights, bias = logistic.step(weights, bias, vector, truth, rate_at(run, absolute))
    basis.append({"run": run["id"], "step": step})
    return weights, bias, basis


def replay(db, payload):
    obj(payload, ("run", "step"))
    run = normalize(artifacts.find(db, "run", token(payload["run"], "run")))
    step = integer(payload["step"], "step", 0, STEP_HIGH)
    if step > run["cursor"]:
        raise Rejected("只能重建该运行已经走过的步数前缀", status=422,
                       details={"cursor": run["cursor"]})
    weights, bias, basis = reconstruct(db, run, step)
    base = anchor(run)
    return {"run": run["id"], "step": step, "anchor": base, "absolute_step": base + step,
            "weights": weights, "bias": bias, "schedule": run["schedule"], "basis": basis}


def trim_schedule(schedule, boundary, rate):
    kept = [dict(segment) for segment in schedule if segment["from"] < boundary]
    kept.append({"from": boundary, "rate": rate})
    return kept


def fork(db, payload):
    obj(payload, ("parent", "at", "steps"), ("rate", "threshold", "dataset"))
    parent = normalize(artifacts.find(db, "run", token(payload["parent"], "parent")))
    if parent["state"] != "complete":
        raise Rejected("只能从已经完成的运行派生新运行", status=409,
                       details={"state": parent["state"]})
    at = integer(payload["at"], "at", 0, STEP_HIGH)
    if at > parent["steps"]:
        raise Rejected("分叉步不能超过父运行末步", status=422,
                       details={"parent_steps": parent["steps"]})
    steps = integer(payload["steps"], "steps", 1, STEP_HIGH)
    if "dataset" in payload and token(payload["dataset"], "dataset") != parent["dataset"]:
        raise Rejected("派生运行必须沿用父运行的冻结集", status=422,
                       details={"parent_dataset": parent["dataset"]})
    threshold = (number(payload["threshold"], "threshold", 0.001, 0.999)
                 if "threshold" in payload else parent["threshold"])
    weights, bias, _basis = reconstruct(db, parent, at)
    parent_base = anchor(parent)
    child_base = parent_base + at
    if "rate" in payload:
        rate = number(payload["rate"], "rate", RATE_LOW, RATE_HIGH)
        schedule = trim_schedule(parent["schedule"], child_base, rate)
        rate_changed = True
    else:
        rate = rate_at(parent, child_base)
        schedule = [dict(segment) for segment in parent["schedule"]]
        rate_changed = False
    return artifacts.seal(db, "run", {
        "dataset": parent["dataset"], "contract": parent["contract"],
        "steps": steps, "rate": rate, "threshold": threshold, "schedule": schedule,
        "stats": parent["stats"], "weights": weights, "bias": bias,
        "cursor": 0, "state": "ready", "holdout": None,
        "lineage": {"parent": parent["id"], "at": at, "anchor": child_base,
                    "rate_changed": rate_changed},
    })


def lineage_chain(db, run):
    chain = []
    current = normalize(run)
    seen = set()
    while True:
        chain.append(current["id"])
        if not current.get("lineage"):
            break
        parent_id = current["lineage"]["parent"]
        if parent_id in seen:
            raise Rejected("训练血缘出现环", status=409)
        seen.add(parent_id)
        current = _load_run(db, parent_id)
    chain.reverse()
    return chain


def descriptor(db, run, step):
    base = anchor(run)
    return {"run": run["id"], "step": step, "anchor": base, "absolute_step": base + step,
            "dataset": run["dataset"], "chain": lineage_chain(db, run)}
