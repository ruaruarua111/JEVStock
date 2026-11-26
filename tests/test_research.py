from dataclasses import replace
from datetime import date

import httpx
import pytest

from jevstock.data import Announcement, Snapshot
from jevstock.repurchase_replay import replay_announcements
from jevstock.research import ResearchEngine, compile_task
from jevstock.trading import Ledger, TradingError

pytestmark = pytest.mark.integration


def test_laya_unavailable_blocks_cascade_but_not_direct_research(snapshot, server_factory, monkeypatch):
    with server_factory() as config:
        get = httpx.get

        def report_laya_failure(url, **kwargs):
            response = get(url, **kwargs)
            if url.endswith("/health"):
                return httpx.Response(
                    200,
                    request=response.request,
                    json={**response.json(), "laya": {"available": False, "error": "缺少 Laya 权重"}},
                )
            return response

        monkeypatch.setattr("jevstock.research.httpx.get", report_laya_failure)
        task = compile_task("核验回购", ["600101"], date(2026, 10, 14), snapshot)
        blocked = ResearchEngine(config).run(snapshot, task, enrich=False)
        assert blocked["status"] == "failed" and "缺少 Laya 权重" in blocked["error"]
        assert not blocked["queries"]

        direct = ResearchEngine(replace(config, inference_path="direct")).run(snapshot, task, enrich=False)
        assert direct["status"] == "completed", direct.get("error")
        assert "jev_keys_overlap" in direct["queries"][0]["sql"]
        assert direct["model_calls"] and {call["stage"] for call in direct["model_calls"]} == {"slow"}
        assert [(event["plan_id"], event["update_id"]) for event in direct["events"]] == [("p-b1", "u-b1")]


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
