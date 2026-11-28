"""HTML delivery, same-origin proxy and versioned list-cache regressions."""

import asyncio
import json
import mimetypes
import os
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from test_decisions import new_company_market

from jevstock.config import ROOT, Settings
from jevstock.data import Announcement, Snapshot
from jevstock.repository import Repository, dataset_summary
from jevstock.web import create_web_app


def test_web_shell_does_not_wait_for_models_or_expose_credentials(tmp_path):
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend/index.html").write_text("<!doctype html><title>Independent shell</title>")
    (tmp_path / "runtime").mkdir()
    (tmp_path / "runtime/local-token").write_text("local-secret-for-test")
    app = create_web_app(Settings(root=tmp_path))
    captured = []

    def backend(request):
        captured.append(request)
        return httpx.Response(200, json={"received": True})

    transport = httpx.AsyncClient(transport=httpx.MockTransport(backend))
    with TestClient(app, base_url="http://localhost:8501") as client:
        app.state.client = transport
        shell = client.get("/")
        assert shell.status_code == 200 and "Independent shell" in shell.text
        assert not captured and "local-secret-for-test" not in shell.text
        assert client.get("/_stcore/health").text == "ok"
        assert client.get("/", headers={"Host": "untrusted.invalid"}).status_code == 400
        assert client.post("/api/v1/accounts", json={}).status_code == 403
        assert (
            client.post(
                "/api/v1/accounts",
                json={},
                headers={"Origin": "https://outside.invalid", "X-JEVStock-Client": "web"},
            ).status_code
            == 403
        )
        response = client.post(
            "/api/v1/accounts",
            json={"name": "paper"},
            headers={"Origin": "http://localhost:8501", "X-JEVStock-Client": "web"},
        )
        assert response.status_code == 200
        assert captured[-1].headers["authorization"] == "Bearer local-secret-for-test"
        assert captured[-1].url.path == "/api/v1/accounts"
        assert "local-secret-for-test" not in response.text
        assert client.get("/api/v1/datasets", headers={"sec-fetch-site": "cross-site"}).status_code == 403
    asyncio.run(transport.aclose())


def test_web_static_modules_do_not_depend_on_streamlit_or_remote_cdn():
    # The default frontend must remain runnable without a package manager or third-party scripts.
    index = (ROOT / "frontend/index.html").read_text()
    assert 'src="/assets/app.js"' in index and 'href="/assets/styles.css"' in index
    assert "cdn." not in index and "streamlit" not in index.lower()
    assert (ROOT / "frontend/pages/accounts.js").exists()


def test_dataset_cache_invalidates_changed_files_and_separates_evaluation(tmp_path, monkeypatch):
    from jevstock import repository

    snapshot = new_company_market().model_dump(mode="json")
    repo = Repository(tmp_path)
    saved = repo.put(snapshot)
    path = tmp_path / "data/local" / f"snapshot-{saved['key']}.json"
    original = repository.load_snapshot
    calls = []

    def tracked(source):
        calls.append(source)
        return original(source)

    monkeypatch.setattr(repository, "load_snapshot", tracked)
    first = repo.summaries()
    assert first[0]["purpose"] == "test"
    assert repo.summaries() == first and calls == [path]
    snapshot["description"] = "new description and version"
    snapshot["kind"] = "source"  # Only tests catalog classification, not real-data acceptance.
    path.write_text(json.dumps(snapshot), encoding="utf-8")
    assert repo.summaries()[0]["description"] == snapshot["description"]
    assert len(calls) == 2
    evaluation = tmp_path / "data/local/evaluation/test/snapshot.json"
    evaluation.parent.mkdir(parents=True)
    snapshot["description"] = "pairing evaluation"
    evaluation.write_text(json.dumps(snapshot), encoding="utf-8")
    assert {row["purpose"] for row in repo.summaries()} == {"research", "evaluation"}


