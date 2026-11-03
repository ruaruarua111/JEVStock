#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export JEVSTOCK_PROFILE="${1:-fixture}"
export JEVSTOCK_FAST_URL="http://127.0.0.1:${2:-8765}/v1/"
export JEVSTOCK_SLOW_URL="$JEVSTOCK_FAST_URL"
export PYTHONPATH="$PWD/src"
exec .venv/bin/python -m streamlit run app.py --server.address 127.0.0.1 --server.port 8501 --server.headless true --browser.gatherUsageStats false
