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


def paired():
    """A frozen evaluation set and two candidates over it.

    Both candidates reach a holdout accuracy of 1.0, so each would clear the
    lane minimum on its own. They differ in two ways that only a paired view
    exposes:

    * ``revised`` was trained with the label revisions that arrived after the
      200 cutoff and uses a long temperature window; it fixes rows the live
      model misclassifies and loses no coverage.
    * ``narrow`` uses the short temperature window that drops rows whose
      temperature arrived six ticks late. It, too, is 1.0 on its own holdout,
      but 3 of the 20 paired evaluation rows vanish from its view, including
      2 rows it would have got right.
    """
    signals = []
    labels = []
    samples = []

    def row(tag, asset, tick, truth, vibration, temperature, age=2, revision=None, held=1):
        samples.append({"tag": tag, "asset": asset, "tick": tick})
        for channel, value, observed in (("vibration", vibration, tick - 2),
                                          ("temperature", temperature, tick - age),
                                          ("rpm", 1400, tick - 2)):
            signals.append({"id": f"s-{tag}-{channel}", "asset": asset, "channel": channel,
                            "observed": observed, "available": tick - 1, "value": value})
        labels.append({"id": f"tag-{tag}", "asset": asset, "tick": tick,
                       "available": tick + held, "value": truth})
        if revision is not None:
            labels.append({"id": f"tag-{tag}-rev", "asset": asset, "tick": tick,
                           "available": revision, "value": 1 - truth})

    # Training rows shared by both candidates.
    for index in range(10):
        truth = index % 2
        row(f"train-{index}", f"base-{index % 4 + 1}", 20 + 9 * index, truth,
            2.0 + 5.0 * truth, 35.0 + truth)
    # Four rows whose label was later revised from 0 to 1. The live model was
    # frozen before the revision; the revised candidate was trained after it.
    for index in range(4):
        row(f"revised-{index}", f"revised-{index % 2 + 1}", 120 + 9 * index, 0,
            4.5, 38.0, revision=220 + index)
    # Holdout rows for the candidate's own validation.
    for index in range(4):
        truth = index % 2
        row(f"hold-{index}", f"hold-{index % 2 + 1}", 200 + index, truth,
            2.0 + 5.0 * truth, 35.0 + truth, held=1)
    # Evaluation rows, all after tick 800 and none used for training.
    evaluation = []

    def evaluate(tag, truth, vibration, temperature, age=2):
        index = len(evaluation)
        row(tag, f"probe-{index % 3 + 1}", 800 + 9 * index, truth, vibration, temperature, age=age)
        evaluation.append(tag)

    for index in range(3):
        evaluate(f"neg-{index}", 0, 1.7 + 0.05 * index, 34.4)
    for index in range(3):
        evaluate(f"pos-{index}", 1, 7.0 + 0.05 * index, 36.2)
    for index in range(4):
        evaluate(f"region-{index}", 1, 4.5 + 0.02 * index, 38.0 + 0.02 * index)
    evaluate("stale-neg", 1, 4.5, 42.0, age=6)
    for index in range(2):
        evaluate(f"late-{index}", 0, 4.5, 42.2 + 0.02 * index, age=6)

    return {
        "signals": signals, "labels": labels, "samples": samples, "split": 200, "label_cutoff": 300,
        "contracts": {
            "long": {"name": "paired-long", "channels": [
                {"name": "vibration", "window": 4}, {"name": "temperature", "window": 9}, {"name": "rpm", "window": 5}]},
            "narrow": {"name": "paired-narrow", "channels": [
                {"name": "vibration", "window": 4}, {"name": "temperature", "window": 3}, {"name": "rpm", "window": 5}]},
        },
        "revision_cutoff": 205,
        "evaluation": evaluation,
        "training": [f"train-{index}" for index in range(10)] + [f"revised-{index}" for index in range(4)]
                    + [f"hold-{index}" for index in range(4)],
    }
