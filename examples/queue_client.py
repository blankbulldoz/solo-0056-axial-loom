"""单样本排队入口的并发客户端辅助（仅标准库）。

每个 job 是完整的 ``POST /api/score`` 请求体；返回 ``(http_status, body)``
列表，顺序与 jobs 一致。缺输入（422）与超时（504）同样返回解析后的 JSON，
由调用方按 ``outcome`` 分类，而不是抛异常。
"""

import json
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def post_score(origin, job, timeout=20):
    request = Request(origin + "/api/score", data=json.dumps(job).encode(),
                      headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read())
    except HTTPError as exc:
        return exc.code, json.loads(exc.read())


def outcome_of(status, body):
    """从成功体或 Rejected 错误体中取出票据结果类别。"""
    if isinstance(body, dict):
        if body.get("outcome"):
            return body["outcome"]
        details = body.get("details")
        if isinstance(details, dict) and details.get("outcome"):
            return details["outcome"]
    return f"http-{status}"


def score_concurrent(origin, jobs, *, barrier=True):
    """用屏障让所有请求尽量同时发出，制造重叠到达。"""
    gate = threading.Barrier(len(jobs)) if barrier and len(jobs) > 1 else None
    outcomes = [None] * len(jobs)

    def worker(index, job):
        if gate is not None:
            gate.wait()
        outcomes[index] = post_score(origin, job)

    threads = [threading.Thread(target=worker, args=(index, job), daemon=True)
               for index, job in enumerate(jobs)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    return outcomes
