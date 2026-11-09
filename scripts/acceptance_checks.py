"""Run the complete software checks and bind their result to source file hashes."""

import argparse
import hashlib
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from jevstock.config import ROOT


def fingerprint():
    paths = [
        ROOT / p
        for p in ("app.py", "pyproject.toml", "jevstock.toml", "requirements.lock.txt", "run-wsl.ps1")
    ]
    for folder in ("src", "tests", "scripts", "skills", "data/demo", "data/evaluation", ".streamlit"):
        paths.extend(
            p
            for p in (ROOT / folder).rglob("*")
            if p.is_file()
            and p.suffix in {".py", ".sh", ".ps1", ".toml", ".md", ".json"}
            and "__pycache__" not in p.parts
            and ".egg-info" not in str(p)
        )
    return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(paths)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "runtime/acceptance")
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    before = fingerprint()
    commands = [
        [sys.executable, "-m", "pytest", "-q", f"--junitxml={out / 'pytest.xml'}"],
        [str(ROOT / ".venv/bin/ruff"), "check", "app.py", "src", "tests", "scripts"],
        [str(ROOT / ".venv/bin/ruff"), "format", "--check", "app.py", "src", "tests", "scripts"],
        [sys.executable, "-m", "pip", "check"],
        ["bash", "-n", "scripts/start.sh"],
        ["bash", "-n", "scripts/bootstrap.sh"],
        ["bash", "-n", "scripts/install_models.sh"],
    ]
    report = {"started_at": datetime.now(UTC).isoformat(), "commands": [], "source_sha256": before}
    for index, command in enumerate(commands):
        start = time.monotonic()
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=900, check=False)
        log = result.stdout + result.stderr
        (out / f"check-{index}.txt").write_text(log, encoding="utf-8")
        row = {
            "command": command,
            "exit_code": result.returncode,
            "elapsed_s": round(time.monotonic() - start, 3),
            "output": log,
        }
        report["commands"].append(row)
        print(
            json.dumps({"check": index, "exit_code": result.returncode, "elapsed_s": row["elapsed_s"]}),
            flush=True,
        )
    report["source_unchanged"] = before == fingerprint()
    report["passed"] = report["source_unchanged"] and all(r["exit_code"] == 0 for r in report["commands"])
    report["finished_at"] = datetime.now(UTC).isoformat()
    (out / "checks.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
