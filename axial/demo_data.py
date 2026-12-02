"""Deterministic example inputs shared by the browser and production walkthrough."""


def inputs():
    signals = []
    labels = []
    samples = []
    for index in range(18):
        asset = f"spindle-{index % 3 + 1}"
        tick = 20 + 10 * index
        truth = index % 2
        samples.append({"asset": asset, "tick": tick})
        for name, value in (("vibration", 2 + 5 * truth + (index % 3) / 5),
                            ("temperature", 35 + 10 * truth + index % 3), ("rpm", 1400)):
            signals.append({"id": f"r{index}-{name}", "asset": asset, "channel": name,
                            "observed": tick - 2, "available": tick - 1, "value": value})
        labels.append({"id": f"tag-{index}", "asset": asset, "tick": tick,
                       "available": tick + 3, "value": truth})
    signals += [
        {"id": "late-tilt", "asset": "spindle-1", "channel": "vibration", "observed": 19, "available": 22, "value": 9},
        {"id": "revision-a", "asset": "spindle-1", "channel": "vibration", "observed": 18, "available": 20, "value": 2.1},
        {"id": "revision-b", "asset": "spindle-1", "channel": "vibration", "observed": 18, "available": 20, "value": 2.2},
    ]
    labels.append({"id": "tag-14-recheck", "asset": "spindle-3", "tick": 160, "available": 204, "value": 1})
    return {
        "signals": signals, "labels": labels, "samples": samples, "split": 130, "label_cutoff": 200,
        "contract": {"name": "spindle-baseline", "channels": [{"name": channel, "window": window} for channel, window in
                     (("vibration", 4), ("temperature", 5), ("rpm", 5))]},
        "evidence_samples": samples[14:],
    }
