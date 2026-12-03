"""模型制品交接：训练机导出交接包，现场工作站核验来源并登记候选。

交接包只携带三类允许离站的内容：模型制品、输入契约、允许留档的验证摘要。
训练样本、标签明细、信号库与训练数据库永远不进入包内。

来源核验采用 HMAC-SHA256  attestation：训练机用本机来源密钥对包体规范编码签名，
工作站只信任通过 ``/api/handoff/trust`` 登记过的来源密钥。包内所有身份都是
内容哈希（见 :mod:`axial.wire`），导入时逐项重算；签名把这些内容与来源绑定。

候选状态分三层，互不混淆：

1. ``candidate`` 已登记：包可解析、核心部件齐备，候选制品已入库；
2. ``source_verified`` 已核验交接来源：内容身份/引用/摘要绑定全部一致，
   且 attestation 用工作站信任锚中的密钥验证通过；
3. 可发布：候选来源已核验，且模型留出准确率满足目标通道下限，
   之后仍走既有 ``/api/publish`` 的通道与预期代校验。
"""

import argparse
import hmac
import json
import secrets
import sys
import time
from hashlib import sha256
from pathlib import Path

from . import artifacts, lanes
from .faults import Rejected
from .wire import encode, identity, obj, token

FORMAT = "axial-handoff-package/1"
SUMMARY_KIND = "axial-validation-summary/1"
DEFAULT_SOURCE = "training-room"

# 明确不允许进入交接包的内容，导出时写入 manifest，核验/演示时据此检查。
EXCLUDED_PARTS = ["signals", "labels", "training_samples", "label_revisions",
                  "dataset_rows", "run_detail", "source_database"]


def now():
    return int(time.time())


def canonical(document):
    """与 artifacts 身份一致的规范 JSON 编码。"""
    return encode(document)


def package_id_of(body):
    return f"handoff-{sha256(canonical(body).encode()).hexdigest()}"


def strip_id(item):
    return {key: value for key, value in item.items() if key != "id"}


def unwrap(payload):
    """接受裸交接包，也接受 ``{"package": {...}}`` 包装。"""
    if isinstance(payload, dict) and payload.get("format") == FORMAT:
        return payload
    if isinstance(payload, dict) and isinstance(payload.get("package"), dict):
        return payload["package"]
    return payload


# ---------------------------------------------------------------- 信任锚

def trust_register(db, payload):
    """工作站登记一个训练来源的签名密钥（带外交换的信任锚）。"""
    obj(payload, ("source_id", "key_id", "secret"), ("label",))
    source_id = token(payload["source_id"], "source_id")
    key_id = token(payload["key_id"], "key_id")
    secret = payload["secret"]
    if not isinstance(secret, str) or not 8 <= len(secret) <= 256 or not all(
            ch.isalnum() or ch in "_-" for ch in secret):
        raise Rejected("信任密钥需要 8 至 256 位字母、数字、下划线或连字符")
    label = payload.get("label", "")
    if not isinstance(label, str) or len(label) > 120:
        raise Rejected("来源备注不能超过 120 字")
    prior = db.execute("SELECT secret FROM handoff_trust WHERE source_id=? AND key_id=?",
                       (source_id, key_id)).fetchone()
    if prior is not None:
        if prior["secret"] != secret:
            raise Rejected("来源密钥编号已经登记为其他密钥", status=409)
        return {"trusted": True, "idempotent": True, "source_id": source_id,
                "key_id": key_id, "label": label}
    db.execute("INSERT INTO handoff_trust VALUES (?, ?, ?, ?, ?)",
               (source_id, key_id, secret, label, now()))
    return {"trusted": True, "idempotent": False, "source_id": source_id,
            "key_id": key_id, "label": label}


def list_trust(db):
    rows = db.execute("SELECT source_id, key_id, secret, label, trusted_at FROM handoff_trust "
                      "ORDER BY trusted_at DESC, rowid DESC").fetchall()
    return [{"id": f"{row['source_id']}/{row['key_id']}", "source_id": row["source_id"],
             "key_id": row["key_id"], "label": row["label"], "trusted_at": row["trusted_at"],
             "secret_preview": f"{row['secret'][:4]}…{row['secret'][-2:]}" if len(row["secret"]) > 8 else "••••"}
            for row in rows]


