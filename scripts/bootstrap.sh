#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PIP_CACHE_DIR="$PWD/.cache/pip"
export HF_HOME="$PWD/.cache/huggingface"
mkdir -p .cache runtime
if [[ ! -x .venv/bin/python ]]; then
  python3 -m venv --without-pip .venv
fi
if ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
  python3 - <<'PY'
from urllib.request import urlopen
from pathlib import Path
Path('.cache/get-pip.py').write_bytes(urlopen('https://bootstrap.pypa.io/get-pip.py', timeout=60).read())
PY
  .venv/bin/python .cache/get-pip.py --disable-pip-version-check
fi
constraints=()
if [[ -f requirements.lock.txt ]]; then constraints=(-c requirements.lock.txt); fi
.venv/bin/python -m pip install --disable-pip-version-check "${constraints[@]}" -e '.[dev]'
if [[ "${1:-}" == "--models" ]]; then
  bash scripts/install_models.sh
fi
.venv/bin/python -m jevstock.cli doctor
