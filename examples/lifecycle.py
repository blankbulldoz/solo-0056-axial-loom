from axial.demo_data import inputs


def setup(call):
    seed = inputs()
    call("/api/signals", {"signals": seed["signals"]})
    call("/api/labels", {"labels": seed["labels"]})
    contract = call("/api/contracts", seed["contract"])
    return seed, contract


def freeze(call, seed, contract):
    body = {"name": "demo-fold", "contract": contract["id"],
            **{key: seed[key] for key in ("samples", "split", "label_cutoff")}}
    return call("/api/datasets", body), body


def begin(call, dataset, *, threshold=0.5):
    return call("/api/train", {"dataset": dataset["id"], "steps": 120, "rate": 0.15, "threshold": threshold})


def advance(call, run, count):
    return call("/api/advance", {"run": run["id"], "expected_cursor": run["cursor"], "count": count})


def model(call, dataset, *, threshold=0.5):
    run = advance(call, begin(call, dataset, threshold=threshold), 120)
    return call("/api/models", {"run": run["id"]})


def publish(call, artifact, expected, lane="line"):
    return call("/api/publish", {"lane": lane, "model": artifact["id"], "expected": expected})


def infer(call, seed, expected=1):
    return call("/api/infer", {"lane": "line", "samples": seed["evidence_samples"], "expected": expected})


def detail(call, kind, document):
    return call(f"/api/artifact/{kind}/{document['id']}")
