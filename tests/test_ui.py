import json
from datetime import date

import httpx
from streamlit.testing.v1 import AppTest
from test_historical import historical_snapshot

import jevstock.config as config_module
from jevstock.config import ROOT, Settings
from jevstock.data import write_snapshot
from jevstock.experiments import latest_benchmark
from jevstock.research import ResearchEngine, compile_task
from jevstock.trading import Ledger


def test_research_evidence_and_manual_account_pages(monkeypatch, snapshot, server_factory):
    app_path = ROOT / "app.py"
    with server_factory() as config:
        monkeypatch.setattr(config_module, "settings", lambda: config)
        monkeypatch.setattr(config_module, "ROOT", config.root)
        app = AppTest.from_file(str(app_path), default_timeout=40).run()
        assert not app.exception
        assert app.title[0].value == "研究工作台"
        next(b for b in app.button if b.label == "运行回购研究").click().run()
        assert not app.exception
        assert app.session_state["result"]["status"] == "completed"
        saved_id = app.session_state["result"]["id"]
        # A new browser session must immediately show the persisted evidence.
        app = AppTest.from_file(str(app_path), default_timeout=40).run()
        assert not app.exception
        assert app.session_state["result"]["id"] == saved_id
        assert any("已载入本地保存" in info.value for info in app.info)
        assert "核验状态" in app.dataframe[0].value.columns
        assert any(button.label == "查看公告证据" for button in app.button)
        app.sidebar.radio[0].set_value("公告证据").run()
        assert not app.exception
        next(b for b in app.button if b.label == "用这份证据开始模拟").click().run()
        assert not app.exception
        assert app.sidebar.radio[0].value == "模拟账户"
        next(b for b in app.button if b.label == "创建账户 · 初始 100,000 元").click().run()
        assert not app.exception
        next(b for b in app.button if b.label == "提交模拟委托").click().run()
        assert not app.exception and not app.error
        account = app.session_state["selected_account"]
        ledger = Ledger(config.runtime / "ledger.sqlite", snapshot)
        before = ledger.state(account)
        next(b for b in app.button if b.label == "提交模拟委托").click().run()
        assert not app.exception and ledger.state(account) == before
        old_nonce = app.session_state["order_nonce"]
        next(b for b in app.button if b.label == "准备另一笔相同委托").click().run()
        assert app.session_state["order_nonce"] != old_nonce
        next(b for b in app.button if b.label == "提交模拟委托").click().run()
        assert len(ledger.state(account)["orders"]) == 2
        next(b for b in app.button if b.label == "撤销所选委托").click().run()
        assert ledger.state(account)["orders"][0]["state"] == "cancelled"
        app.button(key="advance-day").click().run()
        assert not app.exception and not app.error
        assert any("成交" in item.value for item in app.success)
        for page in ["JEVDB 诊断", "运行记录", "研究工作台"]:
            app.sidebar.radio[0].set_value(page).run()
            assert not app.exception


def test_diagnostics_compare_current_research_and_clear_stale_scope(monkeypatch, snapshot, server_factory):
    with server_factory() as config:
        monkeypatch.setattr(config_module, "settings", lambda: config)
        monkeypatch.setattr(config_module, "ROOT", config.root)
        engine = ResearchEngine(config)
        first_task = compile_task("整理回购进展", ["600100"], date(2026, 10, 14), snapshot)
        first_report = engine.run(snapshot, first_task)
        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=40).run()
        app.sidebar.radio[0].set_value("JEVDB 诊断").run()
        assert app.checkbox[0].value
        next(b for b in app.button if b.label == "运行四组对照（各重复 2 次）").click().run()
        assert not app.exception and not app.error
        report = latest_benchmark(
            config.runtime / "experiments",
            snapshot=snapshot.digest,
            profile="fixture",
            as_of="2026-10-14",
            symbols=["600100"],
        )
        assert report["symbols"] == ["600100"] and report["as_of"] == "2026-10-14"
        expected = {("p-a1", "u-a1"), ("p-a1", "u-a1-copy"), ("p-a2", "u-a2")}
        for row in report["results"]:
            if row["mode"] in {"full", "cascade"}:
                assert set(map(tuple, row["pairs_returned"])) == expected
        assert app.dataframe[0].value["配对结果"].tolist() == ["一致", "一致"]
        assert app.dataframe[0].value["少判对数"].tolist() == [2, 2]
        assert any("公告 ID 配对相同" in note.value for note in app.caption)

        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=40).run()
        app.sidebar.radio[0].set_value("JEVDB 诊断").run()
        assert any("已载入本机保存的对照结果" in note.value for note in app.caption)
        assert app.dataframe[0].value["少判对数"].tolist() == [2, 2]
        app.checkbox[0].uncheck().run()
        assert not app.dataframe
        assert any("证券池 600100, 600101, 600102 · 截止 2026-10-15" in note.value for note in app.caption)

        second_task = compile_task("整理回购进展", ["600101"], date(2026, 10, 15), snapshot)
        app.session_state["result"] = engine.run(snapshot, second_task)
        app.checkbox[0].check().run()
        assert not app.dataframe
        next(b for b in app.button if b.label == "运行四组对照（各重复 2 次）").click().run()
        assert not app.exception and not app.error
        report = latest_benchmark(
            config.runtime / "experiments",
            snapshot=snapshot.digest,
            profile="fixture",
            as_of="2026-10-15",
            symbols=["600101"],
        )
        assert report["symbols"] == ["600101"] and report["as_of"] == "2026-10-15"
        app.sidebar.radio[0].set_value("运行记录").run()
        archive = next(s for s in app.selectbox if s.label == "选择历史报告")
        index = next(i for i, option in enumerate(archive.options) if first_report["id"][:8] in option)
        archive.set_value(index).run()
        next(b for b in app.button if b.label == "查看公告证据").click().run()
        assert not app.exception
        assert app.sidebar.radio[0].value == "公告证据"
        assert app.session_state["result"]["id"] == first_report["id"]


