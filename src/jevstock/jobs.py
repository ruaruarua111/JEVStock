"""Persistent jobs with separate model, calculation and acquisition lanes."""

from __future__ import annotations

import json
import os
import statistics
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from .data import SHANGHAI
from .repository import atomic_json, run_path

TERMINAL = {"succeeded", "failed", "interrupted", "cancelled"}


class JobCancelled(RuntimeError):
    pass


def now():
    return datetime.now(SHANGHAI).isoformat()


def process_start(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


class Jobs:
    def __init__(self, folder: Path):
        self.folder, self.lock = folder, threading.RLock()
        # 同一本地模型限流；不调用模型的回放和采集不应排在实时研究后面。
        self.pools = {
            name: ThreadPoolExecutor(max_workers=count, thread_name_prefix=f"jevstock-{name}")
            for name, count in (("model", 1), ("compute", 2), ("data", 1))
        }
        self.controls = {}
        folder.mkdir(parents=True, exist_ok=True)
        for row in self.list():
            if row["status"] not in TERMINAL and not self._owner_alive(row):
                row.update(
                    status="interrupted",
                    stage="interrupted",
                    finished_at=now(),
                    error="原业务服务已退出，任务中断；没有自动重跑模型。",
                )
                self._save(row)

    def _owner_alive(self, row):
        pid = row.get("owner_pid")
        if not pid:
            return False
        if row.get("owner_start"):
            return row["owner_start"] == process_start(pid)
        try:
            command = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
            return b"jevstock.cli" in command and b"api" in command
        except OSError:
            return False

    def _save(self, row):
        atomic_json(run_path(self.folder, row["id"]), row)

    def get(self, key):
        with self.lock:
            return json.loads(run_path(self.folder, key).read_text(encoding="utf-8"))

    def list(self):
        with self.lock:
            rows = [json.loads(p.read_text(encoding="utf-8")) for p in self.folder.glob("*.json")]
        return sorted(rows, key=lambda r: r["created_at"], reverse=True)

    def view(self, key):
        row, others = self.get(key), self.list()
        lane = row.get("lane", "model")
        row["queue_ahead"] = (
            sum(
                r["id"] != key
                and r.get("lane", "model") == lane
                and r["status"] in {"queued", "running", "cancelling"}
                and r["created_at"] < row["created_at"]
                for r in others
            )
            if row["status"] == "queued"
            else 0
        )
        durations = [
            (
                datetime.fromisoformat(r["finished_at"]) - datetime.fromisoformat(r["started_at"])
            ).total_seconds()
            for r in others
            if r["status"] == "succeeded"
            and r["kind"] == row["kind"]
            and r.get("lane", "model") == lane
            and r.get("started_at")
            and r.get("finished_at")
        ][:8]
        row["duration_reference"] = (
            {"median_seconds": round(statistics.median(durations)), "samples": len(durations)}
            if durations
            else None
        )
        return row

    def submit(self, kind, inputs, operation, request_key, lane="compute"):
        if not request_key or len(request_key) > 150 or lane not in self.pools:
            raise ValueError("长任务需要有效幂等键与执行通道")
        with self.lock:
            for row in self.list():
                if row["request_key"] == request_key:
                    if row["kind"] != kind or row["inputs"] != inputs:
                        raise ValueError("同一任务幂等键不能用于不同输入")
                    return row
                # 返回已有的同输入任务，避免页面重连或连点重复占用云端核验。
                if row["kind"] == kind and row["inputs"] == inputs and row["status"] in {"queued", "running"}:
                    return row
            key = uuid.uuid4().hex
            row = {
                "id": key,
                "kind": kind,
                "inputs": inputs,
                "request_key": request_key,
                "owner_pid": os.getpid(),
                "owner_start": process_start(os.getpid()),
                "lane": lane,
                "status": "queued",
                "stage": "queued",
                "processed": 0,
                "total": None,
                "created_at": now(),
                "updated_at": now(),
                "history": [],
            }
            self._save(row)
            cancel = threading.Event()
            self.controls[key] = (cancel, self.pools[lane].submit(self._work, key, operation, cancel))
            return row

    def cancel(self, key):
        with self.lock:
            row = self.get(key)
            if row["status"] in TERMINAL:
                return row
            control = self.controls.get(key)
            if not control:
                raise ValueError("无法取消其他业务服务持有的任务")
            control[0].set()
            queued = control[1].cancel()
            row.update(status="cancelled" if queued else "cancelling", updated_at=now())
            if queued:
                row.update(stage="cancelled", finished_at=now())
                self.controls.pop(key, None)
            self._save(row)
            return row

    def _work(self, key, operation, cancel):
        def progress(stage, done=0, total=None, **details):
            with self.lock:
                if cancel.is_set():
                    raise JobCancelled("用户取消了任务")
                row, stamp = self.get(key), now()
                if row["stage"] != stage:
                    row["history"] = [*row.get("history", []), {"stage": stage, "at": stamp}][-30:]
                row.update(
                    status="running", stage=stage, processed=done, total=total, updated_at=stamp, **details
                )
                self._save(row)

        try:
            with self.lock:
                row = self.get(key)
                row["started_at"] = now()
                self._save(row)
            progress("starting")
            result = operation(progress)
            with self.lock:
                row = self.get(key)
                # 研究器会保存失败报告并正常返回；调度完成不能冒充业务核验成功。
                failed = isinstance(result, dict) and result.get("status") == "failed"
                status = "cancelled" if cancel.is_set() else "failed" if failed else "succeeded"
                row.update(
                    status=status,
                    stage="completed" if status == "succeeded" else status,
                    result=result,
                    error=str(result.get("error") or "业务执行失败；已保存诊断")[:1500]
                    if failed and status != "cancelled"
                    else None,
                    finished_at=now(),
                    updated_at=now(),
                )
                self._save(row)
        except Exception as exc:  # noqa: BLE001 -- persist failures for restoration
            with self.lock:
                row = self.get(key)
                row.update(
                    status="cancelled" if cancel.is_set() else "failed",
                    stage="cancelled" if cancel.is_set() else "failed",
                    finished_at=now(),
                    updated_at=now(),
                    error=f"{type(exc).__name__}: {str(exc)[:1500]}",
                )
                self._save(row)
        finally:
            with self.lock:
                self.controls.pop(key, None)

    def close(self):
        for pool in self.pools.values():
            pool.shutdown(wait=True, cancel_futures=True)
        for row in self.list():
            if row.get("owner_pid") == os.getpid() and row["status"] == "queued":
                row.update(
                    status="interrupted",
                    stage="interrupted",
                    finished_at=now(),
                    error="服务关闭，排队任务未执行",
                )
                self._save(row)
