from datetime import date

import pytest

from jevstock.data import Announcement, Snapshot
from jevstock.repurchase_replay import replay_announcements
from jevstock.research import ResearchEngine, compile_task
from jevstock.trading import Ledger, TradingError

pytestmark = pytest.mark.integration


def test_over_limit_document_is_excluded_from_models_even_when_excess_is_whitespace(snapshot, server_factory):
    from jevstock.repository import dataset_summary

    payload = snapshot.model_dump(mode="json")
    plan = next(d for d in payload["announcements"] if d["id"] == "p-b1")
    plan["text"] += " OVER_LIMIT_PLAN_PROBE"
    plan["text"] = plan["text"].ljust(7001)
    plan.update(sha256="", plan_keys=None, key_evidence="")
    changed = Snapshot.model_validate(payload)
    summary = dataset_summary(changed)
    assert "p-b1" in {d["id"] for d in summary["research_capability"]["excluded_documents"]}
    with server_factory() as config:
        task = compile_task("核验回购", ["600101"], date(2026, 10, 14), changed)
        report = ResearchEngine(config).run(changed, task, enrich=False)
        assert any(p["id"] == "p-b1" for p in report["pending"])
        inputs = config.root / "inputs.jsonl"
        assert "OVER_LIMIT_PLAN_PROBE" not in (inputs.read_text() if inputs.exists() else "")


def test_native_pruning_cascade_unknown_and_duplicates(snapshot, server_factory):
    with server_factory() as config:
        task = compile_task(
            "整理回购事件", [c.symbol for c in snapshot.companies], date(2026, 10, 15), snapshot
        )
        full = ResearchEngine(config).run(snapshot, task, "full", enrich=False)
        baseline = ResearchEngine(config).run(snapshot, task, "cascade", enrich=False)
        assert full["status"] == "completed", full.get("error")
        assert baseline["status"] == "completed", baseline.get("error")
        pairs = lambda r: {(e["plan_id"], e["update_id"]) for e in r["events"]}
        expected = {
            ("p-a1", "u-a1"),
            ("p-a1", "u-a1-copy"),
            ("p-a2", "u-a2"),
            ("p-b1", "u-b1"),
            ("p-c1", "u-c1"),
            ("p-a1", "u-a3"),
        }
        assert pairs(full) == pairs(baseline) == expected
        query, comparison = full["queries"][0], baseline["queries"][0]
        assert "doc_id_hex" not in query["sql"] and "doc_id_hex" not in comparison["sql"]
        assert "JEV" in query["explain"] and "SEMANTIC" in query["explain"]
        assert query["stats"][0]["pairs"] < comparison["stats"][0]["pairs"]
        assert query["stats"][0]["cascade_items"] > 0
        assert query["stats"][0]["index_candidate_pairs"] > 0
        assert not any(e["update_id"] in {"u-a4", "u-c-day"} for e in full["events"])


def test_only_asof_selected_complete_documents_reach_models(snapshot, server_factory):
    with server_factory() as config:
        task = compile_task("核验 600101 回购", ["600101"], date(2026, 10, 14), snapshot)
        result = ResearchEngine(config).run(snapshot, task)
        assert result["status"] == "completed", result.get("error")
        assert [e["status"] for e in result["events"]] == ["已完成"]
        assert result["conclusion"] == "matched"
        assert {d["id"] for d in result["input_scope"]["visible_documents"]} == {"p-b1", "u-b1"}
        assert result["input_scope"]["cutoff"] == "2026-10-14T15:00:00+08:00"
        assert result["boundary_queries"][1]["parameters"] == ["update", "2026-10-14T15:00:00+08:00"]
        assert result["queries"][0]["result_rows"][0]["update_id"] == "u-b1"
        assert result["model_calls"] and all(c["run_id"] == result["id"] for c in result["model_calls"])
        inputs = (config.root / "inputs.jsonl").read_text(encoding="utf-8")
        assert "B-2026-01" in inputs
        for forbidden in ["A-2026-01", "累计回购 9000", "员工激励", "提取失败"]:
            assert forbidden not in inputs


