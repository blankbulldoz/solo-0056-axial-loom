#!/usr/bin/env bash
# R009 短窗口归因诊断 · 一键复现
# 用法： bash diagnostics/r009/run.sh
# 可选环境变量：
#   PYTHON   指定 Python 解释器（项目要求 >=3.12；默认自动探测 python3.12 / uv 安装的 3.12 / python3）
#   PORT     真实服务端口（默认 8761）
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$DIR/../.." && pwd)"
cd "$REPO_ROOT"

if [ -z "${PYTHON:-}" ]; then
  if command -v python3.12 >/dev/null 2>&1; then
    PYTHON="python3.12"
  elif [ -x "$HOME/.local/share/uv/python/cpython-3.12-linux-aarch64-gnu/bin/python3.12" ]; then
    PYTHON="$HOME/.local/share/uv/python/cpython-3.12-linux-aarch64-gnu/bin/python3.12"
  else
    PYTHON="python3"
  fi
fi
export PYTHONPATH="$REPO_ROOT${PYTHONPATH:+:$PYTHONPATH}"
PORT="${PORT:-8761}"
DB="$DIR/work/r009.sqlite3"

echo "== R009 复现 =="
echo "PYTHON=$PYTHON ($("$PYTHON" -c 'import sys;print(sys.version.split()[0])'))"
echo "REPO_ROOT=$REPO_ROOT PORT=$PORT"

# 0) 语法编译检查（含诊断脚本）
"$PYTHON" -m compileall -q axial examples diagnostics/r009

# 1) 干净建库：演示数据 + 锚点输入 -> 两契约 -> 两数据集 -> 两训练完成 -> 两制品 -> line/bench 发布
"$PYTHON" "$DIR/build.py"

# 2) 用项目真实入口启动独立服务进程（python -m axial），回放与诊断都走 HTTP
"$PYTHON" -m axial --port "$PORT" --db "$DB" >"$DIR/work/server.log" 2>&1 &
SERVER_PID=$!
cleanup() { kill "$SERVER_PID" 2>/dev/null || true; wait "$SERVER_PID" 2>/dev/null || true; }
trap cleanup EXIT

BASE="http://127.0.0.1:$PORT"

# 3) 主诊断：probe 双契约、清单批量回放、复核、2x2 归因、证据落盘
"$PYTHON" "$DIR/diagnose.py" --base-url "$BASE"

# 4) 独立客户端进程再次回放同一份清单（原始 HTTP 证据）
"$PYTHON" "$DIR/replay_manifest.py" --base-url "$BASE" --lane line  --epoch 1 --expect 200 \
  --out "$DIR/evidence/cli-replay-long.json"
"$PYTHON" "$DIR/replay_manifest.py" --base-url "$BASE" --lane bench --epoch 1 --expect 422 \
  --out "$DIR/evidence/cli-replay-short.json"

# 5) 断言式复查
"$PYTHON" "$DIR/verify.py"

cp "$DIR/work/server.log" "$DIR/evidence/server-standalone.log"
echo "== 完成。证据目录：$DIR/evidence =="
