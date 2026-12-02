from .faults import Rejected
from .wire import integer, obj, rows, token


def parse(raw):
    obj(raw, ("asset", "tick"), ("knowledge",))
    tick = integer(raw["tick"], "tick")
    return {"asset": token(raw["asset"], "asset"), "tick": tick,
            "knowledge": integer(raw.get("knowledge", tick), "knowledge", high=tick)}


def batch(raw, limit):
    parsed = [parse(item) for item in rows(raw, limit, "samples")]
    if len(parsed) != len({(item["asset"], item["tick"]) for item in parsed}):
        raise Rejected("同一批中设备和采样刻度不能重复")
    return parsed