def test_full_pruning_keeps_the_index_and_checks_plan_time_before_inference(snapshot, server_factory):
    payload = snapshot.model_dump(mode="json")
    payload["announcements"].append(
        {
            "id": "later-plan",
            "symbol": "600101",
            "role": "plan",
            "title": "后来才披露的回购方案",
            "published_at": "2026-10-15T08:00:00+08:00",
            "text": "回购方案 TIME_ORDER_PROBE 只有在更新之后才披露。",
            "source_url": "fixture://repurchase/later-plan",
        }
    )
    changed = Snapshot.model_validate(payload)
    task = compile_task("核验回购", ["600101"], date(2026, 10, 15), changed)
    with server_factory() as config:
        engine = ResearchEngine(config)
        full = engine.run(changed, task, enrich=False)
        assert full["status"] == "completed", full.get("error")
        assert full["queries"][0]["stats"][0]["index_candidate_pairs"] > 0
        assert "TIME_ORDER_PROBE" not in (config.root / "inputs.jsonl").read_text(encoding="utf-8")
        assert {e["plan_id"] for e in full["events"]} == {"p-b1"}
        baseline = engine.run(changed, task, mode="cascade", enrich=False)
        assert baseline["queries"][0]["stats"][0]["pairs"] > full["queries"][0]["stats"][0]["pairs"]
        assert "TIME_ORDER_PROBE" in (config.root / "inputs.jsonl").read_text(encoding="utf-8")


def test_outage_is_failed_not_no_matches(snapshot, server_factory):
    with server_factory(failure=True) as config:
        task = compile_task("回购研究", ["600100"], date(2026, 10, 14), snapshot)
        result = ResearchEngine(config).run(snapshot, task)
        assert result["status"] == "failed"
        assert result["conclusion"] == "model_or_tool_failure"
        assert result["events"] == []
        assert result["error"]
        assert result["queries"][0]["stats"][0]["errors"] > 0


def test_weekend_disclosures_retain_their_order_in_research_and_replay(snapshot, server_factory):
    friday, saturday, monday = date(2026, 10, 16), date(2026, 10, 17), date(2026, 10, 19)
    docs = {d.id: d.model_dump(exclude={"sha256"}) for d in snapshot.announcements}
    prior = docs["p-b1"] | {"precision": "day", "published_at": friday.isoformat()}
    later = prior | {
        "id": "later",
        "published_at": saturday.isoformat(),
        "text": "公告编号：临2026-017。周六方案。" + prior["text"],
    }
    update = docs["u-b1"] | {
        "precision": "day",
        "published_at": friday.isoformat(),
        "text": "具体详见《股份回购报告书》（公告编号：临2026-017）。" + docs["u-b1"]["text"],
    }
    payload = snapshot.model_dump() | {"announcements": [prior, later, update]}
    sample = Snapshot.model_validate(payload)
    assert all(d.available_at(sample.calendar).date() == monday for d in sample.announcements)
    task = compile_task("核验回购", ["600101"], monday, sample)
    with server_factory() as config:
        engine = ResearchEngine(config)
        full = engine.run(sample, task, mode="full", enrich=False)
        assert full["status"] == "completed", full.get("error")
        assert {e["plan_id"] for e in full["events"]} == {"p-b1"}
        assert "周六方案" not in (config.root / "inputs.jsonl").read_text(encoding="utf-8")
        baseline = engine.run(sample, task, mode="cascade", enrich=False)
        assert {r["plan_id"] for r in baseline["queries"][0]["result_rows"]} == {"p-b1", "later"}
        assert {e["plan_id"] for e in baseline["events"]} == {"p-b1"}

    evidence_sample = Snapshot.model_validate(
        payload
        | {
            "kind": "source",
            "bars": [],
            "announcements": [
                doc | {"source_url": f"https://example.test/{doc['id']}.pdf"}
                for doc in payload["announcements"]
            ],
        }
    )
    replay = replay_announcements(evidence_sample, monday, ["600101"])
    assert replay.updates["u-b1"].plan_id is None
    assert {pair.plan_id: pair.time_pass for pair in replay.pairs} == {"p-b1": True, "later": False}


@pytest.mark.parametrize(
    "symbol,as_of,forbidden",
    [
        ("600100", date(2026, 10, 14), ["累计回购 9000", "累计回购 3000"]),
        ("600102", date(2026, 10, 15), ["累计成交 1200", "仅有封面"]),
    ],
)
def test_future_same_company_and_day_precision_do_not_reach_models(
    snapshot, server_factory, symbol, as_of, forbidden
):
    with server_factory() as config:
        result = ResearchEngine(config).run(snapshot, compile_task("回购研究", [symbol], as_of, snapshot))
        assert result["status"] != "failed", result.get("error")
        inputs = (config.root / "inputs.jsonl").read_text(encoding="utf-8")
        assert all(text not in inputs for text in forbidden)
        assert all(
            d["available_at"] <= result["input_scope"]["cutoff"]
            for d in result["input_scope"]["visible_documents"]
        )


