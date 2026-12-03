#!/usr/bin/env python3
"""R009 真实批量入口的独立回放客户端（供复查者手工执行）。

示例：
  python3.12 -m axial --port 8761 --db diagnostics/r009/work/r009.sqlite3 &
  python3.12 diagnostics/r009/replay_manifest.py --base-url http://127.0.0.1:8761 \
      --lane line --epoch 1 --expect 200 \
      --out diagnostics/r009/evidence/cli-replay-long.json
  python3.12 diagnostics/r009/replay_manifest.py --base-url http://127.0.0.1:8761 \
      --lane bench --epoch 1 --expect 422 \
      --out diagnostics/r009/evidence/cli-replay-short.json

脚本读取固定 manifest.json，按线上形状投影 samples（仅 asset/tick/knowledge），
原样 POST 到 POST /api/infer，并把完整响应（成功批次或 422 错误信封）写入 --out。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib_r009 import (Client, HttpError, MANIFEST_PATH, load_json,  # noqa: E402
                       wire_samples, write_json)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8761")
    parser.add_argument("--lane", required=True, choices=["line", "bench"])
    parser.add_argument("--epoch", type=int, default=None,
                        help="可选 expected 发布代；R009 构建后两条通道现行代均为 1")
    parser.add_argument("--expect", type=int, default=200)
    parser.add_argument("--manifest", default=str(MANIFEST_PATH))
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    requests = load_json(Path(args.manifest))["requests"]
    payload = {"lane": args.lane, "samples": wire_samples(requests)}
    if args.epoch is not None:
        payload["expected"] = args.epoch

    client = Client(args.base_url)
    client.wait_ready()
    try:
        body = client.post("/api/infer", payload, expected=args.expect)
        status = args.expect
    except HttpError as exc:
        body = exc.body
        status = exc.status
        if status != args.expect:
            print(f"回放状态 {status} 与预期 {args.expect} 不符: {body}", file=sys.stderr)
            write_json(Path(args.out), {"http_status": status, "response": body,
                                        "request": payload})
            return 1
    out = {"http_status": status, "lane": args.lane,
           "manifest_id": load_json(Path(args.manifest))["manifest_id"],
           "request_sample_count": len(requests), "request": payload, "response": body}
    write_json(Path(args.out), out)
    if status == 200:
        print(f"[replay] {args.lane}: 200 批次 {body.get('id')} size={body.get('size')}")
    else:
        missing = body.get("details", {}).get("rows", [])
        print(f"[replay] {args.lane}: {status} 拒绝：{body.get('error')}；缺失行 {len(missing)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
