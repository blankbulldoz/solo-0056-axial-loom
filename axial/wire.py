import json
import math
import re
from hashlib import sha256

from .faults import Rejected


def obj(value, keys, optional=()):
    if not isinstance(value, dict) or set(keys) - value.keys() or value.keys() - set(keys) - set(optional):
        raise Rejected(f"字段不符合契约，需要 {', '.join(keys)}")
    return value


def integer(value, field, low=0, high=10**9):
    if type(value) is not int or not low <= value <= high:
        raise Rejected(f"{field} 需要介于 {low} 与 {high} 的整数")
    return value


def number(value, field, low=-1e6, high=1e6):
    if type(value) not in (int, float) or not low <= value <= high or not math.isfinite(value):
        raise Rejected(f"{field} 需要介于 {low} 与 {high} 的有限数值")
    return float(value)


def token(value, field):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", value):
        raise Rejected(f"{field} 需要由字母、数字、下划线或连字符组成的标识")
    return value


def rows(value, limit, field):
    if not isinstance(value, list) or not 1 <= len(value) <= limit:
        raise Rejected(f"{field} 需要包含 1 至 {limit} 条记录")
    return value


def encode(document):
    return json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def identity(namespace, document):
    return f"{namespace}-{sha256(encode(document).encode()).hexdigest()}"


def decode(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("重复字段")
            result[key] = value
        return result

    def invalid(_value):
        raise ValueError("非法数值")

    try:
        return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)
    except (ValueError, RecursionError) as exc:
        raise Rejected("需要语法有效且字段唯一的 JSON", status=400) from exc
