from __future__ import annotations

import hmac
import json
import logging
import statistics
import threading
import time
from contextlib import asynccontextmanager
from copy import copy
from hashlib import sha256
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request

from .config import MODEL_REVISION, ROOT
from .decision_review import ENTRY_SCHEMA, entry_messages
from .deepseek import DeepSeekRunner
from .models import CodexRunner, FixtureRunner, LayaRunner, ModelError, checked_answers
from .openai_api import OpenAIAPIRunner
from .provider_settings import ProviderSettings

logger = logging.getLogger(__name__)


def create_app(profile="fixture", token="", fast=None, slow=None, audit_path: Path | None = None):
    if profile not in {"fixture", "live"} or not token:
        raise ValueError("需要明确的服务模式及本地令牌")
    load_laya = fast is None and profile == "live"
    custom_slow = slow is not None
    if profile == "fixture" and fast is None:
        fast = FixtureRunner()
    started_at = time.time()
    fast_state = (
        fast,
        {
            "available": fast is not None,
            "stage": "ready" if fast is not None else "checking_weights",
            "started_at": started_at,
            "error": None,
        },
    )

    def laya_progress(stage, runner=None, error=None):
        nonlocal fast_state
        fast_state = (
            runner,
            {"available": runner is not None, "stage": stage, "started_at": started_at, "error": error},
        )

    def load_local_model():
        try:
            runner = LayaRunner(progress=laya_progress)
        except ModelError as exc:
            logger.warning("Laya unavailable: %s", exc)
            laya_progress("failed", error=str(exc))
        except Exception:
            logger.exception("Laya startup failed")
            laya_progress("failed", error="本地 Laya 加载失败，请查看模型服务日志")
        else:
            laya_progress("ready", runner=runner)

    @asynccontextmanager
    async def lifespan(_app):
        if load_laya:
            threading.Thread(target=load_local_model, name="jevstock-laya-loader", daemon=True).start()
        yield

    slow = slow or (FixtureRunner() if profile == "fixture" else CodexRunner())
    deep = copy(slow)
    if isinstance(deep, CodexRunner):
        deep.effort = "high"
    quick = DeepSeekRunner() if profile == "live" else None
    runners = {"codex": slow, "codex_deep": deep, "deepseek": quick}
    preferences = ProviderSettings(ROOT) if profile == "live" else None

    def configured_runner(provider):
        if provider not in runners:
            return None
        if profile != "live" or custom_slow:
            return runners[provider]
        values = preferences.options("deepseek" if provider == "deepseek" else "codex")
        if provider == "deepseek":
            return DeepSeekRunner(values)
        if values["mode"] == "api":
            return OpenAIAPIRunner(
                {**values, "reasoning_effort": "high" if provider == "codex_deep" else "low"}
            )
        runner = copy(runners[provider])
        runner.model, runner.timeout = values["model"], values["timeout_seconds"]
        runner.retry_timeout = min(runner.retry_timeout, runner.timeout)
        return runner

    audit_path = audit_path or ROOT / "runtime" / "model-calls.jsonl"
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_lock = threading.Lock()
    slow_gate = threading.BoundedSemaphore(1)
    activity_lock = threading.RLock()
    activity = {}
    cancellations = {}
    app = FastAPI(
        title="JEVStock local typed inference",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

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
        fast, fast_status = fast_state
        current_quick = configured_runner("deepseek")
        current_deep = configured_runner("codex_deep")
        return {
            "status": "ok",
            "profile": profile,
            "fast": type(fast).__name__ if fast is not None else None,
            "laya": fast_status if profile == "live" else None,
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
                    "available": bool(current_quick and current_quick.available),
                    "model": getattr(current_quick, "model", "deepseek-flash"),
                    "thinking": "disabled",
                    "timeout_seconds": getattr(current_quick, "timeout", 60),
                },
                "codex_deep": {
                    "available": profile == "fixture"
                    or bool(
                        getattr(current_deep, "available", False)
                        if isinstance(current_deep, OpenAIAPIRunner)
                        else getattr(current_deep, "executable", None)
                    ),
                    "model": getattr(current_deep, "model", "fixture-oracle"),
                    "thinking": getattr(current_deep, "effort", "fixture"),
                    "timeout_seconds": getattr(current_deep, "timeout", None),
                    "mode": "api" if isinstance(current_deep, OpenAIAPIRunner) else "login",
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
        fast, fast_status = fast_state
        if fast is None:
            raise HTTPException(503, fast_status["error"] or "本地 Laya 正在加载，请稍后重试")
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
        runner = configured_runner(provider)
        if runner is None or (isinstance(runner, (DeepSeekRunner, OpenAIAPIRunner)) and not runner.available):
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
                if isinstance(runner, (CodexRunner, DeepSeekRunner, OpenAIAPIRunner))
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

    @app.post("/providers/{provider}/probe")
    def probe(provider: str, body: dict, authorization: str | None = Header(default=None)):
        auth(authorization)
        if provider not in {"deepseek", "codex"}:
            raise HTTPException(422, "未知模型服务")
        runner = configured_runner(provider)
        if runner is None or hasattr(runner, "available") and not runner.available:
            raise HTTPException(422, "该服务尚未配置密钥")
        if not slow_gate.acquire(blocking=False):
            raise HTTPException(429, "模型正在处理其他请求，请稍后测试")
        run_id = body.get("run_id", "connection-test")
        schema = {
            "type": "object",
            "properties": {
                "answers": {"type": "array", "items": {"type": "boolean"}, "minItems": 1, "maxItems": 1}
            },
            "required": ["answers"],
            "additionalProperties": False,
        }
        messages = [
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "condition": "Connection check: reply with one boolean answer.",
                        "items": [{"text": "Return true."}],
                    }
                ),
            }
        ]
        started, success = time.perf_counter(), False
        # 连接测试与深度研究使用不同预算，不能为了测连通性再等待四分钟。
        runner = copy(runner)
        if hasattr(runner, "timeout"):
            runner.timeout = min(runner.timeout, 30)
        if isinstance(runner, CodexRunner):
            runner.effort, runner.retry_timeout = "low", min(12, runner.timeout)
        try:
            cancel = begin(run_id, "slow", 1, runner, provider)
            decision = (
                runner.decide(
                    messages, schema, progress=lambda phase: update(run_id, phase), cancelled=cancel.is_set
                )
                if isinstance(runner, (CodexRunner, DeepSeekRunner, OpenAIAPIRunner))
                else runner.decide(messages, schema)
            )
            checked_answers(decision.value, schema, 1)
            success = True
            return {
                "provider": provider,
                "passed": True,
                "model": decision.model,
                "elapsed_ms": decision.elapsed_ms,
                "mode": "api" if isinstance(runner, (DeepSeekRunner, OpenAIAPIRunner)) else "login",
                "message": "已收到符合格式的真实响应",
            }
        except ModelError as exc:
            raise HTTPException(422, str(exc)) from exc
        finally:
            audit("probe", started, run_id=run_id, success=success, provider=provider)
            finish(run_id, "slow", started, success)
            slow_gate.release()

    @app.post("/reviews/entries")
    def review_entries(body: dict, authorization: str | None = Header(default=None)):
        auth(authorization)
        items, run_id = body.get("items"), body.get("run_id")
        if (
            not isinstance(items, list)
            or not 1 <= len(items) <= 8
            or not isinstance(run_id, str)
            or len(run_id) > 80
        ):
            raise HTTPException(422, "需要 1 至 8 个入场候选和运行编号")
        runner = configured_runner("deepseek")
        if runner is None or not getattr(runner, "available", False):
            raise HTTPException(422, "请先配置并测试 DeepSeek")
        if not slow_gate.acquire(blocking=False):
            raise HTTPException(429, "模型正在处理另一请求，请稍后重试")
        started, success = time.perf_counter(), False
        try:
            cancel = begin(run_id, "slow", len(items), runner, "deepseek")
            decision = runner.decide(
                entry_messages(items),
                ENTRY_SCHEMA,
                progress=lambda phase: update(run_id, phase),
                cancelled=cancel.is_set,
            )
            success = True
            return {
                "value": decision.value,
                "model": decision.model,
                "elapsed_ms": decision.elapsed_ms,
                "usage": decision.usage,
            }
        except ModelError as exc:
            raise HTTPException(422, str(exc)) from exc
        finally:
            audit("entry_review", started, run_id=run_id, success=success, items=len(items))
            finish(run_id, "slow", started, success)
            slow_gate.release()

    return app
