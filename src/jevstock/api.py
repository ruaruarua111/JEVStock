"""Local business API. The model adapter remains a separate service on 8765."""

from __future__ import annotations

import hmac
from contextlib import asynccontextmanager
from datetime import date
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import Field

from .application import Application
from .collection import CollectionRequest
from .config import Settings
from .data import StrictModel
from .decisions import StrategyParams, default_params
from .repository import dataset_summary
from .trading import TradingError


class ResearchInput(StrictModel):
    dataset_key: str
    symbols: list[str] = Field(min_length=1, max_length=30)
    as_of: date
    mode: Literal["full", "fast", "slow", "cascade"] = "full"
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


class BacktestInput(StrictModel):
    dataset_key: str
    symbols: list[str] = Field(min_length=1, max_length=30)
    start: date
    end: date
    params: StrategyParams = Field(default_factory=default_params)
    cash: str = "100000.00"
    with_events: bool = True
    research_from: str | None = None
    request_key: str = Field(min_length=1, max_length=150)


class CollectInput(CollectionRequest):
    request_key: str = Field(min_length=1, max_length=150)


class AccountInput(StrictModel):
    dataset_key: str
    name: str = Field(min_length=1, max_length=100)
    on: date
    cash: str = "100000.00"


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
        return {
            "status": "ok",
            "profile": config.profile,
            "models": model,
            "strategy": default_params().model_dump(),
        }

    @router.get("/api/v1/datasets")
    def datasets():
        rows = [dataset_summary(s) for _, s in service.repo.datasets()]
        return {"datasets": rows, "errors": service.repo.errors}

    @router.get("/api/v1/datasets/{key}")
    def dataset(key: str):
        snap = service.repo.get(key)
        return {"summary": dataset_summary(snap), "prices": [b.model_dump(mode="json") for b in snap.bars]}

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
            "collection", inputs, lambda p: service.collect(request, p), body.request_key
        )

    @router.post("/api/v1/research-runs", status_code=202)
    def research(body: ResearchInput):
        inputs = body.model_dump(mode="json", exclude={"request_key"})
        return service.jobs.submit(
            "research",
            inputs,
            lambda p: service.research(
                body.dataset_key, body.symbols, body.as_of, body.mode, p, body.request
            ),
            body.request_key,
        )

    @router.get("/api/v1/research-runs/{key}")
    def research_result(key: str):
        return service.repo.read_run("runs", key)

    @router.get("/api/v1/research-runs/{key}/facts")
    def research_facts(key: str):
        return service.restore_research(key)

    @router.get("/api/v1/records")
    def records(dataset_key: str | None = None):
        rows = []
        for folder, kind in (("runs", "research"), ("decisions", "decision"), ("backtest-runs", "backtest")):
            for record in service.repo.runs(folder):
                source = record.get("dataset_key") or record.get("snapshot", {}).get("sha256")
                if dataset_key and source != dataset_key:
                    continue
                rows.append(
                    {
                        "id": record["id"],
                        "kind": kind,
                        "dataset_key": source,
                        "created_at": record.get("created_at", ""),
                        "as_of": record.get("as_of")
                        or record.get("task", {}).get("as_of")
                        or record.get("end"),
                        "status": record.get("status", "completed"),
                        "has_event_research": bool(record.get("research_ids")),
                    }
                )
        return {"records": sorted(rows, key=lambda r: r["created_at"], reverse=True)}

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
            )
            return {"backtest_id": result["id"], "dataset_key": result["dataset_key"]}

        return service.jobs.submit(
            "backtest", body.model_dump(mode="json", exclude={"request_key"}), operation, body.request_key
        )

    @router.get("/api/v1/backtests/{key}")
    def backtest_result(key: str):
        return service.repo.read_run("backtest-runs", key)

    @router.get("/api/v1/jobs")
    def jobs():
        return {
            "jobs": [
                {k: v for k, v in row.items() if k not in {"result", "inputs"}} for row in service.jobs.list()
            ]
        }

    @router.get("/api/v1/jobs/{key}")
    def job(key: str):
        return service.jobs.get(key)

    @router.get("/api/v1/accounts")
    def accounts(dataset_key: str):
        return {"accounts": service.ledger(dataset_key).accounts()}

    @router.post("/api/v1/accounts")
    def account_create(body: AccountInput):
        ledger = service.ledger(body.dataset_key)
        return ledger.state(ledger.create_account(body.name, body.on, body.cash))

    @router.get("/api/v1/accounts/{key}")
    def account_get(key: str, dataset_key: str):
        return service.ledger(dataset_key).state(key)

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
