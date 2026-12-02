import math


def probability(margin):
    tail = math.exp(-abs(margin))
    return 1 / (1 + tail) if margin >= 0 else tail / (1 + tail)


def score(weights, bias, vector):
    margin = math.fsum((bias, *(weight * value for weight, value in zip(weights, vector, strict=True))))
    return margin, probability(margin)


def step(weights, bias, vector, truth, rate):
    _, p = score(weights, bias, vector)
    adjustment = rate * (p - truth)
    return [weight - adjustment * value for weight, value in zip(weights, vector, strict=True)], bias - adjustment
