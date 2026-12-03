import json

from .faults import Rejected
from .wire import encode, identity


def seal(db, kind, document):
    item_id = identity(kind, document)
    item = {"id": item_id, **document}
    db.execute("INSERT OR IGNORE INTO artifacts VALUES (?, ?, ?)", (kind, item_id, encode(item)))
    return item


def find(db, kind, item_id):
    row = db.execute("SELECT document FROM artifacts WHERE kind=? AND id=?", (kind, item_id)).fetchone()
    if row is None:
        raise Rejected("找不到对应编号", status=404)
    return json.loads(row[0])


def update(db, kind, item):
    db.execute("UPDATE artifacts SET document=? WHERE kind=? AND id=?", (encode(item), kind, item["id"]))


def recent(db, kind, keys):
    rows = db.execute("SELECT document FROM artifacts WHERE kind=? ORDER BY rowid DESC LIMIT 50", (kind,))
    return [{key: item[key] for key in ("id", *keys) if key in item}
            for item in map(lambda row: json.loads(row[0]), rows)]
