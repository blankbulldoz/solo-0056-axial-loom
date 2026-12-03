from axial.demo_data import inputs, paired


def setup(call):
    seed = inputs()
    call("/api/signals", {"signals": seed["signals"]})
    call("/api/labels", {"labels": seed["labels"]})
    contract = call("/api/contracts", seed["contract"])
    return seed, contract


def paired_setup(call):
    """Install the deterministic paired audit fixture and return its parts."""
    seed = paired()
    call("/api/signals", {"signals": seed["signals"]})
    call("/api/labels", {"labels": seed["labels"]})
    contracts = {name: call("/api/contracts", seed["contracts"][name]) for name in ("long", "narrow")}
    by_tag = {item["tag"]: item for item in seed["samples"]}

    def samples(tags):
        return [{"asset": by_tag[tag]["asset"], "tick": by_tag[tag]["tick"]} for tag in tags]

    def frozen(name, contract, tags, purpose="train", cutoff=seed["label_cutoff"]):
        return call("/api/datasets", {"name": name, "contract": contracts[contract]["id"], "purpose": purpose,
                                      "samples": samples(tags), "split": seed["split"], "label_cutoff": cutoff})

    return seed, contracts, frozen


def train_model(call, dataset, *, steps=20, rate=0.15, threshold=0.5):
    run = call("/api/train", {"dataset": dataset["id"], "steps": steps, "rate": rate, "threshold": threshold})
    run = advance(call, run, steps)
    return call("/api/models", {"run": run["id"]})


def compare(call, candidate, dataset, lane="line", **policy):
    return call("/api/evidence", {"lane": lane, "candidate": candidate["id"], "dataset": dataset["id"],
                                  **({"policy": policy} if policy else {})})


def replay(call, lane, epoch):
    return call(f"/api/release-audit/{lane}/{epoch}")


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
