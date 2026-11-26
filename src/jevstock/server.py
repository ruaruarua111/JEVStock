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
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException, Request

from .agent_pool import AGENTS, ROUTING_VERSION, AgentPool, digest
from .config import MODEL_REVISION, ROOT
from .decision_review import ENTRY_SCHEMA, entry_messages
from .deepseek import DeepSeekRunner
from .jobs import process_start
from .models import CodexRunner, FixtureRunner, LayaRunner, ModelError, checked_answers
from .openai_api import OpenAIAPIRunner
from .provider_settings import AgentPoolUpdate, ProviderSettings
from .repository import atomic_json


def create_app(
    profile="fixture",
    token="",
    fast=None,
    slow=None,
    audit_path: Path | None = None,
    *,
    agent_runners=None,
    provider_settings=None,
):
    if profile not in {"fixture", "live"} or not token:
        raise ValueError("需要明确的服务模式及本地令牌")
    monitor_boot = fast is None and profile == "live"
    custom_slow = slow is not None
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
    preferences = provider_settings or (ProviderSettings(ROOT) if profile == "live" else None)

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

    def pool_definition():
        pool = (
            preferences.pool() if preferences else {**AgentPoolUpdate().model_dump(), "revision": "fixture"}
        )
        definitions, instances = {}, {}
        for name, metadata in AGENTS.items():
            connection = metadata["provider"]
            values = preferences.options(connection) if preferences else {}
            if agent_runners is not None and name in agent_runners:
                runner = agent_runners[name]
            elif profile == "fixture" or custom_slow:
                runner = copy(slow)
            elif name == "deepseek":
                runner = DeepSeekRunner(values)
            elif values["mode"] == "api":
                runner = OpenAIAPIRunner({**values, **pool["gpt_astra"]})
            else:
                runner = copy(slow)
                runner.model = pool["gpt_astra"]["model"]
                runner.effort = pool["gpt_astra"]["reasoning_effort"]
                runner.timeout = values["timeout_seconds"]
                runner.retry_timeout = min(runner.retry_timeout, runner.timeout)
            configured = runner is not None and bool(
                runner.available
                if hasattr(runner, "available")
                else runner.executable
                if isinstance(runner, CodexRunner) and not custom_slow
                else True
            )
            instances[name] = runner
            definitions[name] = {
                **metadata,
                "agent_id": name,
                "configured": configured,
                "enabled": name in pool["priority"],
                "reason": "已配置，实际连接在调用时验证" if configured else "尚未配置凭据或 CLI 不可用",
                "model": getattr(
                    runner,
                    "model",
                    pool["gpt_astra"]["model"]
                    if name == "gpt_astra"
                    else values.get("model", "deepseek-flash"),
                ),
                "reasoning_effort": getattr(runner, "effort", "fixture"),
                "timeout_seconds": getattr(runner, "timeout", values.get("timeout_seconds", 60)),
                "max_output_tokens": getattr(runner, "max_output_tokens", None),
                "mode": values.get("mode", "fixture"),
                "revision": values.get("revision", "fixture"),
            }
        configuration = {
            "version": ROUTING_VERSION,
            "profile": profile,
            "revision": pool["revision"],
            "priority": pool["priority"],
            "fallback_on_unavailable": pool["fallback_on_unavailable"],
            "agents": definitions,
            "laya_revision": MODEL_REVISION if profile == "live" else "synthetic-oracle",
            "adapter_sha256": {
                name: sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                for name in ("agent_pool.py", "models.py", "deepseek.py", "openai_api.py", "server.py")
            },
        }
        return configuration, instances

    audit_path = audit_path or ROOT / "runtime" / "model-calls.jsonl"
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_lock = threading.Lock()
    slow_gate = threading.BoundedSemaphore(1)
    activity_lock = threading.RLock()
    activity = {}
    cancellations = {}
    routes = {}
    frozen_pools = {}
    probe_results = {}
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
                        routes.pop(oldest, None)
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
                "reasoning_effort": getattr(runner, "effort", None),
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

    def finish_slow(run_id, started, success):
        try:
            finish(run_id, "slow", started, success)
        finally:
            slow_gate.release()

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

    def pool_for_run(run_id, snapshot=None):
        with activity_lock:
            if run_id in routes:
                route = routes[run_id]
                if snapshot is not None and digest(snapshot) != route.configuration_sha256:
                    raise HTTPException(409, "运行已经绑定另一份核验配置")
                return route
            if snapshot is not None:
                fingerprint = digest(snapshot)
                if fingerprint not in frozen_pools:
                    raise HTTPException(409, "冻结的核验配置已不可用，请重新开始研究；未替换模型")
            else:
                configuration, instances = pool_definition()
                # Public settings deliberately omit credentials. A fresh opaque
                # identity keeps new tasks on current keys without rebinding an
                # older task's explicit snapshot, even after legacy key rotation.
                configuration["snapshot_id"] = uuid4().hex
                fingerprint = digest(configuration)
                frozen_pools[fingerprint] = (configuration, instances)
            configuration, instances = frozen_pools[fingerprint]
            tracking(run_id)
            route = AgentPool(configuration, instances)
            routes[run_id] = route
            if len(frozen_pools) > 200:
                active = {item.configuration_sha256 for item in routes.values()}
                for key in list(frozen_pools):
                    if len(frozen_pools) <= 200:
                        break
                    if key not in active:
                        frozen_pools.pop(key)
            return route

    @app.post("/runs/{run_id}/routing")
    def configure_route(run_id: str, body: dict, authorization: str | None = Header(default=None)):
        auth(authorization)
        if not run_id or len(run_id) > 150 or set(body) - {"snapshot"}:
            raise HTTPException(422, "无效的运行编号或核验配置请求")
        return pool_for_run(run_id, body.get("snapshot")).summary()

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
        current_quick = configured_runner("deepseek")
        current_deep = configured_runner("codex_deep")
        configuration, instances = pool_definition()
        pool_health = AgentPool(configuration, instances).summary()
        pool_health["last_test"] = {
            name: result
            for name, result in probe_results.items()
            if result.get("settings_revision") == configuration["revision"]
        }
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
                "auto": pool_health,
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
            if run_id in routes:
                result["agent_route"] = routes[run_id].summary()
                result["agent_completed"] = result["agent_route"]["completed_by_agent"]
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
        route = pool_for_run(run_id) if provider == "auto" else None
        runner = None if route else configured_runner(provider)
        if route is None and (
            runner is None or (isinstance(runner, (DeepSeekRunner, OpenAIAPIRunner)) and not runner.available)
        ):
            raise HTTPException(
                422, "核验服务未配置；DeepSeek 请填写 config/local/providers.toml 后重启模型服务"
            )
        if not slow_gate.acquire(blocking=False):
            raise HTTPException(429, "核验服务正在处理另一批请求，请稍后重试")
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

            def route_progress(phase, agent_id, current_runner):
                with activity_lock:
                    row = tracking(run_id)[0]
                    current = row.get("current")
                    if current is not None:
                        if current.get("agent_id") != agent_id:
                            current.update(started_at=time.time(), retry_count=0)
                        current.update(
                            **{
                                key: route.configuration["agents"][agent_id][key]
                                for key in (
                                    "agent_id",
                                    "display_name",
                                    "tier",
                                    "provider",
                                    "model",
                                    "reasoning_effort",
                                )
                            },
                            timeout_seconds=current_runner.timeout,
                        )
                        row["slow_provider"] = agent_id
                update(run_id, phase)

            decision = (
                route.decide(
                    messages,
                    schema,
                    inputs,
                    cancelled=cancel.is_set,
                    progress=route_progress,
                    record=lambda at, attempt: audit("slow", at, **identity, **attempt),
                )
                if route
                else (
                    runner.decide(
                        messages,
                        schema,
                        progress=lambda phase: update(run_id, phase),
                        cancelled=cancel.is_set,
                    )
                    if isinstance(runner, (CodexRunner, DeepSeekRunner, OpenAIAPIRunner))
                    else runner.decide(messages, schema)
                )
            )
            checked_answers(decision.value, schema, count)
            if cancel.is_set():
                raise ModelError("研究已取消，未采用本批核验", code="cancelled")
            if route is None:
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
            if route is None:
                audit("slow", started, success=False, error_type=type(exc).__name__, **identity)
            raise HTTPException(
                422, str(exc) if isinstance(exc, ModelError) else "invalid decision response or request"
            ) from exc
        finally:
            finish_slow(run_id, started, success)

    @app.post("/providers/{provider}/probe")
    def probe(provider: str, body: dict, authorization: str | None = Header(default=None)):
        auth(authorization)
        if provider not in {"deepseek", "codex", "gpt_astra"}:
            raise HTTPException(422, "未知模型服务")
        run_id = body.get("run_id", "connection-test")
        if not isinstance(run_id, str) or not run_id.strip() or len(run_id) > 150:
            raise HTTPException(422, "需要有效的模型测试运行编号")
        pool_configuration, pool_instances = pool_definition() if provider == "gpt_astra" else (None, None)
        runner = pool_instances[provider] if pool_instances else configured_runner(provider)
        if runner is None or hasattr(runner, "available") and not runner.available:
            raise HTTPException(422, "该服务尚未配置密钥")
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
        if hasattr(runner, "timeout") and provider != "gpt_astra":
            runner.timeout = min(runner.timeout, 30)
        if isinstance(runner, CodexRunner) and provider != "gpt_astra":
            runner.effort, runner.retry_timeout = "low", min(12, runner.timeout)
        if not slow_gate.acquire(blocking=False):
            raise HTTPException(429, "模型正在处理其他请求，请稍后测试")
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
            if cancel.is_set():
                raise ModelError("模型测试已取消，未采用响应", code="cancelled")
            success = True
            return {
                "provider": provider,
                "passed": True,
                "model": decision.model,
                "reasoning_effort": getattr(runner, "effort", None),
                "elapsed_ms": decision.elapsed_ms,
                "mode": "api" if isinstance(runner, (DeepSeekRunner, OpenAIAPIRunner)) else "login",
                "message": "已收到符合格式的真实响应",
            }
        except ModelError as exc:
            raise HTTPException(422, str(exc)) from exc
        finally:
            try:
                audit("probe", started, run_id=run_id, success=success, provider=provider)
            except Exception:
                success = False
                raise
            finally:
                if provider == "gpt_astra":
                    probe_results[provider] = {
                        "passed": success,
                        "settings_revision": pool_configuration["revision"],
                        "model": getattr(runner, "model", None),
                        "reasoning_effort": getattr(runner, "effort", None),
                        "at": time.time(),
                    }
                finish_slow(run_id, started, success)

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
            if cancel.is_set():
                raise ModelError("入场复核已取消，未采用响应", code="cancelled")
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
            try:
                audit("entry_review", started, run_id=run_id, success=success, items=len(items))
            except Exception:
                success = False
                raise
            finally:
                finish_slow(run_id, started, success)

    return app
