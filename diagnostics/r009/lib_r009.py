"""R009 短窗口归因诊断的共享工具。

只使用 Python 标准库 + 仓库自身的 axial 包（评分函数与制品结构与生产一致）。
所有证据文件由 build.py / diagnose.py / verify.py 写出到 evidence/。
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DIR = Path(__file__).resolve().parent
REPO_ROOT = DIR.parents[1]
INPUTS = DIR / "inputs"
EVIDENCE = DIR / "evidence"
WORK = DIR / "work"
MANIFEST_PATH = DIR / "manifest.json"
EXPERIMENT_PATH = DIR / "experiment.json"
ANCHORS_PATH = INPUTS / "anchors.json"
DB_PATH = WORK / "r009.sqlite3"

for path in (EVIDENCE, WORK):
    path.mkdir(parents=True, exist_ok=True)


def load_json(path: Path):
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")


def manifest_requests():
    return load_json(MANIFEST_PATH)["requests"]


def wire_samples(requests) -> list[dict]:
    """把带元数据的清单投影成 POST /api/infer、/api/probe 接受的线上形状。"""
    return [{"asset": item["asset"], "tick": item["tick"], "knowledge": item["knowledge"]}
            for item in requests]


class HttpError(RuntimeError):
    def __init__(self, status: int, body):
        super().__init__(f"HTTP {status}: {body}")
        self.status = status
        self.body = body


class Client:
    """极简 JSON HTTP 客户端，行为对齐 examples/connection.py 的 call()。"""

    def __init__(self, base_url: str, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def request(self, path: str, payload=None, *, expected=200):
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self.base_url + path, data=data,
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
                status = response.status
                content_type = response.headers.get_content_type()
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            status = exc.code
            content_type = exc.headers.get_content_type() if exc.headers else ""
        body = json.loads(raw.decode("utf-8")) if content_type == "application/json" else raw.decode("utf-8")
        if status != expected:
            raise HttpError(status, body)
        return body

    def get(self, path: str):
        return self.request(path, None, expected=200)

    def post(self, path: str, payload, *, expected=200):
        return self.request(path, payload, expected=expected)

    def wait_ready(self, timeout: float = 40.0) -> None:
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            try:
                self.get("/api/catalog")
                return
            except Exception as exc:  # 服务尚未起来
                last = exc
                time.sleep(0.25)
        raise RuntimeError(f"服务在 {timeout}s 内未就绪: {last}")


def decision(probability: float, threshold: float) -> int:
    """与 axial.prediction.compute 完全相同的判定规则：p >= threshold。"""
    return int(probability >= threshold)


def alert_count(rows: list[dict], model_key: str, threshold_key: str) -> int:
    return sum(row[model_key][threshold_key] for row in rows)


def shapley_and_orders(common_rows: list[dict], t0: float, t1: float) -> dict:
    """在共同可评分集合上做 模型(L->S) x 阈值(t0->t1) 的 2x2 顺序归因。

    每个 common_row 含:
      p_long / p_short  -> 两个真实制品在各自契约选中向量上的概率
    四个格子的二元告警由 decision() 得到。
    """
    cells = {}
    for row in common_rows:
        cells[row["id"]] = {
            "L_t0": decision(row["p_long"], t0),
            "L_t1": decision(row["p_long"], t1),
            "S_t0": decision(row["p_short"], t0),
            "S_t1": decision(row["p_short"], t1),
        }
    totals = {key: sum(value[key] for value in cells.values())
              for key in ("L_t0", "L_t1", "S_t0", "S_t1")}

    # 顺序 A：先切模型（阈值保持 t0），再在短模型上切阈值
    order_model_first = [
        {"step": "model_L_to_S_at_t0", "from": totals["L_t0"], "to": totals["S_t0"],
         "delta": totals["S_t0"] - totals["L_t0"]},
        {"step": "threshold_t0_to_t1_on_short", "from": totals["S_t0"], "to": totals["S_t1"],
         "delta": totals["S_t1"] - totals["S_t0"]},
    ]
    # 顺序 B：先切阈值（在长模型上），再在新阈值下切模型
    order_threshold_first = [
        {"step": "threshold_t0_to_t1_on_long", "from": totals["L_t0"], "to": totals["L_t1"],
         "delta": totals["L_t1"] - totals["L_t0"]},
        {"step": "model_L_to_S_at_t1", "from": totals["L_t1"], "to": totals["S_t1"],
         "delta": totals["S_t1"] - totals["L_t1"]},
    ]
    net = totals["S_t1"] - totals["L_t0"]
    assert sum(step["delta"] for step in order_model_first) == net
    assert sum(step["delta"] for step in order_threshold_first) == net

    # Shapley / 两序平均（两因子博弈的精确 Shapley 值）
    phi_model = 0.5 * ((totals["S_t0"] - totals["L_t0"]) + (totals["S_t1"] - totals["L_t1"]))
    phi_threshold = 0.5 * ((totals["L_t1"] - totals["L_t0"]) + (totals["S_t1"] - totals["S_t0"]))
    interaction = (totals["S_t1"] - totals["S_t0"]) - (totals["L_t1"] - totals["L_t0"])

    per_request = []
    for row_id, cell in cells.items():
        per_request.append({
            "id": row_id,
            "cell": cell,
            # 该请求在两种顺序下分别把净变化记到哪个因子上（单请求层面）
            "order_model_first": {
                "model_delta": cell["S_t0"] - cell["L_t0"],
                "threshold_delta": cell["S_t1"] - cell["S_t0"],
            },
            "order_threshold_first": {
                "threshold_delta": cell["L_t1"] - cell["L_t0"],
                "model_delta": cell["S_t1"] - cell["L_t1"],
            },
        })

    return {
        "thresholds": {"baseline": t0, "trial": t1},
        "alert_totals": totals,
        "net_trial_vs_baseline": net,
        "order_model_first": order_model_first,
        "order_threshold_first": order_threshold_first,
        "shapley": {"model_window_factor": phi_model, "threshold_factor": phi_threshold,
                    "sum": phi_model + phi_threshold},
        "interaction_count": interaction,
        "order_dependent": (
            order_model_first[0]["delta"] != order_threshold_first[1]["delta"]
            or order_model_first[1]["delta"] != order_threshold_first[0]["delta"]),
        "per_request": per_request,
    }


def import_prediction():
    """延迟导入 axial.prediction，保证脚本从仓库根运行时可解析。"""
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from axial import prediction  # noqa: WPS433
    return prediction
