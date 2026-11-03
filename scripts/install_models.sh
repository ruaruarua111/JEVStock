#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PIP_CACHE_DIR="$PWD/.cache/pip"
export HF_HOME="$PWD/.cache/huggingface"
.venv/bin/python -m pip install 'torch==2.9.1' --index-url https://download.pytorch.org/whl/cpu
constraints=()
if [[ -f requirements.lock.txt ]]; then constraints=(-c requirements.lock.txt); fi
.venv/bin/python -m pip install "${constraints[@]}" -e '.[models]' 'transformers>=4.55,<5'
.venv/bin/python -m jevstock.cli download-model
