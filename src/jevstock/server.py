from __future__ import annotations

import hmac
import json
import os
import statistics
import threading
import time
from copy import copy
from hashlib import sha256
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request

from .config import MODEL_REVISION, ROOT
from .deepseek import DeepSeekRunner
from .jobs import process_start
from .models import CodexRunner, FixtureRunner, LayaRunner, ModelError, checked_answers
from .repository import atomic_json


def create_app(profile="fixture", token="", fast=None, slow=None, audit_path: Path | None = None):
    if profile not in {"fixture", "live"} or not token:
        raise ValueError("需要明确的服务模式及本地令牌")
    monitor_boot = fast is None and profile == "live"
    boot = {"pid": os.getpid(), "process_start": process_start(os.getpid()), "started_at": time.time()}

    def startup(stage):
        boot["stage"] = stage
        atomic_json(ROOT / "runtime" / "model-startup.json", boot)

    if monitor_boot:
        try:
            fast = LayaRunner(progress=startup)
            startup("starting_http")
        except Exception:
            startup("failed")
            raise
    fast = fast or FixtureRunner()
    slow = slow or (FixtureRunner() if profile == "fixture" else CodexRunner())
    deep = copy(slow)
    if isinstance(deep, CodexRunner):
        deep.effort = "high"
    quick = DeepSeekRunner() if profile == "live" else None
    runners = {"codex": slow, "codex_deep": deep, "deepseek": quick}
    audit_path = audit_path or ROOT / "runtime" / "model-calls.jsonl"
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_lock = threading.Lock()
    slow_gate = threading.BoundedSemaphore(1)
    activity_lock = threading.RLock()
    activity = {}
    cancellations = {}
    app = FastAPI(title="JEVStock local typed inference", docs_url=None, redoc_url=None, openapi_url=None)

    def tracking(run_id):
        with activity_lock:
            if run_id not in activity:
                # 仅保留运行状态；不保存提示词、原文或模型思考文本。
                activity[run_id] = {"fast_completed": 0, "slow_completed": 0, "slow_seconds": []}
                cancellations[run_id] = threading.Event()
                if len(activity) > 200:
                    oldest = next((key for key, row in activity.items() if not row.get("current")), None)
                    if oldest:
                        activity.pop(oldest)
                        cancellations.pop(oldest)
            return activity[run_id], cancellations[run_id]

    def begin(run_id, stage, items, runner=None, provider=None):
        row, cancel = tracking(run_id)
        if cancel.is_set():
            raise HTTPException(409, "研究已取消")
        with activity_lock:
            if provider:
                row["slow_provider"] = provider
            row["current"] = {
                "stage": stage,
                "phase": "waiting_model",
                "items": items,
                "started_at": time.time(),
                "last_event_at": time.time(),
                "retry_count": 0,
                "timeout_seconds": getattr(runner, "timeout", None),
                "retry_timeout_seconds": getattr(runner, "retry_timeout", None),
                "provider": provider,
                "model": getattr(runner, "model", None),
            }
        return cancel

    def finish(run_id, stage, started, success):
        with activity_lock:
            row, _ = tracking(run_id)
            row["current"] = None
            row["last_finished_at"] = time.time()
            row["last_success"] = success
            if success:
                row[stage + "_completed"] += 1
                if stage == "slow":
                    row["slow_seconds"] = [*row["slow_seconds"], time.perf_counter() - started][-20:]

    def update(run_id, phase):
        with activity_lock:
            current = tracking(run_id)[0].get("current")
            if current:
                current.update(phase=phase, last_event_at=time.time())
                if phase == "retrying_connection":
                    current["retry_count"] += 1

    def auth(authorization):
        if not authorization or not hmac.compare_digest(authorization, f"Bearer {token}"):
            raise HTTPException(401, "local bearer required")

    def audit(stage, started, **fields):
        with audit_lock, audit_path.open("a", encoding="utf-8") as file:
            file.write(
                json.dumps(
                    {
                        "at": time.time(),
                        "profile": profile,
                        "stage": stage,
                        "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
                        **fields,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )

    @app.middleware("http")
    async def limit(request: Request, call_next):
        # Local-only service; still cap request size before model work.
        from starlette.responses import JSONResponse

        if request.method == "POST":
            length = request.headers.get("content-length")
            if length is None or not length.isdecimal() or int(length) > 128000:
                return JSONResponse({"detail": "bounded Content-Length required (128 KB)"}, status_code=413)
        return await call_next(request)

    @app.get("/health")
    def health():
        if monitor_boot and boot.get("stage") != "ready":
            startup("ready")
        return {
            "status": "ok",
            "profile": profile,
            "fast": type(fast).__name__,
            "slow": type(slow).__name__,
            "revision": MODEL_REVISION if profile == "live" else "synthetic-oracle",
            "model_load_ms": getattr(fast, "load_ms", None),
            "slow_model": getattr(slow, "model", "fixture-oracle"),
            "slow_reasoning_effort": getattr(slow, "effort", "not applicable"),
            "classification_context_flags": getattr(slow, "context_flags", []),
            "codex_auth": "checked on each request; use doctor for login status",
            "slow_timeout_seconds": getattr(slow, "timeout", None),
            "providers": {
                "deepseek": {
                    "available": bool(quick and quick.available),
                    "model": getattr(quick, "model", "deepseek-flash"),
                    "thinking": "disabled",
                    "timeout_seconds": getattr(quick, "timeout", 60),
                },
                "codex_deep": {
                    "available": profile == "fixture" or bool(getattr(deep, "executable", None)),
                    "model": getattr(deep, "model", "fixture-oracle"),
                    "thinking": getattr(deep, "effort", "fixture"),
                    "timeout_seconds": getattr(deep, "timeout", None),
                },
            },
        }

    @app.get("/runs/{run_id}/status")
    def run_status(run_id: str, authorization: str | None = Header(default=None)):
        auth(authorization)
        with activity_lock:
            row = activity.get(run_id)
            if row is None:
                return {"available": False}
            result = {key: value for key, value in row.items() if key != "slow_seconds"}
            durations = [
                seconds
                for item in activity.values()
                if item.get("slow_provider") == row.get("slow_provider")
                for seconds in item["slow_seconds"]
            ][-20:]
            result["slow_reference_seconds"] = round(statistics.median(durations)) if durations else None
            result["available"] = True
            result["cancel_requested"] = cancellations[run_id].is_set()
            return result

    @app.post("/runs/{run_id}/cancel")
    def run_cancel(run_id: str, authorization: str | None = Header(default=None)):
        auth(authorization)
        tracking(run_id)[1].set()
        return {"cancel_requested": True}

    @app.get("/runs/{run_id}/audit")
    def run_audit(run_id: str, authorization: str | None = Header(default=None)):
        auth(authorization)
        with audit_lock:
            lines = audit_path.read_text(encoding="utf-8").splitlines() if audit_path.exists() else []
        return [row for line in lines if (row := json.loads(line)).get("run_id") == run_id]

    @app.post("/v1/systemone")
    @app.post("/runs/{run_id}/v1/systemone")
    def systemone(body: dict, authorization: str | None = Header(default=None), run_id: str = "unscoped"):
        auth(authorization)
        questions = body.get("questions")
        if not isinstance(questions, dict) or not 1 <= len(questions) <= 8 or "state" not in body:
            raise HTTPException(422, "state and 1..8 questions required")
        if any(q.get("type") not in {"noul", "choice", "score"} for q in questions.values()):
            raise HTTPException(422, "unsupported typed decision")
        started = time.perf_counter()
        identity = {
            "run_id": run_id,
            "input_sha256": sha256(json.dumps(body, sort_keys=True).encode()).hexdigest(),
        }
        cancel = begin(run_id, "fast", len(questions))
        success = False
        try:
            result = fast.predict(body["state"], questions)
            if cancel.is_set():
                raise ModelError("研究已取消，未采用本批初判")
            audit(
                "fast",
                started,
                success=True,
                items=len(questions),
                usage=result.get("usage", {}),
                model=result.get("model"),
                answers=result.get("answers"),
                **identity,
            )
            success = True
            return result
        except Exception as exc:
            audit("fast", started, success=False, error_type=type(exc).__name__, **identity)
            raise HTTPException(
                422, str(exc) if isinstance(exc, ModelError) else "fast inference failed"
            ) from exc
        finally:
            finish(run_id, "fast", started, success)

    @app.post("/v1/chat/completions")
    @app.post("/runs/{run_id}/v1/chat/completions")
    @app.post("/providers/{provider}/runs/{run_id}/v1/chat/completions")
    def completions(
        body: dict,
        authorization: str | None = Header(default=None),
        run_id: str = "unscoped",
        provider: str = "codex",
    ):
        auth(authorization)
        runner = runners.get(provider)
        if runner is None or (isinstance(runner, DeepSeekRunner) and not runner.available):
            raise HTTPException(
                422, "核验服务未配置；DeepSeek 请填写 config/local/providers.toml 后重启模型服务"
            )
        if not slow_gate.acquire(blocking=False):
            raise HTTPException(429, "Codex 慢系统正在处理另一批请求，请稍后重试")
        started = time.perf_counter()
        identity = {
            "run_id": run_id,
            "input_sha256": sha256(json.dumps(body, sort_keys=True).encode()).hexdigest(),
        }
        success = False
        try:
            messages = body["messages"]
            schema = body["response_format"]["json_schema"]["schema"]
            inputs = json.loads(messages[-1]["content"])
            count = len(inputs["items"])
            if not 1 <= count <= 8:
                raise ValueError("slow batch must contain 1..8 items")
            cancel = begin(run_id, "slow", count, runner, provider)
            decision = (
                runner.decide(
                    messages, schema, progress=lambda phase: update(run_id, phase), cancelled=cancel.is_set
                )
                if isinstance(runner, (CodexRunner, DeepSeekRunner))
                else runner.decide(messages, schema)
            )
            checked_answers(decision.value, schema, count)
            audit(
                "slow",
                started,
                success=True,
                items=count,
                model=decision.model,
                usage=decision.usage,
                answers=decision.value,
                **identity,
            )
            success = True
            return {
                "id": "local-decision",
                "object": "chat.completion",
                "model": decision.model,
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(decision.value, ensure_ascii=False),
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": decision.usage.get("input_tokens", 0),
                    "completion_tokens": decision.usage.get("output_tokens", 0),
                },
            }
        except Exception as exc:
            audit("slow", started, success=False, error_type=type(exc).__name__, **identity)
            raise HTTPException(
                422, str(exc) if isinstance(exc, ModelError) else "invalid decision response or request"
            ) from exc
        finally:
            finish(run_id, "slow", started, success)
            slow_gate.release()

    return app