def test_partial_documents_visible_as_pending(snapshot, server_factory):
    with server_factory() as config:
        task = compile_task("回购研究", ["600102"], date(2026, 10, 16), snapshot)
        result = ResearchEngine(config).run(snapshot, task)
        assert result["status"] == "partial"
        assert result["conclusion"] == "insufficient_evidence"
        assert "u-c-bad" in {p["id"] for p in result["pending"]}
        assert "u-c-day" in {e["update_id"] for e in result["events"]}
        day_only = next(e for e in result["events"] if e["update_id"] == "u-c-day")
        assert day_only["available_at"] == "2026-10-16T00:00:00+08:00"


def test_insufficient_and_negative_results_are_distinct(snapshot, server_factory):
    with server_factory() as config:
        engine = ResearchEngine(config)
        early = engine.run(snapshot, compile_task("回购研究", ["600101"], date(2026, 10, 12), snapshot))
        negative = engine.run(
            snapshot, compile_task("只看已终止回购", ["600101"], date(2026, 10, 14), snapshot)
        )
        assert early["conclusion"] == "insufficient_evidence" and early["pending"]
        assert negative["conclusion"] == "no_match" and negative["status"] == "completed"
        assert not negative["events"] and negative["model_calls"]


def test_complete_research_buy_advance_sell_flow(snapshot, server_factory, tmp_path):
    with server_factory() as config:
        task = compile_task("整理回购进展", ["600100"], date(2026, 10, 14), snapshot)
        result = ResearchEngine(config).run(snapshot, task)
        assert result["status"] == "completed"
        assert {e["status"] for e in result["events"]} == {"进行中", "已终止"}
        ledger = Ledger(tmp_path / "ledger.sqlite", snapshot)
        account = ledger.create_account("flow", task.as_of)
        symbol = result["events"][0]["symbol"]
        order = ledger.submit(account, symbol, "buy", 100, "11.00", "buy-1")
        assert ledger.submit(account, symbol, "buy", 100, "11.00", "buy-1")["id"] == order["id"]
        day = ledger.advance(account, "day-1")
        assert day["orders"][0]["state"] == "filled"
        assert ledger.advance(account, "day-1") == day
        with pytest.raises(TradingError, match=r"T\+1"):
            ledger.submit(account, symbol, "sell", 100, "10.00", "same-day-sell")
        ledger.advance(account, "settle")
        ledger.submit(account, symbol, "sell", 100, "10.00", "sell-1")
        ledger.advance(account, "day-3")
        final = ledger.state(account)
        assert not final["positions"]
        assert final["frozen_cash"] == 0
        assert final["cash"] == sum(e["delta"] for e in final["cash_events"])
        assert final["realized"] == final["cash"] - final["initial_cash"]
        assert len(final["cash_events"]) == 3


def test_source_mode_cannot_use_fixture(snapshot, server_factory):
    with server_factory() as config:
        real = snapshot.model_copy(update={"kind": "source"})
        task = compile_task("回购研究", ["600100"], date(2026, 10, 14), real)
        with pytest.raises(ValueError, match="合成快照"):
            ResearchEngine(config).run(real, task)


def test_plan_keys_need_original_evidence(snapshot):
    payload = snapshot.announcements[0].model_dump()
    payload["plan_keys"] = ["guessed-by-model"]
    with pytest.raises(ValueError, match="剪枝键"):
        Announcement.model_validate(payload)


def test_bounded_request_parser(snapshot):
    with pytest.raises(ValueError, match="代码"):
        compile_task("研究 600101 回购", ["600100"], date(2026, 10, 14), snapshot)
    with pytest.raises(ValueError, match="日期"):
        compile_task("研究截至 2026-10-15 回购", ["600100"], date(2026, 10, 14), snapshot)
    with pytest.raises(ValueError, match="超出"):
        compile_task("发现回购自动买入", ["600100"], date(2026, 10, 14), snapshot)


