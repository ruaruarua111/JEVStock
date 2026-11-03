"""Record installed versions/declared licenses without reading authentication files."""

import json
import platform
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime
from importlib import metadata

from jevstock.config import MODEL_REPO, MODEL_REVISION, ROOT, codex_options
from jevstock.models import discover_codex


def main():
    packages = [
        "jevdb",
        "duckdb",
        "laya",
        "torch",
        "transformers",
        "huggingface-hub",
        "safetensors",
        "streamlit",
        "pandas",
        "fastapi",
        "uvicorn",
        "httpx",
        "pydantic",
        "jsonschema",
        "pytest",
        "ruff",
        "akshare",
        "pypdf",
    ]
    rows = []
    for name in packages:
        try:
            package = metadata.distribution(name)
            info = package.metadata
            license_text = info.get("License-Expression") or info.get("License", "not declared")
            rows.append(
                {
                    "name": name,
                    "version": package.version,
                    "declared_license": license_text.splitlines()[0][:160],
                    "license_classifiers": [
                        c for c in info.get_all("Classifier", []) if c.startswith("License")
                    ],
                    "requires": info.get_all("Requires-Dist", []),
                    "status": "installed",
                }
            )
        except metadata.PackageNotFoundError:
            rows.append({"name": name, "status": "not_installed_or_live_tested"})
    codex = discover_codex()
    cli = (
        subprocess.run(
            [codex, "--version"], capture_output=True, text=True, timeout=20, check=True
        ).stdout.strip()
        if codex
        else None
    )
    browser_packages = []
    for package in metadata.distributions(path=[str(ROOT / ".cache/browser-python")]):
        browser_packages.append({"name": package.metadata["Name"], "version": package.version})
    result = {
        "recorded_at": datetime.now(UTC).isoformat(),
        "python": sys.version,
        "platform": platform.platform(),
        "sqlite": sqlite3.sqlite_version,
        "components": rows,
        "codex_cli": cli,
        "codex_project_settings": codex_options(),
        "model_repo": MODEL_REPO,
        "model_revision": MODEL_REVISION,
        "isolated_browser_packages": browser_packages,
    }
    target = ROOT / "runtime/acceptance/components.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"output": str(target), "components": len(rows), "codex": cli}, ensure_ascii=False))


if __name__ == "__main__":
    main()
