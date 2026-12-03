import json

from . import artifacts, lanes
from .faults import Rejected
from .wire import token


summaries = {
    "contract": ("name", "channels"), "dataset": ("name", "contract", "counts"),
    "run": ("dataset", "cursor", "steps", "state"), "model": ("contract", "threshold", "validation"),
    "batch": ("release", "size"), "review": ("batch", "label_cutoff", "metrics"),
    "plan": ("name", "contract"),
}


def plan_index(db):
    """计划列表的轻量投影：折数、各折状态与折数据集身份，不含台账全文。"""
    rows = db.execute("SELECT document FROM artifacts WHERE kind='plan' ORDER BY rowid DESC LIMIT 50")
    items = []
    for row in rows:
        doc = json.loads(row[0])
        items.append({
            "id": doc["id"], "name": doc["name"], "contract": doc["contract"],
            "policy": doc.get("policy"), "reserved": doc.get("reserved", []),
            "fold_count": len(doc["folds"]),
            "statuses": [fold["status"] for fold in doc["folds"]],
            "datasets": [fold["dataset"] for fold in doc["folds"]],
        })
    return items


def index(db):
    return {"lanes": lanes.overview(db),
            **{kind: artifacts.recent(db, kind, keys) for kind, keys in summaries.items()},
            "plan": plan_index(db)}


def detail(db, kind, key):
    if kind not in summaries:
        raise Rejected("找不到对应入口", status=404)
    return artifacts.find(db, kind, token(key, "id"))
