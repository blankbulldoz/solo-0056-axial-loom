import math
from statistics import fmean


def fit(vectors):
    centers = []
    scales = []
    for column in zip(*vectors, strict=True):
        center = fmean(column)
        if min(column) == max(column):
            scale = 1.0
        else:
            # Compute in the centered coordinates used by the scorer.
            scale = math.hypot(*(x - center for x in column)) / math.sqrt(len(column))
            # Bound precision at the representable range for near-zero inputs.
            scale = max(scale, 1e-12)
        centers.append(center)
        scales.append(scale)
    return {"centers": centers, "scales": scales}


def apply(stats, vector):
    return [(value - center) / scale for value, center, scale in
            zip(vector, stats["centers"], stats["scales"], strict=True)]