def test_record_index_refreshes_on_write_and_removal(tmp_path):
    repo = Repository(tmp_path)
    row = {"id": "a" * 32, "dataset_key": "sample", "as_of": "2024-06-03", "status": "completed"}
    repo.save_run("decisions", row)
    assert repo.records("sample")[0]["as_of"] == "2024-06-03"
    row["as_of"] = "2024-06-04"
    repo.save_run("decisions", row)
    assert repo.records("sample")[0]["as_of"] == "2024-06-04"
    (tmp_path / "runtime/decisions" / f"{row['id']}.json").unlink()
    assert repo.records("sample") == []


def test_date_capabilities_reject_unknown_market_flags_without_extending_rules():
    payload = new_company_market().model_dump(mode="json")
    snapshot = Snapshot.model_validate(payload)
    reviewed = dataset_summary(snapshot)
    assert reviewed["account_days"]
    day = payload["bars"][0]["date"]
    payload["bars"][0]["corporate_action"] = None
    unknown = dataset_summary(Snapshot.model_validate(payload))
    assert day not in unknown["account_days"]
    assert "历史市场状态尚未核验" in unknown["disabled_trade_days"][day]
    assert unknown["unsupported_rule_days"] == reviewed["unsupported_rule_days"]


def test_research_capabilities_distinguish_full_partial_and_unavailable_without_changing_inputs():
    source = new_company_market()
    base = {
        "symbol": source.companies[0].symbol,
        "role": "plan",
        "published_at": str(source.calendar[0]),
        "precision": "day",
        "source_url": "fixture://research-capability",
    }
    documents = [
        Announcement(**base, id="at-limit", title="可用测试公告", text="回" * 7000),
        Announcement(**base, id="too-long", title="超长测试公告", text="回" * 7043),
        Announcement(**base, id="empty", title="空正文测试公告", text="  "),
        Announcement(**base, id="partial", title="提取不全测试公告", text="回购", extraction="partial"),
    ]
    snapshot = source.model_copy(update={"announcements": documents})
    before = snapshot.model_dump(mode="json")
    capability = dataset_summary(snapshot)["research_capability"]
    assert capability["status"] == "partial" and capability["usable_documents"] == 1
    assert capability["max_document_chars"] == 7000
    assert {row["id"]: row["reason"] for row in capability["excluded_documents"]} == {
        "too-long": "too_long",
        "empty": "empty",
        "partial": "incomplete",
    }
    assert capability["excluded_documents"][0]["characters"] == 7043
    assert snapshot.model_dump(mode="json") == before
    usable = source.model_copy(update={"announcements": documents[:1]})
    assert dataset_summary(usable)["research_capability"]["status"] == "ready"
    blocked = source.model_copy(update={"announcements": documents[1:]})
    assert not dataset_summary(blocked)["research_available"]
    assert dataset_summary(blocked)["research_capability"]["status"] == "unavailable"


def test_event_overview_separates_rounds_and_does_not_hide_simultaneous_conflicts():
    from test_decisions import active_fact

    from jevstock.events import current_event_overview

    active = active_fact(new_company_market())
    completed = active.model_copy(
        update={"update_id": "completed", "state": "completed", "available_at": "2026-08-20T00:00:00+08:00"}
    )
    separate = completed.model_copy(update={"plan_id": "another-round", "update_id": "another"})
    overview = current_event_overview([active, completed, separate])
    assert len(overview) == 2 and all(row["state"] == "completed" for row in overview)
    disputed = completed.model_copy(update={"update_id": "contradictory", "state": "active"})
    conflict = current_event_overview([active, completed, disputed])[0]
    assert conflict["state"] == "review" and conflict["conflict"]
    assert set(conflict["evidence_ids"]) == {"completed", "contradictory"}
    assert active.state == "active"
    from datetime import date

    from jevstock.decisions import StrategyParams, decide, empty_account

    snapshot = new_company_market()
    on = date(2026, 8, 20)
    scope = [active.symbol]
    assert (
        decide(snapshot, on, scope, [active], empty_account("100000"), StrategyParams())[0]["action"] == "buy"
    )
    row = decide(
        snapshot, on, scope, [active, completed, disputed], empty_account("100000"), StrategyParams()
    )[0]
    assert row["action"] == "skip" and "事件待核验" in row["reasons"][0]


