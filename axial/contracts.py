from . import artifacts
from .faults import Rejected
from .wire import integer, obj, rows, token

BINDING_CALIBRATED_COUNT = "calibrated-count"
# Firmware convention: one raw count step equals 0.1 degrees Celsius.
COUNT_STEP_CELSIUS = 0.1


def register(db, payload):
    obj(payload, ("name", "channels"))
    channels = []
    declared = set()
    for item in rows(payload["channels"], 12, "channels"):
        obj(item, ("name", "window"), ("binding",))
        name = token(item["name"], "channel")
        spec = {"name": name, "window": integer(item["window"], "window", high=100000)}
        if "binding" in item:
            obj(item["binding"], ("type", "count", "offset"))
            if item["binding"]["type"] != BINDING_CALIBRATED_COUNT:
                raise Rejected("未知通道绑定类型")
            count = token(item["binding"]["count"], "count")
            offset = token(item["binding"]["offset"], "offset")
            if count == offset:
                raise Rejected("原始计数与校准偏移不能是同一通道")
            spec["binding"] = {"type": BINDING_CALIBRATED_COUNT,
                               "count": count, "offset": offset}
        channels.append(spec)
        declared.add(name)
    if len(channels) != len(declared):
        raise Rejected("特征通道不能重复")
    sources = [source for spec in channels if "binding" in spec
               for source in (spec["binding"]["count"], spec["binding"]["offset"])]
    if set(sources) & declared:
        raise Rejected("绑定来源通道不能与特征通道同名")
    if len(sources) != len(set(sources)):
        raise Rejected("绑定来源通道不能重复")
    return artifacts.seal(db, "contract", {"name": token(payload["name"], "name"), "channels": channels})
