from . import logistic, normalization


def compute(model, vector):
    encoded = normalization.apply(model["stats"], vector)
    margin, probability = logistic.score(model["weights"], model["bias"], encoded)
    return {"encoded": encoded, "margin": margin, "probability": probability,
            "decision": int(probability >= model["threshold"])}
