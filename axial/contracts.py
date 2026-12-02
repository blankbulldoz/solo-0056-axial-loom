from . import artifacts
from .faults import Rejected
from .wire import integer, obj, rows, token


def register(db, payload):
    obj(payload, ("name", "channels"))
    channels = []
    for item in rows(payload["channels"], 12, "channels"):
        obj(item, ("name", "window"))
        channels.append({"name": token(item["name"], "channel"), "window": integer(item["window"], "window", high=100000)})
    if len(channels) != len({item["name"] for item in channels}):
        raise Rejected("特征通道不能重复")
    return artifacts.seal(db, "contract", {"name": token(payload["name"], "name"), "channels": channels})
