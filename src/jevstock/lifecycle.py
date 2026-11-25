"""Stop only recognized services whose working directory is this exact project."""

import os
import signal
from pathlib import Path

from .config import ROOT


def project_services() -> list[dict]:
    result = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdecimal() or int(entry.name) == os.getpid():
            continue
        try:
            if (entry / "cwd").resolve() != ROOT.resolve():
                continue
            arguments = (entry / "cmdline").read_bytes().decode().split("\0")
        except (OSError, UnicodeError):
            continue
        model = "jevstock.cli" in arguments and "serve" in arguments
        ui = ("streamlit" in arguments and "run" in arguments and "app.py" in arguments) or (
            "jevstock.cli" in arguments and "web" in arguments
        )
        api = "jevstock.cli" in arguments and "api" in arguments
        if model or ui or api:
            result.append({"pid": int(entry.name), "type": "models" if model else "api" if api else "ui"})
    return result


def stop_services() -> list[dict]:
    services = project_services()
    for service in services:
        try:
            os.kill(service["pid"], signal.SIGTERM)
        except ProcessLookupError:
            pass
    return services