def _trust_secret(db, source_id, key_id):
    if not source_id or not key_id:
        return None
    row = db.execute("SELECT secret FROM handoff_trust WHERE source_id=? AND key_id=?",
                     (source_id, key_id)).fetchone()
    return row["secret"] if row is not None else None


# ---------------------------------------------------------------- 导出

def _local_signing_key(db, source_id):
    """训练机为本来源持有（或首次创建）的签名密钥。"""
    row = db.execute("SELECT key_id, secret FROM handoff_keys WHERE source_id=?",
                     (source_id,)).fetchone()
    if row is not None:
        return {"key_id": row["key_id"], "secret": row["secret"]}
    key = {"key_id": "sk-" + secrets.token_hex(6), "secret": secrets.token_hex(24)}
    db.execute("INSERT INTO handoff_keys VALUES (?, ?, ?, ?)",
               (source_id, key["key_id"], key["secret"], now()))
    return key


def export_package(db, payload):
    """从训练机已登记模型构造交接包；不读取任何样本、标签或信号表。"""
    obj(payload, ("model",), ("source_id",))
    model_id = token(payload["model"], "model")
    model = artifacts.find(db, "model", model_id)
    contract = artifacts.find(db, "contract", model["contract"])
    source_id = token(payload.get("source_id") or DEFAULT_SOURCE, "source_id")
    key = _local_signing_key(db, source_id)

    summary = {
        "kind": SUMMARY_KIND,
        "model_id": model["id"],
        "contract_id": contract["id"],
        "threshold": model["threshold"],
        "metrics": model["validation"],
        "archival_scope": "holdout-aggregate-metrics-only",
        "included": ["model-parameters", "input-contract", "validation-metrics"],
        "excluded_detail": ["training-samples", "label-revisions", "signal-observations",
                            "training-run-detail", "source-database"],
    }
    source = {
        "source_id": source_id,
        "key_id": key["key_id"],
        "issued_at": now(),
        "origin": {
            "model_id": model["id"],
            "contract_id": contract["id"],
            "run_id": model.get("run"),
            "dataset_id": model.get("dataset"),
            "algorithm": model.get("algorithm"),
        },
    }
    body = {
        "format": FORMAT,
        "source": source,
        "parts": {"contract": contract, "model": model, "validation_summary": summary},
        "manifest": {"included": ["contract", "model", "validation_summary"],
                     "excluded": EXCLUDED_PARTS},
    }
    package_id = package_id_of(body)
    signed = {**body, "package_id": package_id}
    signature = hmac.new(key["secret"].encode(), canonical(signed).encode(), sha256).hexdigest()
    package = {**signed, "attestation": {
        "alg": "hmac-sha256", "key_id": key["key_id"], "signature": signature}}

    db.execute("INSERT INTO handoff_exports VALUES (?, ?, ?, ?, ?, ?, ?)",
                (package_id, source_id, key["key_id"], model["id"], contract["id"],
                 now(), encode(package)))
    return {
        "package": package,
        "package_id": package_id,
        "model_id": model["id"],
        "contract_id": contract["id"],
        # 带外信任材料：真实部署中通过独立渠道交给工作站登记，不随包内通道分发。
        "trust_anchor": {"source_id": source_id, "key_id": key["key_id"], "secret": key["secret"]},
    }


def list_exports(db):
    rows = db.execute("SELECT package_id, source_id, key_id, model_id, contract_id, created_at "
                      "FROM handoff_exports ORDER BY rowid DESC LIMIT 50").fetchall()
    return [{"id": row["package_id"], "package_id": row["package_id"], "source_id": row["source_id"],
             "key_id": row["key_id"], "model_id": row["model_id"], "contract_id": row["contract_id"],
             "created_at": row["created_at"]} for row in rows]


# ---------------------------------------------------------------- 核验

