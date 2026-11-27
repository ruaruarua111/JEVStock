"""Local business API. The model adapter remains a separate service on 8765."""

from __future__ import annotations

import hmac
import json
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import Field

from .application import Application
from .collection import CollectionRequest
from .config import Settings
from .data import SHANGHAI, StrictModel
from .decisions import StrategyParams, default_params
from .jobs import process_start
from .market_data import QuoteBoard
from .provider_settings import AgentPoolUpdate, ProviderSettings, ProviderUpdate
from .repository import dataset_summary
from .securities import SecurityDirectory
from .trading import TradingError


class ResearchInput(StrictModel):
    dataset_key: str
    symbols: list[str] = Field(min_length=1, max_length=30)
    as_of: date
    mode: Literal["full", "fast", "slow", "cascade"] = "full"
    provider: Literal["codex", "codex_deep", "deepseek", "auto"] = "codex"
    inference: Literal["cascade", "direct"] = "cascade"
    request: str = Field(default="整理所选公司的回购计划、实际进展和结果，列出公告证据", max_length=2000)
    request_key: str = Field(min_length=1, max_length=150)


class DecisionInput(StrictModel):
    dataset_key: str
    symbols: list[str] = Field(min_length=1, max_length=30)
    as_of: date
    params: StrategyParams = Field(default_factory=default_params)
    cash: str = "100000.00"
    research_id: str | None = None
    account_id: str | None = None
    use_events: bool = True
    ai_review: Literal["none", "deepseek"] = "none"


class DecisionJobInput(DecisionInput):
    request_key: str = Field(min_length=1, max_length=150)


class BacktestInput(StrictModel):
    dataset_key: str
    symbols: list[str] = Field(min_length=1, max_length=30)
    start: date
    end: date
    params: StrategyParams = Field(default_factory=default_params)
    cash: str = "100000.00"
    with_events: bool = True
    research_from: str | None = None
    ai_review: bool = False
    research_provider: Literal["codex", "codex_deep", "deepseek", "auto"] = "codex"
    research_inference: Literal["cascade", "direct"] = "cascade"
    request_key: str = Field(min_length=1, max_length=150)


class CollectInput(CollectionRequest):
    request_key: str = Field(min_length=1, max_length=150)


class AccountInput(StrictModel):
    dataset_key: str
    name: str = Field(min_length=1, max_length=100)
    on: date
    cash: str = "100000.00"


class CaseReplayInput(StrictModel):
    case_id: str = Field(min_length=1, max_length=100)
    as_of: date


class CaseRulesInput(StrictModel):
    case_id: str = Field(min_length=1, max_length=100)
    quantity: int = Field(default=100, ge=100, le=10000000)
    request_key: str = Field(min_length=1, max_length=150)


class EvaluationInput(StrictModel):
    as_of: date


class AccountOperation(StrictModel):
    dataset_key: str
    expected_day: str
    expected_version: str = Field(min_length=64, max_length=64)
    request_key: str = Field(min_length=1, max_length=150)


class OrderInput(AccountOperation):
    symbol: str
    side: Literal["buy", "sell"]
    quantity: int = Field(gt=0, le=10000000)
    limit: str
    decision_id: str | None = None


