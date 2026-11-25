"""HTML delivery, same-origin proxy and versioned list-cache regressions."""

import asyncio
import json

import httpx
from fastapi.testclient import TestClient
from test_decisions import new_company_market

from jevstock.config import ROOT, Settings
from jevstock.data import Snapshot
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