def verify_package(package, trust_secret):
    """对包做全部可在工作站本地完成的核验，返回逐项布尔结果。"""
    checks = {}
    source = package.get("source") if isinstance(package.get("source"), dict) else {}
    attestation = package.get("attestation") if isinstance(package.get("attestation"), dict) else {}
    parts = package.get("parts") if isinstance(package.get("parts"), dict) else {}
    contract = parts.get("contract") if isinstance(parts.get("contract"), dict) else None
    model = parts.get("model") if isinstance(parts.get("model"), dict) else None
    summary = parts.get("validation_summary") if isinstance(parts.get("validation_summary"), dict) else None

    checks["format"] = package.get("format") == FORMAT

    signed = {key: value for key, value in package.items() if key != "attestation"}
    declared_package_id = signed.get("package_id")
    body_without_id = {key: value for key, value in signed.items() if key != "package_id"}
    checks["envelope_id"] = (isinstance(declared_package_id, str)
                             and declared_package_id == package_id_of(body_without_id))

    checks["source_shape"] = isinstance(source.get("source_id"), str) and bool(source["source_id"]) \
        and isinstance(source.get("key_id"), str) and bool(source["key_id"])
    checks["key_match"] = bool(attestation.get("key_id")) and attestation.get("key_id") == source.get("key_id")
    checks["trust_anchor"] = trust_secret is not None

    signature_ok = False
    if trust_secret is not None and isinstance(attestation.get("signature"), str):
        expected = hmac.new(trust_secret.encode(), canonical(signed).encode(), sha256).hexdigest()
        signature_ok = hmac.compare_digest(expected, attestation["signature"])
    checks["signature"] = signature_ok

    checks["contract_identity"] = bool(contract and isinstance(contract.get("id"), str)
                                        and contract["id"] == identity("contract", strip_id(contract)))
    checks["model_identity"] = bool(model and isinstance(model.get("id"), str)
                                    and model["id"] == identity("model", strip_id(model)))
    checks["contract_reference"] = bool(model and contract and model.get("contract") == contract.get("id"))
    checks["summary_binding"] = bool(summary and model and contract
                                     and summary.get("kind") == SUMMARY_KIND
                                     and summary.get("model_id") == model.get("id")
                                     and summary.get("contract_id") == contract.get("id")
                                     and summary.get("metrics") == model.get("validation"))

    integrity_keys = ("format", "envelope_id", "contract_identity", "model_identity",
                      "contract_reference", "summary_binding")
    integrity_ok = all(checks[key] for key in integrity_keys)
    source_verified = integrity_ok and all(
        checks[key] for key in ("source_shape", "key_match", "trust_anchor", "signature"))
    return {"checks": checks, "integrity_ok": integrity_ok, "source_verified": source_verified,
            "source_id": source.get("source_id") if isinstance(source.get("source_id"), str) else None,
            "key_id": attestation.get("key_id") if isinstance(attestation.get("key_id"), str) else None}


def validate_contract_part(contract):
    """交接包内契约必须满足与 /api/contracts 相同的形状与通道规则。"""
    if not isinstance(contract, dict) or not isinstance(contract.get("name"), str):
        raise Rejected("交接包中的输入契约缺少名称", status=422)
    token(contract["name"], "契约名称")
    channels = contract.get("channels")
    if not isinstance(channels, list) or not 1 <= len(channels) <= 12:
        raise Rejected("交接包中的输入契约需要 1 至 12 个通道", status=422)
    names = []
    for item in channels:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or \
                type(item.get("window")) is not int or not 1 <= item["window"] <= 100000:
            raise Rejected("交接包中的契约通道格式无效", status=422)
        token(item["name"], "通道")
        names.append(item["name"])
    if len(names) != len(set(names)):
        raise Rejected("交接包中的特征通道不能重复", status=422)


def validate_model_part(model):
    if not isinstance(model, dict) or not isinstance(model.get("weights"), list) or \
            not isinstance(model.get("stats"), dict) or not isinstance(model.get("validation"), dict):
        raise Rejected("交接包中的模型制品缺少权重、统计量或验证摘要", status=422)
    if len(model["weights"]) != len(model["stats"].get("centers", [])) or \
            len(model["weights"]) != len(model["stats"].get("scales", [])):
        raise Rejected("交接包中的模型参数与输入维度不一致", status=422)


# ---------------------------------------------------------------- 导入