def test_browser_isolates_decisions_and_restores_failure_diagnostics(tmp_path):
    binary = os.environ.get("JEVSTOCK_BROWSER_EXECUTABLE")
    if not binary:
        pytest.skip("Set JEVSTOCK_BROWSER_EXECUTABLE to run the optional Chromium regression")
    playwright = pytest.importorskip("playwright.async_api")
    day, following = "2024-06-03", "2024-06-04"
    datasets = [
        {
            "key": key,
            "id": key,
            "kind": "synthetic",
            "purpose": "test",
            "companies": [{"symbol": "600001", "name": "Example"}],
            "sessions": [day, following],
            "account_days": [day, following],
            "disabled_trade_days": {},
            "announcement_count": 1,
            "bar_counts": {"600001": 2},
        }
        for key in ["A", "B"]
    ]
    suggestion = {
        "id": "decisionA",
        "dataset_key": "A",
        "as_of": day,
        "cash": "100000",
        "account_id": None,
        "account_version": None,
        "decisions": [{"symbol": "600001", "action": "buy", "quantity": 2300, "limit": "10.00"}],
    }
    error = 'Model timeout <img src=x onerror="window.untrustedExecuted=true">'
    failed = {
        "research_id": "failed-research",
        "dataset_key": "B",
        "as_of": day,
        "status": "failed",
        "profile": "fixture",
        "facts": [],
        "current_events": [],
        "error": error,
        "diagnostics": {
            "queries": [{"tool": "semantic_join", "sql": "SELECT '<script>untrusted</script>'"}],
            "model_calls": [{"stage": "slow", "success": False, "error_type": "TimeoutError"}],
            "steps": [{"stage": "semantic_join", "status": "failed"}],
        },
    }
    submitted, requests, browser_errors = [], [], []
    cancelled_job = {
        "id": "cancelled-research-job",
        "kind": "research",
        "lane": "model",
        "status": "cancelled",
        "stage": "cancelled",
        "inputs": {"dataset_key": "B"},
        "created_at": day + "T18:00:00+08:00",
        "finished_at": day + "T18:00:01+08:00",
        "error": "用户取消了研究；诊断已保存",
        "result": failed,
    }

    async def route(request):
        url = urlsplit(request.request.url)
        path = url.path
        if path == "/":
            return await request.fulfill(
                body=(ROOT / "frontend/index.html").read_text(encoding="utf-8"), content_type="text/html"
            )
        if path.startswith("/assets/"):
            asset = ROOT / "frontend" / path.removeprefix("/assets/")
            return await request.fulfill(
                body=asset.read_bytes(),
                content_type=mimetypes.guess_type(asset.name)[0] or "application/octet-stream",
            )
        api = path.removeprefix("/api/v1")
        requests.append((request.request.method, api))
        if api == "/datasets":
            value = {"datasets": datasets, "errors": []}
        elif api == "/health":
            value = {"profile": "fixture", "models": {"profile": "fixture", "providers": {}}}
        elif api == "/decision-runs/decisionA":
            value = suggestion
        elif api == "/accounts":
            key = parse_qs(url.query)["dataset_key"][0]
            value = {"accounts": [{"id": f"account{key}", "name": f"Account {key}", "day": day}]}
        elif api.endswith("/quote"):
            value = {
                "account_version": "v1",
                "name": "Example",
                "symbol": "600001",
                "day": day,
                "close_fen": 1000,
                "lower_fen": 900,
                "upper_fen": 1100,
                "can_submit": True,
                "sellable_shares": 0,
                "available_cash_fen": 10000000,
                "next_session": following,
            }
        elif api.endswith("/orders"):
            submitted.append(request.request.post_data_json)
            value = {"id": "test-order"}
        elif api.startswith("/accounts/"):
            value = {
                "id": api.rsplit("/", 1)[-1],
                "name": "Test account",
                "day": day,
                "version": "v1",
                "equity": 10000000,
                "initial_cash": 10000000,
                "available_cash": 10000000,
                "equity_history": [],
                "positions": [],
                "orders": [],
                "cash_events": [],
                "last_advance": None,
            }
        elif api == "/records":
            value = {
                "records": [
                    {
                        "id": failed["research_id"],
                        "kind": "research",
                        "dataset_key": "B",
                        "as_of": day,
                        "created_at": day + "T18:00:00+08:00",
                        "status": "failed",
                    }
                ]
            }
        elif api == "/jobs":
            value = {"jobs": []}
        elif api == "/jobs/cancelled-research-job":
            value = cancelled_job
        elif api == "/jobs/cancelled-empty-job":
            value = cancelled_job | {
                "id": "cancelled-empty-job",
                "error": "用户取消了排队任务",
                "result": None,
            }
        elif api == "/research-runs/failed-research/facts":
            value = failed
        else:
            return await request.fulfill(status=404, json={"detail": f"Unexpected test request: {api}"})
        await request.fulfill(json=value)

    async def run():
        async with playwright.async_playwright() as engine:
            browser = await engine.chromium.launch(executable_path=binary, chromium_sandbox=True)
            try:
                page = await browser.new_page()
                page.on("pageerror", lambda exc: browser_errors.append(str(exc)))
                await page.route("http://localhost/**", route)
                await page.goto(
                    "http://localhost/?view=account&dataset=A&account=accountA"
                    "&decision=decisionA&decision_symbol=600001"
                )
                await playwright.expect(page.locator('[name="quantity"]')).to_have_value("2300")
                await page.get_by_role("button", name="提交买入委托", exact=True).click()
                await playwright.expect(page.locator("#toast")).to_have_text("委托已提交，尚未成交。")
                assert submitted[-1]["decision_id"] == "decisionA"

                await page.select_option("#dataset-select", "B")
                await playwright.expect(page.locator('[name="quantity"]')).to_have_value("100")
                assert "decision" not in parse_qs(urlsplit(page.url).query)
                assert await page.locator('[name="limit"]').input_value() == ""
                await page.locator('[name="limit"]').fill("10.00")
                await page.get_by_role("button", name="提交买入委托", exact=True).click()
                await playwright.expect(page.locator("#toast")).to_have_text("委托已提交，尚未成交。")
                assert submitted[-1]["dataset_key"] == "B" and submitted[-1]["decision_id"] is None

                # A stale bookmark must not repopulate a new dataset's draft or block manual trading.
                await page.goto(
                    "http://localhost/?view=account&dataset=B&account=accountB"
                    "&decision=decisionA&decision_symbol=600001"
                )
                await playwright.expect(page.locator('[name="quantity"]')).to_have_value("100")
                assert "decision" not in parse_qs(urlsplit(page.url).query)
                draft = await page.evaluate("window.jevstock.state.drafts.get('B:account')")
                assert "decision_id" not in draft and "decision_dataset_key" not in draft

                await page.locator('a[data-view="history"]').click()
                await page.get_by_role("button", name="打开结果", exact=True).click()
                await playwright.expect(page.get_by_role("heading", name="研究失败诊断")).to_be_visible()
                output = page.locator('[data-result-kind="research"]')
                await playwright.expect(output.locator(".notice.error")).to_have_text(error)
                assert "TimeoutError" in await output.inner_text()
                assert "SELECT '<script>untrusted</script>'" in await output.inner_text()
                assert await output.locator("script, img").count() == 0
                assert await page.evaluate("window.untrustedExecuted") is None
                assert await output.get_by_role("button", name="下一步：生成决策建议").count() == 0
                assert [(method, path) for method, path in requests if method == "POST"] == [
                    ("POST", "/accounts/accountA/orders"),
                    ("POST", "/accounts/accountB/orders"),
                ]
                assert not browser_errors
                await page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
                await page.screenshot(path=str(tmp_path / "failure-diagnostics.png"), full_page=True)
                await page.evaluate(
                    "localStorage.setItem('jev-active-jobs', JSON.stringify(['cancelled-research-job', 'cancelled-empty-job']))"
                )
                await page.goto("http://localhost/?view=research&dataset=B")
                cancelled = page.locator(".task-card").filter(has_text="用户取消了研究；诊断已保存")
                await playwright.expect(cancelled).to_contain_text("已取消")
                assert "已完成" not in await cancelled.inner_text()
                empty_cancel = page.locator(".task-card").filter(has_text="用户取消了排队任务")
                await playwright.expect(empty_cancel).to_contain_text("已取消")
                assert await empty_cancel.get_by_role("button", name="查看诊断 →", exact=True).count() == 0
                await cancelled.get_by_role("button", name="查看诊断 →", exact=True).click()
                await playwright.expect(page.get_by_role("heading", name="研究失败诊断")).to_be_visible()
                output = page.locator('[data-result-kind="research"]')
                await playwright.expect(output.locator(".notice.error")).to_have_text(error)
                assert await output.get_by_role("button", name="下一步：生成决策建议").count() == 0
                assert len(submitted) == 2
                assert not browser_errors
            finally:
                await browser.close()

    asyncio.run(run())


