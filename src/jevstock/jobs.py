"""A serial, persistent local job queue. A page rerender never starts a second job."""

from __future__ import annotations

import json
import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from .data import SHANGHAI
from .repository import atomic_json, run_path


class Jobs:
    def __init__(self, folder: Path):
        self.folder = folder
        self.lock = threading.RLock()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="jevstock-business")
        folder.mkdir(parents=True, exist_ok=True)
        for path in folder.glob("*.json"):
            row = json.loads(path.read_text(encoding="utf-8"))
            if row["status"] in {"queued", "running"}:
                owner = row.get("owner_pid")
                if owner:
                    try:
                        os.kill(owner, 0)
                        continue
                    except ProcessLookupError:
                        pass
                row.update(status="interrupted", error="业务服务重启，原任务未自动重跑")
                atomic_json(path, row)

    def get(self, key: str) -> dict:
        with self.lock:
            return json.loads(run_path(self.folder, key).read_text(encoding="utf-8"))

    def list(self) -> list[dict]:
        with self.lock:
            rows = [json.loads(p.read_text(encoding="utf-8")) for p in self.folder.glob("*.json")]
        return sorted(rows, key=lambda r: r["created_at"], reverse=True)

    def submit(self, kind: str, inputs: dict, operation, request_key: str) -> dict:
        if not request_key or len(request_key) > 150:
            raise ValueError("长任务需要有效幂等键")
        with self.lock:
            for row in self.list():
                if row["request_key"] == request_key:
                    if row["kind"] != kind or row["inputs"] != inputs:
                        raise ValueError("同一任务幂等键不能用于不同输入")
                    return row
            key = uuid.uuid4().hex
            row = {
                "id": key,
                "kind": kind,
                "inputs": inputs,
                "request_key": request_key,
                "owner_pid": os.getpid(),
                "status": "queued",
                "stage": "queued",
                "processed": 0,
                "total": None,
                "created_at": datetime.now(SHANGHAI).isoformat(),
            }
            atomic_json(run_path(self.folder, key), row)
            self.pool.submit(self._work, key, operation)
            return row

    def _work(self, key: str, operation):
        def progress(stage, done=0, total=None):
            with self.lock:
                row = self.get(key)
                row.update(status="running", stage=stage, processed=done, total=total)
                atomic_json(run_path(self.folder, key), row)

        try:
            progress("starting")
            result = operation(progress)
            with self.lock:
                row = self.get(key)
                row.update(status="succeeded", stage="completed", result=result)
                atomic_json(run_path(self.folder, key), row)
        except Exception as exc:  # noqa: BLE001 -- every background failure must become a persisted failed job
            with self.lock:
                row = self.get(key)
                row.update(status="failed", stage="failed", error=f"{type(exc).__name__}: {str(exc)[:1500]}")
                atomic_json(run_path(self.folder, key), row)

    def close(self):
        self.pool.shutdown(wait=True, cancel_futures=True)
        for row in self.list():
            if row.get("owner_pid") == os.getpid() and row["status"] == "queued":
                row.update(status="interrupted", error="服务关闭，排队任务未执行")
                atomic_json(run_path(self.folder, row["id"]), row)