def _insert_attempt(db, package, outcome, source_verified, checks, reason, *,
                    model_id=None, contract_id=None):
    attempt_id = "imp-" + secrets.token_hex(8)
    source = package.get("source") if isinstance(package, dict) and isinstance(package.get("source"), dict) else {}
    parts = package.get("parts") if isinstance(package, dict) and isinstance(package.get("parts"), dict) else {}
    model = parts.get("model") if isinstance(parts.get("model"), dict) else {}
    contract = parts.get("contract") if isinstance(parts.get("contract"), dict) else {}
    db.execute("INSERT INTO handoff_imports VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
               (attempt_id, package.get("package_id") if isinstance(package, dict) else None,
                source.get("source_id"),
                (package.get("attestation") or {}).get("key_id") if isinstance(package.get("attestation"), dict) else None,
                model_id if model_id is not None else (model.get("id") if isinstance(model, dict) else None),
                contract_id if contract_id is not None else (contract.get("id") if isinstance(contract, dict) else None),
                outcome, 1 if source_verified else 0, encode(checks), reason, now(),
                encode(package) if isinstance(package, dict) else encode({"raw": str(package)[:2000]})))
    return attempt_id


def log_rejected(storage, payload, exc):
    """导入在事务中被拒绝后，由 API 层在独立事务里补记失败尝试，留下可复查状态。"""
    try:
        package = unwrap(payload)
        checks = {}
        if isinstance(exc.details, dict) and isinstance(exc.details.get("checks"), dict):
            checks = exc.details["checks"]
        with storage.transaction(write=True) as db:
            _insert_attempt(db, package if isinstance(package, dict) else {},
                            "rejected", False, checks, str(exc))
    except Exception:
        # 失败日志本身不能掩盖原始拒绝。
        pass


def import_package(db, payload):
    package = unwrap(payload)
    if not isinstance(package, dict):
        raise Rejected("交接包必须是 JSON 对象", status=422)
    if package.get("format") != FORMAT:
        raise Rejected("不是轴谱模型交接包（格式标识不符）", status=422,
                       details={"expected": FORMAT, "actual": package.get("format")})
    parts = package.get("parts")
    if not isinstance(parts, dict) or not all(isinstance(parts.get(key), dict)
                                              for key in ("contract", "model", "validation_summary")):
        raise Rejected("交接包必须同时包含模型、输入契约和验证摘要", status=422)

    source = package.get("source") if isinstance(package.get("source"), dict) else {}
    attestation = package.get("attestation") if isinstance(package.get("attestation"), dict) else {}
    trust_secret = _trust_secret(db, source.get("source_id"), attestation.get("key_id"))
    verdict = verify_package(package, trust_secret)
    checks = verdict["checks"]

    contract = parts["contract"]
    model = parts["model"]
    summary = parts["validation_summary"]
    validate_contract_part(contract)
    validate_model_part(model)

    # 契约是向量顺序的解释锚：内容与编号/引用不一致属于不可恢复的失败，整包拒绝并留痕。
    if not checks["contract_identity"]:
        raise Rejected("交接包中的输入契约内容与编号不一致，拒绝登记候选", status=422,
                       details={"checks": checks,
                                "declared_contract": contract.get("id"),
                                "canonical_contract": identity("contract", strip_id(contract))})
    if not checks["contract_reference"]:
        raise Rejected("交接包中模型引用的契约与随包契约不是同一份", status=422,
                       details={"checks": checks, "model_contract": model.get("contract"),
                                "bundled_contract": contract.get("id")})

    # 以内容身份落库：即使包内声明的模型编号过期（例如只改了准确率的篡改包），
    # 也按实际内容得到规范身份，绝不把不一致文档挂在原编号下。
    stored_contract = artifacts.seal(db, "contract", strip_id(contract))
    stored_model = artifacts.seal(db, "model", strip_id(model))
    model_id = stored_model["id"]
    contract_id = stored_contract["id"]
    source_id = verdict["source_id"]
    key_id = verdict["key_id"]
    source_verified = verdict["source_verified"]

    previous = db.execute("SELECT import_count FROM handoff_candidates WHERE model_id=?",
                          (model_id,)).fetchone()
    duplicate = previous is not None
    if duplicate:
        count = previous["import_count"] + 1
        db.execute("UPDATE handoff_candidates SET contract_id=?, package_id=?, source_id=?, key_id=?, "
                   "source_verified=?, checks=?, import_count=?, last_received_at=? WHERE model_id=?",
                   (contract_id, package.get("package_id"), source_id, key_id,
                    1 if source_verified else 0, encode(checks), count, now(), model_id))
    else:
        count = 1
        db.execute("INSERT INTO handoff_candidates VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (model_id, contract_id, package.get("package_id"), source_id, key_id,
                    1 if source_verified else 0, encode(checks), 1, now(), now()))

    attempt_id = _insert_attempt(db, package, "accepted", source_verified, checks, None,
                                 model_id=model_id, contract_id=contract_id)
    return {
        "outcome": "accepted",
        "attempt_id": attempt_id,
        "duplicate": duplicate,
        "import_count": count,
        "package_id": package.get("package_id"),
        "model_id": model_id,
        "contract_id": contract_id,
        "declared_model_id": model.get("id"),
        "source_id": source_id,
        "key_id": key_id,
        "integrity_ok": verdict["integrity_ok"],
        "source_verified": source_verified,
        "checks": checks,
        "publish": publish_state(db, model_id),
        "message": ("交接来源已核验，候选满足内容与签名要求" if source_verified
                    else "包已登记为候选，但交接来源未通过核验，不能发布到生产通道"),
    }