def test_browser_agent_pool_routes_settings_progress_and_saved_reports(tmp_path):
    binary = os.environ.get("JEVSTOCK_BROWSER_EXECUTABLE")
    if not binary:
        pytest.skip("Set JEVSTOCK_BROWSER_EXECUTABLE to run the optional Chromium regression")
    playwright = pytest.importorskip("playwright.async_api")
    from jevstock.decisions import StrategyParams

    days = ["2024-06-03", "2024-06-04"]
    dataset = {
        "key": "A",
        "id": "A",
        "kind": "synthetic",
        "purpose": "test",
        "companies": [{"symbol": "600001", "name": "Example"}],
        "sessions": days,
        "account_days": days,
        "disabled_trade_days": {},
        "announcement_count": 1,
        "bar_counts": {"600001": 2},
    }
    pool = {
        "priority": ["deepseek", "gpt_astra"],
        "fallback_on_unavailable": True,
        "gpt_astra": {"model": "gpt-6-astra", "reasoning_effort": "max"},
        "revision": "pool1",
    }
    agents = {
        "deepseek": {
            "configured": False,
            "display_name": "DeepSeek Flash",
            "model": "deepseek-flash",
            "tier": "medium",
            "reason": "not configured",
        },
        "gpt_astra": {
            "configured": True,
            "display_name": "GPT Astra max",
            "model": "gpt-6-astra",
            "reasoning_effort": "max",
            "tier": "slow",
            "mode": "login",
        },
    }
    health = {
        "profile": "fixture",
        "models": {
            "profile": "fixture",
            "providers": {
                "deepseek": {"available": False},
                "codex_deep": {"available": True},
                "auto": {"available": True, "priority": pool["priority"], "agents": agents},
            },
        },
    }
    providers = {
        name: {
            "mode": "api" if name == "deepseek" else "login",
            "model": name,
            "timeout_seconds": 60,
            "revision": "connection1",
            "key_configured": False,
            "key_source": "none",
            "storage": "local encrypted settings",
        }
        for name in ["deepseek", "codex"]
    }
    reason = 'unavailable <img src=x onerror="window.untrustedExecuted=true">'
    saved = {
        "research_id": "saved-auto",
        "dataset_key": "A",
        "as_of": days[-1],
        "status": "completed",
        "profile": "fixture",
        "facts": [],
        "current_events": [],
        "pending": [],
        "model_provider": "auto",
        "inference_path": "cascade",
        "agent_route": {
            "configuration": json.loads(json.dumps(pool)),
            "configuration_sha256": "saved-hash",
            "selected_agent": "gpt_astra",
            "agents": json.loads(json.dumps(agents)),
            "transitions": [{"from_agent": "deepseek", "to_agent": "gpt_astra", "reason": reason}],
            "attempt_count": 2,
            "successful_calls": 1,
        },
    }
    submitted, jobs, browser_errors = [], {}, []
    state = {"finish_auto": False}
    saved_backtest = {
        "id": "saved-pool",
        "dataset_key": "A",
        "start": days[0],
        "end": days[-1],
        "params": StrategyParams().model_dump(),
        "research_ids": ["saved-auto"],
        "new_model_calls": 1,
        "differences": [],
        "reuse_contract": {"research_provider": "auto", "research_inference": "cascade"},
        "groups": [
            {
                "group": "cash",
                "initial_cash_fen": 10000000,
                "pnl_fen": 0,
                "return": 0,
                "max_drawdown": 0,
                "fees_fen": 0,
                "filled_orders": 0,
                "orders": [],
                "decisions": [],
                "open_positions": [],
                "equity_history": [{"day": day, "total": 10000000} for day in days],
            }
        ],
    }

    async def route(request):
        path = urlsplit(request.request.url).path
        if path == "/":
            return await request.fulfill(
                body=(ROOT / "frontend/index.html").read_text(encoding="utf-8"), content_type="text/html"
            )
        if path.startswith("/assets/"):
            asset = ROOT / "frontend" / path.removeprefix("/assets/")
            return await request.fulfill(
                body=asset.read_bytes(),
                content_type=mimetypes.guess_type(asset.name)[0] or "application/octet-stream",
            )
        api = path.removeprefix("/api/v1")
        if request.request.method == "POST":
            payload = request.request.post_data_json
            submitted.append((api, payload))
            if api == "/model-agent-settings":
                pool.update(payload)
                pool["revision"] = f"pool{len(submitted)}"
                return await request.fulfill(json={"providers": providers, "agent_pool": pool})
            key = f"job{len(submitted)}"
            kind = (
                "research" if api == "/research-runs" else "backtest" if api == "/backtests" else "model_test"
            )
            job = {
                "id": key,
                "kind": kind,
                "status": "succeeded",
                "stage": "completed",
                "lane": "model",
                "inputs": payload,
                "created_at": days[0] + "T10:00:00Z",
                "finished_at": days[0] + "T10:00:01Z",
                "result": saved,
            }
            if kind == "model_test":
                job["inputs"] = {"provider": "gpt_astra", "settings_revision": pool["revision"]}
                job["result"] = {"model": pool["gpt_astra"]["model"], "elapsed_ms": 10}
            elif kind == "backtest":
                job.update(status="cancelled", stage="cancelled", result=None)
            elif payload["provider"] == "auto":
                job.update(
                    status="running",
                    stage="model_research",
                    finished_at=None,
                    model_activity={
                        "available": True,
                        "fast_completed": 2,
                        "agent_completed": {"gpt_astra": 1},
                        "current": {
                            "stage": "slow",
                            "phase": "switching_agent",
                            "agent_id": "gpt_astra",
                            "display_name": "GPT Astra max",
                            "model": "gpt-6-astra",
                            "reasoning_effort": "max",
                            "started_at": 1,
                            "items": 1,
                            "reason": reason,
                        },
                    },
                )
            else:
                job["result"] = {k: v for k, v in saved.items() if k != "agent_route"} | {
                    "research_id": key,
                    "model_provider": payload["provider"],
                }
            jobs[key] = job
            return await request.fulfill(json=job)
        if api == "/datasets":
            value = {"datasets": [dataset], "errors": []}
        elif api == "/health":
            value = health
        elif api == "/configuration":
            value = {"strategy": StrategyParams().model_dump()}
        elif api == "/records":
            value = {
                "records": [
                    {
                        "id": "old-experiment",
                        "kind": "backtest",
                        "has_event_research": True,
                        "status": "completed",
                        "as_of": days[-1],
                        "created_at": days[-1] + "T18:00:00Z",
                    }
                ]
            }
        elif api == "/model-settings":
            value = {"providers": providers, "agent_pool": pool}
        elif api == "/jobs":
            value = {
                "jobs": [
                    {
                        **j,
                        "provider": j["inputs"].get("provider"),
                        "settings_revision": j["inputs"].get("settings_revision"),
                    }
                    for j in jobs.values()
                ]
            }
        elif api.startswith("/jobs/"):
            value = jobs[api.rsplit("/", 1)[-1]]
            if (
                value["kind"] == "research"
                and value["inputs"].get("provider") == "auto"
                and state["finish_auto"]
            ):
                value.update(status="succeeded", stage="completed", finished_at=days[0] + "T10:00:01Z")
        elif api == "/research-runs/saved-auto/facts":
            value = saved
        elif api == "/backtests/saved-pool":
            value = saved_backtest
        elif api == "/backtests/saved-replay":
            value = saved_backtest | {
                "id": "saved-replay",
                "event_research": "frozen_reports",
                "new_model_calls": 0,
                "research_from": "saved-pool",
                "reuse_contract": {"model_versions": "recorded in research_sources"},
            }
        else:
            return await request.fulfill(status=404, json={"detail": f"Unexpected test request: {api}"})
        await request.fulfill(json=value)

    async def run():
        async with playwright.async_playwright() as engine:
            browser = await engine.chromium.launch(executable_path=binary, chromium_sandbox=True)
            try:
                page = await browser.new_page(viewport={"width": 1440, "height": 1000})
                page.on("pageerror", lambda exc: browser_errors.append(str(exc)))
                await page.route("http://localhost/**", route)
                await page.goto("http://localhost/?view=research&dataset=A")
                await page.get_by_role("button", name="自动级联 · Laya＋可用核验服务", exact=True).click()
                await playwright.expect(page.locator(".model-status")).to_contain_text("GPT Astra max")
                await playwright.expect(page.locator(".model-status")).to_contain_text("正在切换")
                assert submitted[-1][1]["provider"] == "auto"
                assert submitted[-1][1]["inference"] == "cascade"
                assert submitted[-1][1]["mode"] == "full"
                assert await page.locator(".model-status img").count() == 0
                state["finish_auto"] = True
                output = page.locator('[data-result-kind="research"]')
                await playwright.expect(output).to_contain_text("本次实际核验")
                await playwright.expect(output).to_contain_text("gpt-6-astra")
                assert reason in await output.inner_text()
                assert await output.locator("img").count() == 0

                # The new preset must not change either existing button's request semantics.
                health["models"]["providers"]["deepseek"]["available"] = True
                for label, provider, inference in [
                    ("⚡ 快速核验 · DeepSeek Flash", "deepseek", "direct"),
                    ("🔎 深度核验 · Codex", "codex_deep", "cascade"),
                ]:
                    async with page.expect_response("**/api/v1/research-runs"):
                        await page.get_by_role("button", name=label, exact=True).click()
                    assert submitted[-1][1]["provider"] == provider
                    assert submitted[-1][1]["inference"] == inference

                await page.locator("#service-button").click()
                form = page.locator(".agent-pool-form")
                await playwright.expect(form).to_be_visible()
                await form.locator('[name="preferred"]').select_option("gpt_astra")
                await form.locator('[name="astra_model"]').fill("future-config-model")
                await form.locator('[name="astra_effort"]').select_option("high")
                await playwright.expect(
                    form.get_by_role("button", name="测试 GPT Astra 已保存档位")
                ).to_be_disabled()
                await form.get_by_role("button", name="保存模型池", exact=True).click()
                await playwright.expect(
                    form.get_by_role("button", name="测试 GPT Astra 已保存档位")
                ).to_be_enabled()
                assert pool["priority"] == ["gpt_astra", "deepseek"]
                assert pool["gpt_astra"] == {"model": "future-config-model", "reasoning_effort": "high"}
                await form.get_by_role("button", name="测试 GPT Astra 已保存档位").click()
                await playwright.expect(form.locator(".provider-test-status")).to_contain_text("测试通过")
                assert submitted[-1][0] == "/model-tests/gpt_astra"
                await form.locator('[name="enable_deepseek"]').uncheck()
                await form.locator('[name="enable_gpt_astra"]').uncheck()
                await form.get_by_role("button", name="保存模型池", exact=True).click()
                await playwright.expect(form.locator('[name="enable_gpt_astra"]')).not_to_be_checked()
                await playwright.expect(
                    form.get_by_role("button", name="测试 GPT Astra 已保存档位")
                ).to_be_enabled()
                assert pool["priority"] == []
                assert "测试通过" not in await form.locator(".provider-test-status").inner_text()

                # Saved execution is independent of changed model settings and makes no new calls.
                count = len(submitted)
                await page.goto("http://localhost/?view=research&dataset=A&kind=research&run=saved-auto")
                output = page.locator('[data-result-kind="research"]')
                await playwright.expect(output).to_contain_text("gpt-6-astra")
                assert "future-config-model" not in await output.inner_text()
                assert len(submitted) == count
                await page.screenshot(path=str(tmp_path / "agent-route-restored.png"), full_page=True)
                health["models"]["providers"]["auto"].update(available=False, reason="No enabled reviewer")
                await page.get_by_role("button", name="自动级联 · Laya＋可用核验服务", exact=True).click()
                await playwright.expect(page.locator("#service-dialog")).to_be_visible()
                assert len(submitted) == count
                await page.keyboard.press("Escape")

                await page.locator('a[data-view="backtest"]').click()
                await page.locator('[name="mode"]').select_option("live")
                await playwright.expect(page.locator('[name="research_provider"]')).to_have_value("codex")
                await page.locator('[name="research_provider"]').select_option("auto")
                async with page.expect_response("**/api/v1/backtests"):
                    await page.get_by_role("button", name="运行历史验证", exact=True).click()
                assert submitted[-1][1]["research_provider"] == "auto"
                assert submitted[-1][1]["research_inference"] == "cascade"
                await page.locator('[name="mode"]').select_option("replay")
                await playwright.expect(page.locator('[name="research_provider"]')).to_be_hidden()
                async with page.expect_response("**/api/v1/backtests"):
                    await page.get_by_role("button", name="运行历史验证", exact=True).click()
                assert submitted[-1][1]["research_from"] == "old-experiment"
                assert "research_provider" not in submitted[-1][1]
                count = len(submitted)
                for run_id, expected in [
                    ("saved-pool", {"research_provider": "auto", "research_inference": "cascade"}),
                    ("saved-replay", {}),
                ]:
                    await page.goto(f"http://localhost/?view=backtest&dataset=A&kind=backtest&run={run_id}")
                    provenance = page.locator("details").filter(
                        has=page.get_by_text("本次参数与研究来源", exact=True)
                    )
                    await provenance.locator("summary").click()
                    values = json.loads(await provenance.locator("pre").inner_text())
                    assert {
                        k: values[k] for k in ("research_provider", "research_inference") if k in values
                    } == expected
                assert len(submitted) == count
                assert await page.evaluate("window.untrustedExecuted") is None
                assert not browser_errors
            finally:
                await browser.close()

    asyncio.run(run())