def auto_verified_report(snapshot):
    from hashlib import sha256

    from jevstock.research import MATCH_CONDITION, STATUS_CONDITIONS

    run_id = "f" * 32
    update = next(doc for doc in snapshot.announcements if doc.id == "u-b1")
    calls = []
    inputs = [(MATCH_CONDITION, {"plan_id": "p-b1", "update_id": "u-b1"}, True)]
    inputs.extend(
        (condition, {"doc_id": "u-b1"}, label == "已完成") for label, condition in STATUS_CONDITIONS.items()
    )
    for index, (condition, identity, answer) in enumerate(inputs):
        calls.append(
            {
                "run_id": run_id,
                "stage": "slow",
                "condition": condition,
                "predicate_sha256": sha256(condition.encode()).hexdigest(),
                "item_ids": [identity],
                "answers": {"answers": [answer]},
                "answer_type": "boolean",
                "attempt_id": str(index),
                "logical_call_id": str(index),
                "success": True,
                "accepted": True,
                "route_sha256": "a" * 64,
                "provider": "deepseek" if index == 0 else "gpt_astra",
            }
        )
    return {
        "id": run_id,
        "profile": "fixture",
        "status": "completed",
        "snapshot": {"sha256": snapshot.digest},
        "task": {"symbols": ["600101"], "as_of": "2026-10-14"},
        "model_provider": "auto",
        "audit_contract_version": 2,
        "agent_route": {"configuration_sha256": "a" * 64},
        "model_audit_available": True,
        "model_calls": calls,
        "events": [
            {
                "plan_id": "p-b1",
                "update_id": "u-b1",
                "status": "已完成",
                "available_at": update.available_at(snapshot.visibility_calendar).isoformat(),
            }
        ],
    }


def test_auto_facts_use_each_accepted_boolean_even_after_provider_fallback(snapshot):
    from copy import deepcopy

    from jevstock.events import facts_from_report

    report = auto_verified_report(snapshot)
    failed = deepcopy(report["model_calls"][1])
    failed.update(success=False, accepted=False, attempt_id="failed", answers={"answers": [False]})
    report["model_calls"].insert(1, failed)
    facts = facts_from_report(snapshot, report)
    assert len(facts) == 1 and facts[0].state == "completed"
    assert facts[0].verification_attempt_ids == ["0", "1", "2", "3"]


@pytest.mark.parametrize(
    "invalid",
    [
        "missing",
        "unrelated",
        "route",
        "false",
        "conflict",
        "unaudited",
        "probability",
        "mixed_probability",
        "schema",
    ],
)
def test_auto_facts_never_use_a_global_success_as_boolean_proof(snapshot, invalid):
    from copy import deepcopy

    from jevstock.events import facts_from_report

    report = auto_verified_report(snapshot)
    if invalid == "missing":
        report["model_calls"].pop()
    elif invalid == "unrelated":
        report["model_calls"][1]["item_ids"] = [{"doc_id": "u-a1"}]
    elif invalid == "route":
        report["model_calls"][1]["route_sha256"] = "b" * 64
    elif invalid == "false":
        report["model_calls"][0]["answers"] = {"answers": [False]}
    elif invalid == "conflict":
        contradiction = deepcopy(report["model_calls"][1])
        contradiction["answers"] = {"answers": [False]}
        report["model_calls"].append(contradiction)
    elif invalid == "unaudited":
        report["model_audit_available"] = False
    elif invalid == "probability":
        report["model_calls"][0].update(answer_type="number", answers={"answers": [0.99]})
    elif invalid == "mixed_probability":
        fractional = deepcopy(report["model_calls"][0])
        fractional.update(answer_type="number", answers={"answers": [0.01]})
        report["model_calls"].append(fractional)
    else:
        report["model_calls"][0].pop("answer_type")
    fact = facts_from_report(snapshot, report)[0]
    assert fact.state == "review" and fact.verification_attempt_ids == []
    assert "缺少与本公告对应的一致、明确慢核验凭据，状态保留待核验" in fact.changes
    assert "首次可见的本轮披露" in fact.changes


def test_auto_audit_diagnostics_and_history_survive_facts_api(snapshot, tmp_path):
    from copy import deepcopy

    from fastapi.testclient import TestClient

    from jevstock.api import create_business_app
    from jevstock.config import Settings
    from jevstock.events import facts_from_report

    update = next(doc for doc in snapshot.announcements if doc.id == "u-b1")
    earlier, later, unmatched = [
        update.model_copy(update={"id": identity, "published_at": stamp})
        for identity, stamp in [
            ("u-b0", "2026-10-13T08:00:00+08:00"),
            ("u-b2", "2026-10-15T08:00:00+08:00"),
            ("u-b3", "2026-10-15T09:00:00+08:00"),
        ]
    ]
    snapshot = snapshot.model_copy(
        update={"announcements": [*snapshot.announcements, earlier, later, unmatched]}
    )
    report = auto_verified_report(snapshot)
    report["task"]["as_of"] = "2026-10-15"
    row = report["events"][0]
    report["events"] = [
        row
        | {"update_id": doc.id, "available_at": doc.available_at(snapshot.visibility_calendar).isoformat()}
        for doc in (earlier, update, later)
    ]
    # Only the first disclosure has all four accepted Boolean proofs.
    calls = deepcopy(report["model_calls"])
    for call in calls:
        call["item_ids"] = [
            {key: earlier.id if value == update.id else value for key, value in identity.items()}
            for identity in call["item_ids"]
        ]
    report["model_calls"] = calls
    facts = {fact.update_id: fact for fact in facts_from_report(snapshot, report)}
    diagnostic = "缺少与本公告对应的一致、明确慢核验凭据，状态保留待核验"
    expected = {
        earlier.id: ["首次可见的本轮披露"],
        update.id: [diagnostic, "状态由 completed 变为 review"],
        later.id: [diagnostic, "状态未变，更新披露证据"],
        unmatched.id: ["归属尚未确定，不能汇总到具体回购轮次"],
    }
    assert {identity: fact.changes for identity, fact in facts.items()} == expected

    with TestClient(create_business_app(Settings(root=tmp_path), "local")) as client:
        client.headers["Authorization"] = "Bearer local"
        repository = client.app.state.service.repo
        repository.put(snapshot.model_dump(mode="json"))
        repository.save_run("runs", report)
        response = client.get(f"/api/v1/research-runs/{report['id']}/facts")
        assert response.status_code == 200
        assert {row["update_id"]: row["changes"] for row in response.json()["facts"]} == expected


