from __future__ import annotations

import hmac
import json
import threading
import time
from hashlib import sha256
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request

from .config import MODEL_REVISION, ROOT
from .models import CodexRunner, FixtureRunner, LayaRunner, ModelError, checked_answers


def create_app(profile="fixture", token="", fast=None, slow=None, audit_path: Path | None = None):
    if profile not in {"fixture", "live"} or not token:
        raise ValueError("需要明确的服务模式及本地令牌")
    fast = fast or (FixtureRunner() if profile == "fixture" else LayaRunner())
    slow = slow or (FixtureRunner() if profile == "fixture" else CodexRunner())
    audit_path = audit_path or ROOT / "runtime" / "model-calls.jsonl"
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_lock = threading.Lock()
    slow_gate = threading.BoundedSemaphore(1)
    app = FastAPI(title="JEVStock local typed inference", docs_url=None, redoc_url=None, openapi_url=None)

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
        }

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
        try:
            result = fast.predict(body["state"], questions)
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
            return result
        except Exception as exc:
            audit("fast", started, success=False, error_type=type(exc).__name__, **identity)
            raise HTTPException(
                422, str(exc) if isinstance(exc, ModelError) else "fast inference failed"
            ) from exc

    @app.post("/v1/chat/completions")
    @app.post("/runs/{run_id}/v1/chat/completions")
    def completions(body: dict, authorization: str | None = Header(default=None), run_id: str = "unscoped"):
        auth(authorization)
        if not slow_gate.acquire(blocking=False):
            raise HTTPException(429, "Codex 慢系统正在处理另一批请求，请稍后重试")
        started = time.perf_counter()
        identity = {
            "run_id": run_id,
            "input_sha256": sha256(json.dumps(body, sort_keys=True).encode()).hexdigest(),
        }
        try:
            messages = body["messages"]
            schema = body["response_format"]["json_schema"]["schema"]
            inputs = json.loads(messages[-1]["content"])
            count = len(inputs["items"])
            if not 1 <= count <= 8:
                raise ValueError("slow batch must contain 1..8 items")
            decision = slow.decide(messages, schema)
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
            slow_gate.release()

    return app