def create_business_app(config: Settings, token: str, application: Application | None = None) -> FastAPI:
    service = application or Application(config)
    directory = SecurityDirectory(config.root)
    preferences = ProviderSettings(config.root)
    quotes = QuoteBoard(config.root)

    @asynccontextmanager
    async def lifespan(_app):
        yield
        service.close()

    def authorize(authorization: str | None = Header(default=None)):
        if not authorization or not hmac.compare_digest(authorization, f"Bearer {token}"):
            raise HTTPException(401, "本地业务服务需要有效令牌")

    app = FastAPI(title="JEVStock business API", lifespan=lifespan)
    router = APIRouter(dependencies=[Depends(authorize)])
    app.state.service = service

    @router.get("/api/v1/securities")
    def search_securities(q: str):
        return directory.search(q)

    @router.get("/api/v1/market-quotes")
    def market_quotes(refresh: bool = False):
        return quotes.get(refresh)

    @router.get("/api/v1/model-settings")
    def model_settings():
        return preferences.public()

    @router.post("/api/v1/model-settings/{provider}")
    def save_model_settings(provider: str, body: ProviderUpdate):
        if any(
            row.get("lane") == "model" and row["status"] in {"queued", "running", "cancelling"}
            for row in service.jobs.list()
        ):
            raise ValueError("模型任务尚未结束，请完成或取消后保存配置，避免同一报告中途切换模型")
        return preferences.save(provider, body)

    @router.post("/api/v1/model-agent-settings")
    def save_agent_settings(body: AgentPoolUpdate):
        if any(
            row.get("lane") == "model" and row["status"] in {"queued", "running", "cancelling"}
            for row in service.jobs.list()
        ):
            raise ValueError("模型任务尚未结束，请完成或取消后保存配置，避免同一报告中途切换模型")
        return preferences.save_pool(body)

    @router.post("/api/v1/model-tests/{provider}", status_code=202)
    def test_model(provider: str, body: dict):
        if provider not in {"deepseek", "codex", "gpt_astra"}:
            raise ValueError("未知模型服务")

        def operation(progress):
            run_id = "probe-" + uuid.uuid4().hex
            progress("connection_test", 0, 1, model_run_id=run_id)
            try:
                response = httpx.post(
                    config.slow_url.removesuffix("v1/") + f"providers/{provider}/probe",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"run_id": run_id},
                    timeout=280 if provider == "gpt_astra" else 40,
                    trust_env=False,
                )
                if response.is_error:
                    raise ValueError(response.json().get("detail", "模型连接测试失败"))
                result = response.json()
                progress("connection_test", 1, 1)
                return result
            except httpx.HTTPError as exc:
                raise ValueError("模型服务连接测试超时或断开，请检查 8765 启动终端") from exc

        return service.jobs.submit(
            "model_test",
            {
                "provider": provider,
                "settings_revision": preferences.pool()["revision"]
                if provider == "gpt_astra"
                else preferences.options(provider)["revision"],
            },
            operation,
            body.get("request_key") or uuid.uuid4().hex,
            lane="model",
        )

    @app.middleware("http")
    async def bounded_body(request: Request, call_next):
        if request.method in {"POST", "PUT"}:
            length = request.headers.get("content-length", "")
            if not length.isdecimal() or int(length) > 40 * 1024 * 1024:
                return JSONResponse(
                    {"error": {"code": "body_limit", "message": "请求超过 40 MB 或缺少长度"}}, 413
                )
        return await call_next(request)

    @app.exception_handler(ValueError)
    async def invalid(_request, exc):
        return JSONResponse(
            {
                "error": {
                    "code": "trade_rejected" if isinstance(exc, TradingError) else "invalid_input",
                    "message": str(exc)[:1800],
                }
            },
            status_code=409 if isinstance(exc, TradingError) else 400,
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, exc):
        # Pydantic 的默认错误含原输入；凭据表单不能把密钥原样回显。
        message = "；".join(f"{'.'.join(map(str, error['loc']))}: {error['msg']}" for error in exc.errors())
        return JSONResponse({"error": {"code": "invalid_input", "message": message[:1800]}}, status_code=422)

    @app.exception_handler(FileNotFoundError)
    async def missing(_request, _exc):
        return JSONResponse({"error": {"code": "not_found", "message": "资料或运行记录不存在"}}, 404)

    @app.get("/api/v1/health")
    def health():
        model = None
        try:
            url = config.fast_url.rstrip("/").removesuffix("/v1") + "/health"
            response = httpx.get(url, timeout=1.5, trust_env=False)
            response.raise_for_status()
            model = response.json()
        except (httpx.HTTPError, ValueError):
            pass
        startup = None
        if model is None:
            try:
                marker = json.loads((config.runtime / "model-startup.json").read_text(encoding="utf-8"))
                if marker.get("process_start") and marker["process_start"] == process_start(marker["pid"]):
                    startup = {k: marker[k] for k in ("stage", "started_at")}
            except (OSError, ValueError, KeyError):
                pass
        return {
            "status": "ok",
            "profile": config.profile,
            "models": model,
            "models_boot": startup,
            "strategy": default_params().model_dump(),
        }

    @router.get("/api/v1/datasets")
    def datasets():
        rows = service.repo.summaries()
        return {"datasets": rows, "errors": service.repo.errors}

    @router.get("/api/v1/configuration")
    def configuration():
        # 表单元数据不等待模型健康探测；推理状态由独立 health 请求更新。
        now = datetime.now(SHANGHAI)
        acquisition = quotes.spec
        return {
            "profile": config.profile,
            "strategy": default_params().model_dump(),
            "strategy_schema": StrategyParams.model_json_schema(),
            "collection": {
                "latest_end": str(now.date() if now.hour >= 16 else now.date() - timedelta(days=1)),
                "max_days": 365,
                "lookback_days": acquisition["default_lookback_days"],
                "warmup_sessions": acquisition["default_warmup_sessions"],
            },
        }

    @router.get("/api/v1/datasets/{key}")
    def dataset(key: str):
        snap = service.repo.get(key)
        collection_path = config.runtime / "collections" / f"{snap.digest}.json"
        return {
            "summary": dataset_summary(snap, max_document_chars=config.max_document_chars),
            "collection": json.loads(collection_path.read_text(encoding="utf-8"))
            if collection_path.exists()
            else None,
            "prices": [b.model_dump(mode="json") for b in snap.bars],
            "announcements": [
                {
                    **a.model_dump(mode="json", exclude={"text"}),
                    "available_at": a.available_at(snap.visibility_calendar).isoformat(),
                }
                for a in snap.announcements
            ],
        }

    @router.get("/api/v1/datasets/{key}/snapshot")
    def snapshot_export(key: str):
        return service.repo.get(key).model_dump(mode="json")

    @router.post("/api/v1/dataset-imports")
    def import_json(body: dict):
        if "snapshot" not in body:
            raise ValueError("请提供 snapshot JSON")
        return service.repo.put(body["snapshot"])

    @router.post("/api/v1/dataset-imports/csv")
    def import_csv(body: dict):
        if not {"manifest", "announcements", "bars"} <= body.keys():
            raise ValueError("CSV 导入缺少 manifest、announcements 或 bars")
        return service.import_csv(body["manifest"], body["announcements"], body["bars"])

    @router.post("/api/v1/dataset-imports/pdf")
    def import_pdf(body: dict):
        if not {"manifest", "files"} <= body.keys():
            raise ValueError("PDF 导入缺少资料清单或元数据与原件")
        return service.import_pdfs(body["manifest"], body["files"])

    @router.post("/api/v1/datasets/merge")
    def merge(body: dict):
        if not {"left", "right"} <= body.keys():
            raise ValueError("请选择两个需要合并的资料版本")
        return service.merge(body["left"], body["right"])

    @router.post("/api/v1/collections", status_code=202)
    def collect(body: CollectInput):
        inputs = body.model_dump(mode="json", exclude={"request_key"})
        request = CollectionRequest.model_validate(inputs)
        return service.jobs.submit(
            "collection", inputs, lambda p: service.collect(request, p), body.request_key, lane="data"
        )

    @router.post("/api/v1/research-runs", status_code=202)
    def research(body: ResearchInput):
        inputs = body.model_dump(mode="json", exclude={"request_key"})
        return service.jobs.submit(
            "research",
            inputs,
            lambda p: service.research(
                body.dataset_key,
                body.symbols,
                body.as_of,
                body.mode,
                p,
                body.request,
                body.provider,
                body.inference,
            ),
            body.request_key,
            lane="model",
        )

    @router.get("/api/v1/research-runs/{key}")
    def research_result(key: str):
        return service.repo.read_run("runs", key)

    @router.get("/api/v1/research-runs/{key}/facts")
    def research_facts(key: str):
        return service.restore_research(key)

    @router.get("/api/v1/research-coverage")
    def research_coverage(dataset_key: str, as_of: date, symbols: str):
        snapshot = service.repo.get(dataset_key)
        selected = symbols.split(",")
        if as_of not in snapshot.calendar or not set(selected) <= {c.symbol for c in snapshot.companies}:
            raise ValueError("截至日或公司池不在所选资料范围内")
        rows = []
        for row in service.repo.records(snapshot.digest):
            if row["kind"] != "research" or row["status"] not in {"completed", "partial"}:
                continue
            if not row["as_of"] or row["as_of"] > str(as_of):
                continue
            try:
                service.facts_at(snapshot, selected, as_of, row["id"])
            except ValueError:
                continue
            rows.append(row)
            # 此入口只打开最新的兼容结果；其他报告从历史列表读取。
            break
        return {"records": rows}

    @router.get("/api/v1/evaluations")
    def evaluations():
        from .evaluation_data import study_catalog

        return {
            "studies": [
                {
                    key: value
                    for key, value in row.items()
                    if key
                    in {
                        "id",
                        "display_name",
                        "display_name_en",
                        "purpose",
                        "purpose_en",
                        "cutoffs",
                        "companies",
                    }
                }
                | {
                    "available": (
                        config.root / "data/local/evaluation" / row["id"] / "snapshot.json"
                    ).exists()
                }
                for row in study_catalog(config.root).values()
            ]
        }

    @router.get("/api/v1/cases")
    def cases():
        from .cases import load_cases

        return {
            "cases": [
                {
                    "id": key,
                    "title": case.title,
                    "title_en": case.title_en,
                    "symbol": case.symbol,
                    "purpose": case.purpose,
                    "days": [str(day) for day in case.days],
                    "has_trade": case.trade is not None,
                    "snapshot_id": case.trade.snapshot_id if case.trade else None,
                }
                for key, case in load_cases(config.root / "data/presets/cases.json").items()
            ]
        }

    @router.post("/api/v1/case-replays")
    def case_replay(body: CaseReplayInput):
        from dataclasses import asdict

        from .cases import load_cases
        from .evaluation_data import load_study
        from .repurchase_replay import replay_announcements

        case = load_cases(config.root / "data/presets/cases.json").get(body.case_id)
        if case is None:
            raise ValueError("案例不存在")
        _, snapshot = load_study(config.root, case.study)
        day = body.as_of
        replay = replay_announcements(snapshot, day, [case.symbol])
        return {
            "dataset_key": snapshot.digest,
            "case_id": body.case_id,
            "as_of": str(day),
            "plan_id": case.plan_id,
            "updates": [
                {
                    "id": doc.id,
                    "title": doc.title,
                    "available_at": doc.available_at(snapshot.visibility_calendar).isoformat(),
                    "source_url": doc.source_url,
                    **asdict(replay.updates[doc.id]),
                }
                for doc in replay.visible
                if doc.id in replay.updates
            ],
        }

    @router.post("/api/v1/case-runs", status_code=202)
    def case_rules(body: CaseRulesInput):
        import uuid

        from .cases import case_signal, load_cases
        from .strategies import compare_rules

        case = load_cases(config.root / "data/presets/cases.json").get(body.case_id)
        if case is None or case.trade is None:
            raise ValueError("此案例没有配套的完整历史行情")
        quantity = body.quantity

        def operation(progress):
            snapshot = service.repo.get(case.trade.snapshot_id)
            signal = case_signal(case, snapshot)
            key = uuid.uuid4().hex
            progress("fixed_rules", 0, 5)
            rows = compare_rules(
                snapshot, config.runtime / "case-ledgers" / key / "ledger.sqlite", signal, quantity
            )
            return service.repo.save_run(
                "case-runs",
                {
                    "id": key,
                    "dataset_key": snapshot.digest,
                    "case_id": body.case_id,
                    "as_of": signal["day"],
                    "signal": signal,
                    "rows": rows,
                    "quantity": quantity,
                },
            )

        return service.jobs.submit(
            "case_rules", {"case_id": body.case_id, "quantity": quantity}, operation, body.request_key
        )

    @router.get("/api/v1/case-runs/{key}")
    def case_result(key: str):
        return service.repo.read_run("case-runs", key)

    @router.post("/api/v1/evaluations/{study_id}/audit")
    def evaluation_audit(study_id: str, body: EvaluationInput):
        from .evaluation_data import build_labels, load_study
        from .repurchase_replay import audit_source_replay

        manifest, snapshot = load_study(config.root, study_id)
        as_of = body.as_of
        if as_of not in manifest.cutoffs:
            raise ValueError("请选择评测清单中登记的截止日")
        return audit_source_replay(snapshot, as_of, build_labels(manifest, snapshot, as_of))

    @router.get("/api/v1/records")
    def records(dataset_key: str | None = None):
        return {"records": service.repo.records(dataset_key)}

    @router.get("/api/v1/datasets/{key}/documents/{document_id}")
    def document(key: str, document_id: str):
        snap = service.repo.get(key)
        doc = next((a for a in snap.announcements if a.id == document_id), None)
        if doc is None:
            raise HTTPException(404, "公告不存在")
        return {
            **doc.model_dump(mode="json"),
            "available_at": doc.available_at(snap.visibility_calendar).isoformat(),
        }

    @router.post("/api/v1/decision-runs")
    def decision(body: DecisionInput):
        return service.decision(
            body.dataset_key,
            body.symbols,
            body.as_of,
            body.params,
            body.cash,
            body.research_id,
            body.account_id,
            body.use_events,
            body.ai_review,
        )

    @router.post("/api/v1/decision-jobs", status_code=202)
    def decision_job(body: DecisionJobInput):
        inputs = body.model_dump(mode="json", exclude={"request_key"})
        return service.jobs.submit(
            "decision",
            inputs,
            lambda p: service.decision(
                body.dataset_key,
                body.symbols,
                body.as_of,
                body.params,
                body.cash,
                body.research_id,
                body.account_id,
                body.use_events,
                body.ai_review,
                p,
            ),
            body.request_key,
            lane="model" if body.ai_review == "deepseek" else "compute",
        )

    @router.get("/api/v1/decision-runs/{key}")
    def decision_result(key: str):
        return service.repo.read_run("decisions", key)

    @router.post("/api/v1/backtests", status_code=202)
    def backtest(body: BacktestInput):
        def operation(progress):
            result = service.backtest(
                body.dataset_key,
                body.symbols,
                body.start,
                body.end,
                body.cash,
                body.params,
                body.with_events,
                progress,
                body.research_from,
                body.ai_review,
                body.research_provider,
                body.research_inference,
            )
            return {"backtest_id": result["id"], "dataset_key": result["dataset_key"]}

        return service.jobs.submit(
            "backtest",
            body.model_dump(mode="json", exclude={"request_key"}),
            operation,
            body.request_key,
            lane="model" if body.ai_review or body.with_events and not body.research_from else "compute",
        )

    @router.get("/api/v1/backtests/{key}")
    def backtest_result(key: str):
        return service.repo.read_run("backtest-runs", key)

    @router.get("/api/v1/jobs")
    def jobs():
        return {
            "jobs": [
                {k: v for k, v in row.items() if k not in {"result", "inputs"}}
                | {
                    "dataset_key": row.get("inputs", {}).get("dataset_key")
                    or (row.get("result") or {}).get("dataset_key")
                    or (row.get("result") or {}).get("key"),
                    "provider": row.get("inputs", {}).get("provider"),
                    "settings_revision": row.get("inputs", {}).get("settings_revision"),
                    "result_partial": (row.get("result") or {}).get("data_status") == "partial",
                    "result_available": row["status"] == "succeeded"
                    or bool(
                        row["status"] in {"failed", "cancelled"}
                        and row["kind"] == "research"
                        and (row.get("result") or {}).get("research_id")
                    ),
                }
                for row in service.jobs.list()
            ]
        }

    @router.get("/api/v1/jobs/{key}")
    def job(key: str):
        row = service.jobs.view(key)
        model_run = row.get("model_run_id") or row.get("research_id")
        if model_run and row["status"] in {"running", "cancelling"}:
            try:
                endpoint = config.fast_url.removesuffix("v1/") + f"runs/{model_run}/status"
                row["model_activity"] = (
                    httpx.get(
                        endpoint, headers={"Authorization": f"Bearer {token}"}, timeout=1, trust_env=False
                    )
                    .raise_for_status()
                    .json()
                )
            except (httpx.HTTPError, ValueError):
                row["model_activity"] = {"available": False, "service_unreachable": True}
        return row

    @router.post("/api/v1/jobs/{key}/cancel")
    def cancel_job(key: str):
        row = service.jobs.cancel(key)
        model_run = row.get("model_run_id") or row.get("research_id")
        if model_run and row["status"] == "cancelling":
            try:
                endpoint = config.fast_url.removesuffix("v1/") + f"runs/{model_run}/cancel"
                httpx.post(
                    endpoint,
                    headers={"Authorization": f"Bearer {token}"},
                    json={},
                    timeout=2,
                    trust_env=False,
                ).raise_for_status()
            except httpx.HTTPError:
                # 即使模型服务已断开，业务作业仍保持取消标记，不会自动重试。
                pass
        return row

    @router.get("/api/v1/accounts")
    def accounts(dataset_key: str):
        return {"accounts": service.ledger(dataset_key).accounts()}

    @router.post("/api/v1/accounts")
    def account_create(body: AccountInput):
        ledger = service.ledger(body.dataset_key)
        summary = dataset_summary(ledger.snapshot, max_document_chars=config.max_document_chars)
        if str(body.on) not in summary["account_days"]:
            reasons = summary["disabled_trade_days"].get(str(body.on), ["日期不在资料交易日历内"])
            raise TradingError("；".join(reasons))
        return ledger.state(ledger.create_account(body.name, body.on, body.cash))

    @router.get("/api/v1/accounts/{key}")
    def account_get(key: str, dataset_key: str):
        return service.ledger(dataset_key).state(key)

    @router.get("/api/v1/accounts/{key}/quote")
    def account_quote(key: str, dataset_key: str, symbol: str):
        return service.ledger(dataset_key).quote(key, symbol)

    @router.post("/api/v1/accounts/{key}/orders")
    def order(key: str, body: OrderInput):
        provenance = None
        if body.decision_id:
            source = service.repo.read_run("decisions", body.decision_id)
            if source["dataset_key"] != service.repo.get(body.dataset_key).digest or (
                source["account_id"] and source["account_id"] != key
            ):
                raise ValueError("决策与账户或资料版本不一致")
            if source["as_of"] != body.expected_day or (
                source.get("account_version") and source["account_version"] != body.expected_version
            ):
                raise TradingError("建议生成后账户日期或状态已变化，请重新生成决策")
            row = next((r for r in source["decisions"] if r["symbol"] == body.symbol), None)
            if row is None:
                raise ValueError("决策没有包含所选证券")
            event = row["event"]
            provenance = {
                "run_id": event["research_id"] if event else source["id"],
                "as_of": source["as_of"],
                "snapshot_sha256": source["dataset_key"],
                "decision_id": source["id"],
                "plan_id": event["plan_id"] if event else None,
                "suggested_action": row["action"],
                "suggested_quantity": row["quantity"],
            }
        return service.ledger(body.dataset_key).submit(
            key,
            body.symbol,
            body.side,
            body.quantity,
            body.limit,
            body.request_key,
            provenance,
            expected_day=body.expected_day,
            expected_version=body.expected_version,
        )

    @router.post("/api/v1/accounts/{key}/advance")
    def advance(key: str, body: AccountOperation):
        return service.ledger(body.dataset_key).advance(
            key,
            body.request_key,
            expected_day=body.expected_day,
            expected_version=body.expected_version,
        )

    @router.post("/api/v1/accounts/{key}/orders/{order_id}/cancel")
    def cancel(key: str, order_id: str, body: AccountOperation):
        service.ledger(body.dataset_key).cancel(
            key,
            order_id,
            expected_day=body.expected_day,
            expected_version=body.expected_version,
        )
        return {"status": "cancelled"}

    app.include_router(router)
    return app