def test_legacy_research_keeps_its_explicit_audit_contract(snapshot):
    from jevstock.events import facts_from_report

    report = auto_verified_report(snapshot)
    report.pop("model_provider")
    report.pop("audit_contract_version")
    report.pop("agent_route")
    report["model_calls"] = [{"stage": "slow", "success": True}]
    fact = facts_from_report(snapshot, report)[0]
    assert fact.state == "completed" and fact.verification_attempt_ids == []


def test_native_auto_direct_preserves_boolean_ids_and_frozen_route(snapshot, server_factory):
    from dataclasses import replace

    from jevstock.events import facts_from_report

    plan_id, update_id = "计划; symbol: 任意编号", "进展; doc_id: 任意编号"
    snapshot = snapshot.model_copy(
        update={
            "announcements": [
                doc.model_copy(update={"id": {"p-b1": plan_id, "u-b1": update_id}.get(doc.id, doc.id)})
                for doc in snapshot.announcements
            ]
        }
    )
    with server_factory() as config:
        engine = ResearchEngine(replace(config, slow_provider="auto", inference_path="direct"))
        task = compile_task("核验回购", ["600101"], date(2026, 10, 14), snapshot)
        report = engine.run(snapshot, task)
        assert report["status"] == "completed", report.get("error")
        assert report["agent_route"]["configuration_sha256"]
        assert "doc_id_hex" in report["queries"][0]["sql"]
        calls = [call for call in report["model_calls"] if call.get("accepted")]
        assert any(call["item_ids"] == [{"plan_id": plan_id, "update_id": update_id}] for call in calls), [
            {key: call.get(key) for key in ("stage", "item_ids", "condition", "answers")}
            for call in report["model_calls"]
        ]
        assert any(call["item_ids"] == [{"doc_id": update_id}] for call in calls)
        fact = facts_from_report(snapshot, report)[0]
        assert fact.state == "completed" and len(fact.verification_attempt_ids) == 4
        frozen = report["agent_route"]["configuration"]
        rerun = engine.run(snapshot, task, route_snapshot=frozen)
        assert rerun["status"] == "completed", rerun.get("error")
        assert rerun["agent_route"]["configuration"] == frozen


def test_native_auto_cancelled_save_preserves_audit(snapshot, server_factory):
    import json
    from dataclasses import replace

    from jevstock.events import facts_from_report
    from jevstock.jobs import JobCancelled

    def cancelled_on_save(stage, *_args, **_kwargs):
        if stage == "saving_research":
            raise JobCancelled("用户取消了任务")

    with server_factory() as config:
        engine = ResearchEngine(replace(config, slow_provider="auto", inference_path="direct"))
        task = compile_task("核验回购", ["600101"], date(2026, 10, 14), snapshot)
        cancelled = engine.run(snapshot, task, enrich=False, progress=cancelled_on_save)
        assert cancelled["status"] == "failed" and cancelled["events"] == []
        assert "取消" in cancelled["error"]
        assert cancelled["agent_route"]["configuration"] and cancelled["model_calls"]
        stored = json.loads((config.runtime / "runs" / f"{cancelled['id']}.json").read_text())
        assert (
            stored["agent_route"] == cancelled["agent_route"]
            and stored["model_calls"] == cancelled["model_calls"]
        )
        with pytest.raises(ValueError, match="尚未成功"):
            facts_from_report(snapshot, stored)
