from . import artifacts, lanes, migrations
from .faults import Rejected
from .wire import token


summaries = {
    "contract": ("name", "channels"), "dataset": ("name", "contract", "counts"),
    "run": ("dataset", "cursor", "steps", "state"), "model": ("contract", "threshold", "validation"),
    "batch": ("release", "size", "scored", "rejected"), "review": ("batch", "label_cutoff", "metrics"),
}


def index(db):
    return {"lanes": lanes.overview(db), "migrations": migrations.overview(db),
            **{kind: artifacts.recent(db, kind, keys) for kind, keys in summaries.items()}}



def detail(db, kind, key):
    if kind not in summaries:
        raise Rejected("找不到对应入口", status=404)
    return artifacts.find(db, kind, token(key, "id"))
