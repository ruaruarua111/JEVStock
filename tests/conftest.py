import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

from jevstock.config import ROOT, Settings
from jevstock.data import demo_snapshot


@pytest.fixture
def snapshot():
    return demo_snapshot()


@pytest.fixture
def server_factory(tmp_path):
    @contextmanager
    def start(failure=False):
        folder = tmp_path / ("failed-server" if failure else "server")
        folder.mkdir(exist_ok=True)
        (folder / "runtime").mkdir(exist_ok=True)
        (folder / "runtime" / "local-token").write_text("integration-local")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        if failure:
            env["FIXTURE_FAILURE"] = "1"
        proc = subprocess.Popen(
            [sys.executable, str(Path(__file__).parent / "serve_fixture.py"), str(port), str(folder)],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        try:
            for _ in range(150):
                if proc.poll() is not None:
                    raise RuntimeError(proc.stderr.read().decode())
                try:
                    httpx.get(
                        f"http://127.0.0.1:{port}/health", timeout=0.2, trust_env=False
                    ).raise_for_status()
                    break
                except httpx.HTTPError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("test inference server did not start")
            yield Settings(
                root=folder,
                fast_url=f"http://127.0.0.1:{port}/v1/",
                slow_url=f"http://127.0.0.1:{port}/v1/",
                timeout=5,
            )
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            proc.stderr.close()

    return start
