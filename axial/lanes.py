from .faults import Rejected
from .wire import token


MIN_ACCURACY = {"bench": 0.5, "line": 0.75}


def parse(value):
    name = token(value, "lane")
    if name not in MIN_ACCURACY:
        raise Rejected("未知推理通道")
    return name


def lookup(db, lane, epoch=None):
    """A release record plus the identity of the comparison that admitted it.

    ``evidence`` is the audit holding the exact evaluation samples, features
    and label revisions a replacement was approved on. ``None`` means the
    release was admitted without a comparison: an empty-lane first release,
    or a restore that re-activates an earlier generation.
    """
    if epoch is None:
        row = db.execute("SELECT * FROM releases WHERE lane=? ORDER BY epoch DESC LIMIT 1", (lane,)).fetchone()
    else:
        row = db.execute("SELECT * FROM releases WHERE lane=? AND epoch=?", (lane, epoch)).fetchone()
    return dict(row) if row is not None else None


def overview(db):
    return [{"name": name, "minimum_accuracy": minimum, "current": lookup(db, name), "history": [dict(row) for row in
             db.execute("SELECT * FROM releases WHERE lane=? ORDER BY epoch DESC LIMIT 50", (name,))]}
            for name, minimum in MIN_ACCURACY.items()]
