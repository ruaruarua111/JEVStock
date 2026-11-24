#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
profile="${1:-fixture}"
if [[ "$profile" != fixture && "$profile" != live ]]; then
  echo 'Usage: bash scripts/start.sh fixture|live' >&2
  exit 2
fi
if [[ ! -x .venv/bin/python ]]; then
  echo '请先运行 bash scripts/bootstrap.sh' >&2
  exit 1
fi
export PYTHONPATH="$PWD/src"
export HF_HOME="$PWD/.cache/huggingface"
export JEVSTOCK_PROFILE="$profile"
export STREAMLIT_BROWSER_GATHER_USAGE_STATS=false
mkdir -p runtime
if [[ ! -f data/demo/snapshot.json ]]; then
  .venv/bin/python -m jevstock.cli init-demo
fi
.venv/bin/python -m jevstock.cli serve --profile "$profile" >"runtime/server-$profile.log" 2>&1 &
server_pid=$!
api_pid=''
ui_pid=''
cleanup() {
  kill "$server_pid" 2>/dev/null || true
  if [[ -n "$api_pid" ]]; then kill "$api_pid" 2>/dev/null || true; fi
  if [[ -n "$ui_pid" ]]; then kill "$ui_pid" 2>/dev/null || true; fi
}
trap cleanup EXIT INT TERM
export JEVSTOCK_SERVER_PID="$server_pid"
.venv/bin/python -m jevstock.cli api --profile "$profile" --port 8000 >runtime/api.log 2>&1 &
api_pid=$!
.venv/bin/python -m streamlit run app.py --server.address 127.0.0.1 --server.port 8501 --server.headless true --browser.gatherUsageStats false >runtime/ui.log 2>&1 &
ui_pid=$!
echo '界面正在启动：http://127.0.0.1:8501；日志：runtime/ui.log'
if ! .venv/bin/python scripts/wait_server.py "$profile"; then
  echo '推理服务尚未就绪；界面仍可查看已保存的研究报告。' >&2
fi
if ! kill -0 "$api_pid" 2>/dev/null; then
  echo '业务 API 未能启动，请查看 runtime/api.log；事件决策页面需要该服务。' >&2
fi
wait "$ui_pid"