def test_saic_demo_restores_two_reports_and_opens_replay_when_model_is_offline(monkeypatch, tmp_path):
    config = Settings(root=tmp_path, profile="live")
    monkeypatch.setattr(config_module, "settings", lambda: config)
    monkeypatch.setattr(config_module, "ROOT", tmp_path)

    def offline(*_args, **_kwargs):
        raise httpx.ConnectError("simulated outage")

    monkeypatch.setattr(httpx, "get", offline)
    source = historical_snapshot().model_copy(update={"id": "saic-repurchase-2024"})
    write_snapshot(source, tmp_path / "data/local/saic.json")
    folder = config.runtime / "runs"
    folder.mkdir(parents=True)
    plan, progress, completion = source.announcements
    for day, run_hex, updates in [
        ("2024-06-07", "a", [(progress, "进行中")]),
        ("2024-06-14", "b", [(progress, "进行中"), (completion, "已完成")]),
    ]:
        report = {
            "id": run_hex * 32,
            "created_at": "2026-11-20T00:00:00+08:00",
            "snapshot": {"sha256": source.digest},
            "profile": "live",
            "mode": "full",
            "enriched": True,
            "status": "completed",
            "task": {"as_of": day, "symbols": ["600104"], "status_filter": "全部"},
            "events": [
                {
                    "symbol": "600104",
                    "plan_id": plan.id,
                    "update_id": update.id,
                    "status": label,
                    "available_at": update.available_at(source.calendar).isoformat(),
                    "evidence_score": 2.0,
                    "display_label": label,
                    "evidence": [
                        {
                            "title": doc.title,
                            "published_at": doc.published_at,
                            "sha256": doc.sha256,
                            "url": doc.source_url,
                            "paragraphs": [{"number": 1, "text": doc.text}],
                        }
                        for doc in (plan, update)
                    ],
                }
                for update, label in updates
            ],
            "pending": [],
            "queries": [],
        }
        (folder / f"{report['id']}.json").write_text(json.dumps(report), encoding="utf-8")

    app = AppTest.from_file(str(ROOT / "app.py"))
    app.query_params["view"] = "saic"
    app.run()
    assert not app.exception
    assert app.title[0].value == "上汽集团回购案例"
    assert [m.value for m in app.metric] == ["2", "3"]
    assert [s.value for s in app.success] == ["进行中", "已完成"]
    assert all(app.button(key=f"saic-run-{day}").disabled for day in ["2024-06-07", "2024-06-14"])

    app.button(key="saic-evidence-2024-06-07").click().run()
    assert not app.exception
    assert app.sidebar.radio[0].value == "公告证据"
    assert app.query_params["run"] == "a" * 32
    app.sidebar.radio[0].set_value("上汽案例演示").run()
    app.button(key="saic-evidence-2024-06-14").click().run()
    assert not app.exception
    assert next(m for m in app.metric if m.label == "核验状态").value == "已完成"

    app.sidebar.radio[0].set_value("上汽案例演示").run()
    next(b for b in app.button if b.label == "开始上汽模拟委托").click().run()
    assert not app.exception
    assert app.query_params["run"] == "b" * 32
    assert app.sidebar.radio[0].value == "模拟账户"
    assert next(s for s in app.selectbox if s.label == "开始日期").value == date(2024, 6, 14)
    next(b for b in app.button if b.label.startswith("创建账户")).click().run()
    assert app.button(key="advance-day").label == "推进到 2024-06-17"
    next(b for b in app.button if b.label.startswith("填入示例买单")).click().run()
    assert next(t for t in app.text_input if t.label == "限价（元）").value == "15.00"
    assert not Ledger(config.runtime / "ledger.sqlite", source).state(app.session_state["selected_account"])[
        "orders"
    ]