# ---------------------------------------------------------------- 查询

def candidate_for_model(db, model_id):
    return db.execute("SELECT * FROM handoff_candidates WHERE model_id=?", (model_id,)).fetchone()


def _publish_state_for(accuracy, source_verified):
    return {name: {"minimum_accuracy": minimum, "accuracy": accuracy,
                   "accuracy_ok": accuracy >= minimum,
                   "source_verified": bool(source_verified),
                   "publishable": bool(source_verified) and accuracy >= minimum}
            for name, minimum in lanes.MIN_ACCURACY.items()}


def publish_state(db, model_id):
    model = artifacts.find(db, "model", model_id)
    candidate = candidate_for_model(db, model_id)
    verified = candidate is not None and bool(candidate["source_verified"])
    return _publish_state_for(model["validation"]["accuracy"], verified)


def list_candidates(db):
    rows = db.execute(
        "SELECT c.*, m.document AS model_document FROM handoff_candidates c "
        "LEFT JOIN artifacts m ON m.kind='model' AND m.id=c.model_id "
        "ORDER BY c.last_received_at DESC, c.rowid DESC").fetchall()
    result = []
    for row in rows:
        accuracy = None
        if row["model_document"]:
            accuracy = json.loads(row["model_document"]).get("validation", {}).get("accuracy")
        result.append({"id": row["model_id"], "model_id": row["model_id"],
                       "contract_id": row["contract_id"], "package_id": row["package_id"],
                       "source_id": row["source_id"], "key_id": row["key_id"],
                       "source_verified": bool(row["source_verified"]),
                       "import_count": row["import_count"],
                       "accuracy": accuracy,
                       "first_received_at": row["first_received_at"],
                       "last_received_at": row["last_received_at"],
                       "checks": json.loads(row["checks"])})
    return result


def candidate_detail(db, model_id):
    token(model_id, "model")
    row = candidate_for_model(db, model_id)
    if row is None:
        raise Rejected("没有该交接候选；请先导入交接包", status=404)
    model = artifacts.find(db, "model", model_id)
    contract = artifacts.find(db, "contract", row["contract_id"])
    attempts = db.execute(
        "SELECT attempt_id, package_id, outcome, source_verified, reason, received_at "
        "FROM handoff_imports WHERE model_id=? ORDER BY rowid DESC LIMIT 20", (model_id,)).fetchall()
    return {"candidate": {key: row[key] for key in row.keys()},
            "checks": json.loads(row["checks"]),
            "model": model, "contract": contract,
            "publish": _publish_state_for(model["validation"]["accuracy"], bool(row["source_verified"])),
            "imports": [dict(item) for item in attempts]}


def list_imports(db, limit=50):
    rows = db.execute("SELECT attempt_id, package_id, source_id, key_id, model_id, contract_id, "
                      "outcome, source_verified, reason, received_at FROM handoff_imports "
                      "ORDER BY rowid DESC LIMIT ?", (limit,)).fetchall()
    return [{"id": row["attempt_id"], **dict(row)} for row in rows]


def get_import(db, attempt_id):
    token(attempt_id, "attempt")
    row = db.execute("SELECT * FROM handoff_imports WHERE attempt_id=?", (attempt_id,)).fetchone()
    if row is None:
        raise Rejected("找不到该交接导入记录", status=404)
    result = dict(row)
    result["source_verified"] = bool(row["source_verified"])
    result["checks"] = json.loads(row["checks"])
    result["package"] = json.loads(row["raw"])
    del result["raw"]
    return result


