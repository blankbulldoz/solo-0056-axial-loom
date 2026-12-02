from . import artifacts, samples, signals
from .wire import obj, token


def vector(db, contract, sample):
    tick = sample["tick"]
    evidence = []
    missing = []
    for spec in contract["channels"]:
        channel = spec["name"]
        row = signals.latest(db, sample["asset"], channel, tick - spec["window"], tick, sample["knowledge"])
        if row is None:
            missing.append(channel)
        else:
            evidence.append({"channel": channel, **dict(row)})
    return {**sample, "missing": missing, "evidence": evidence,
            "vector": None if missing else [row["value"] for row in evidence]}


def inspect(db, payload):
    obj(payload, ("contract", "sample"))
    contract = artifacts.find(db, "contract", token(payload["contract"], "contract"))
    return vector(db, contract, samples.parse(payload["sample"]))
