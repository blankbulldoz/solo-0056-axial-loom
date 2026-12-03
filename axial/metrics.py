import math


def summarize(scored):
    counts = {"tp": 0, "tn": 0, "fp": 0, "fn": 0}
    losses = []
    for truth, decision, probability in scored:
        counts[("t" if truth == decision else "f") + ("p" if decision else "n")] += 1
        assigned = probability if truth else 1 - probability
        losses.append(-math.log(max(1e-15, assigned)))
    known = len(losses)
    return {**counts, "known": known,
            "accuracy": (counts["tp"] + counts["tn"]) / known if known else None,
            "log_loss": math.fsum(losses) / known if known else None,
            "loss_sum": math.fsum(losses)}


def outcome(truth, decision):
    return ("t" if truth == decision else "f") + ("p" if decision else "n")


def row_loss(truth, probability):
    return -math.log(max(1e-15, probability if truth else 1 - probability))


def redraw(counts, known, loss_sum, size):
    return {**counts, "known": known,
            "accuracy": (counts["tp"] + counts["tn"]) / known if known else None,
            "log_loss": loss_sum / known if known else None,
            "loss_sum": loss_sum, "coverage": known / size}