def _artifact_present(db, kind, item_id):
    if not item_id:
        return False
    return db.execute("SELECT 1 FROM artifacts WHERE kind=? AND id=?", (kind, item_id)).fetchone() is not None


def lineage(db, model_id):
    """清楚说明契约/原制品来源在本站是否可查，以及未随包提供的训练明细状态。"""
    token(model_id, "model")
    model = artifacts.find(db, "model", model_id)
    candidate = candidate_for_model(db, model_id)
    contract = artifacts.find(db, "contract", model["contract"])
    run_id = model.get("run")
    dataset_id = model.get("dataset")

    def detail(kind, item_id, label):
        present = _artifact_present(db, kind, item_id)
        return {"kind": kind, "id": item_id, "label": label,
                "provided_in_package": False,
                "present_at_workstation": present,
                "query": f"/api/artifact/{kind}/{item_id}" if item_id else None,
                "message": ("本站可打开该记录" if present
                            else "交接包按约定未包含这部分训练明细，工作站数据库中也没有；"
                                 "请回到训练机通过同一编号查询，或要求训练机补发对应交接内容。")}

    return {
        "model": {"id": model["id"], "algorithm": model.get("algorithm"),
                  "source_package": candidate["package_id"] if candidate else None,
                  "source_id": candidate["source_id"] if candidate else None,
                  "source_verified": bool(candidate and candidate["source_verified"])},
        "contract": {"id": contract["id"], "name": contract.get("name"),
                     "channels": contract.get("channels"),
                     "query": f"/api/artifact/contract/{contract['id']}"},
        "training_lineage": {
            "note": "交接包只含模型、契约和聚合验证摘要；训练样本、标签明细与数据库留在训练机。",
            "run": detail("run", run_id, "训练运行明细（游标/更新过程/留出逐行）"),
            "dataset": detail("dataset", dataset_id, "冻结数据集（每行向量来源与标签来源）"),
        },
    }


# ---------------------------------------------------------------- CLI

def _cli():
    parser = argparse.ArgumentParser(description="轴谱模型制品交接包命令行")
    sub = parser.add_subparsers(dest="command", required=True)

    p_export = sub.add_parser("export", help="从训练机数据库导出交接包文件")
    p_export.add_argument("--db", required=True)
    p_export.add_argument("--model", required=True)
    p_export.add_argument("--source-id", default=DEFAULT_SOURCE)
    p_export.add_argument("--out", required=True)

    p_import = sub.add_parser("import", help="把交接包文件导入工作站数据库")
    p_import.add_argument("--db", required=True)
    p_import.add_argument("--package", required=True)

    p_trust = sub.add_parser("trust", help="登记训练来源信任密钥")
    p_trust.add_argument("--db", required=True)
    p_trust.add_argument("--source-id", required=True)
    p_trust.add_argument("--key-id", required=True)
    p_trust.add_argument("--secret", required=True)

    sub.add_parser("candidates", help="列出工作站交接候选").add_argument("--db", required=True)
    args = parser.parse_args()

    from .storage import Storage
    storage = Storage(args.db)
    if args.command == "export":
        with storage.transaction(write=True) as db:
            result = export_package(db, {"model": args.model, "source_id": args.source_id})
        Path(args.out).write_text(json.dumps(result["package"], ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已导出 {result['package_id']} -> {args.out}")
        print("请把 trust_anchor 带外登记到工作站：")
        print(json.dumps(result["trust_anchor"], ensure_ascii=False))
    elif args.command == "trust":
        with storage.transaction(write=True) as db:
            print(json.dumps(trust_register(db, {"source_id": args.source_id, "key_id": args.key_id,
                                                 "secret": args.secret}), ensure_ascii=False))
    elif args.command == "candidates":
        with storage.transaction() as db:
            print(json.dumps(list_candidates(db), ensure_ascii=False, indent=2))
    elif args.command == "import":
        raw = Path(args.package).read_text(encoding="utf-8")
        package = json.loads(raw)
        try:
            with storage.transaction(write=True) as db:
                result = import_package(db, package)
        except Rejected as exc:
            log_rejected(storage, package, exc)
            print(f"导入被拒绝：{exc}", file=sys.stderr)
            if exc.details:
                print(json.dumps(exc.details, ensure_ascii=False, indent=2), file=sys.stderr)
            raise SystemExit(1)
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    _cli()
