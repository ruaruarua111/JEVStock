import json
from dataclasses import replace
from datetime import date

import httpx
from streamlit.testing.v1 import AppTest
from test_historical import historical_snapshot

import jevstock.config as config_module
from jevstock.cases import CASES
from jevstock.config import ROOT, Settings
from jevstock.data import Snapshot, write_snapshot
from jevstock.experiments import latest_benchmark
from jevstock.paper_view import ADVANCE_LABEL
from jevstock.research import ResearchEngine, compile_task
from jevstock.trading import Ledger


def open_workspace(app_path, view):
    app = AppTest.from_file(str(app_path), default_timeout=40)
    app.query_params["view"] = view
    return app.run()


def test_research_evidence_and_manual_account_pages(monkeypatch, snapshot, server_factory):
    app_path = ROOT / "app.py"
    with server_factory() as config:
        monkeypatch.setattr(config_module, "settings", lambda: config)
        monkeypatch.setattr(config_module, "ROOT", config.root)
        app = open_workspace(app_path, "research")
        assert not app.exception
        assert app.title[0].value == "研究工作台"
        assert any("推理服务已连接" in item.value for item in app.sidebar.markdown)
        next(b for b in app.button if b.label == "运行回购研究").click().run()
        assert not app.exception
        assert app.session_state["result"]["status"] == "completed"
        saved_id = app.session_state["result"]["id"]
        # A new browser session must immediately show the persisted evidence.
        app = open_workspace(app_path, "research")
        assert not app.exception
        assert app.session_state["result"]["id"] == saved_id
        assert any("已载入本地保存" in note.value for note in app.caption)
        assert "核验状态" in app.dataframe[0].value.columns
        assert any(button.label == "查看公告证据" for button in app.button)
        next(b for b in app.button if b.label == "查看公告证据").click().run()
        assert not app.exception
        next(b for b in app.button if b.label == "用这份证据开始模拟").click().run()
        assert not app.exception
        assert app.sidebar.radio[0].value == "模拟账户"
        next(b for b in app.button if b.label == "创建账户").click().run()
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
        other = ledger.create_account("另一练习账户", snapshot.calendar[0])
        other_before = ledger.state(other)
        app.run()
        account_picker = f"manual-account-{snapshot.digest}"
        options_before = app.selectbox(key=account_picker).options
        assert len(options_before) == 2
        app.button(key="advance-day").click().run()
        assert not app.exception and not app.error
        assert app.selectbox(key=account_picker).options == options_before
        assert app.query_params["account"] == account
        assert ledger.state(other) == other_before
        assert any("成交" in item.value for item in app.success)
        assert app.get("vega_lite_chart")
        restored = AppTest.from_file(str(app_path), default_timeout=40)
        restored.query_params.update(view="account", account=account)
        restored.run()
        assert not restored.exception and not restored.error
        assert any("已成交" in item.value for item in restored.success)
        start_index = snapshot.calendar.index(date.fromisoformat(before["day"]))
        assert {
            metric.label: metric.value
            for metric in restored.metric
            if metric.label in {"当前交易日", "下一交易日"}
        } == {
            "当前交易日": snapshot.calendar[start_index + 1].isoformat(),
            "下一交易日": snapshot.calendar[start_index + 2].isoformat(),
        }
        for page in ["运行记录", "研究工作台", "案例演示"]:
            app.sidebar.radio[0].set_value(page).run()
            assert not app.exception


def test_linked_research_order_uses_the_linked_account(monkeypatch, snapshot, server_factory):
    with server_factory() as config:
        monkeypatch.setattr(config_module, "settings", lambda: config)
        day = date(2026, 10, 14)
        ledger = Ledger(config.runtime / "ledger.sqlite", snapshot)
        linked = ledger.create_account("研究账户", day)
        other = ledger.create_account("另一账户", day)
        task = compile_task("整理回购进展", ["600100"], day, snapshot)
        report = ResearchEngine(config).run(snapshot, task)

        app = open_workspace(ROOT / "app.py", "account")
        assert app.query_params["account"] == other
        app.sidebar.radio[0].set_value("研究工作台").run()
        app.selectbox(key=f"research-account-{snapshot.digest}").set_value(linked).run()
        next(b for b in app.button if b.label == "查看公告证据").click().run()
        next(b for b in app.button if b.label == "用这份证据开始模拟").click().run()
        assert app.query_params["account"] == linked
        assert app.selectbox(key=f"manual-account-{snapshot.digest}").value == linked

        next(b for b in app.button if b.label == "提交模拟委托").click().run()
        assert not app.exception and not app.error
        (order,) = ledger.state(linked)["orders"]
        assert json.loads(order["research_json"])["run_id"] == report["id"]
        assert ledger.state(other)["orders"] == []


def test_diagnostics_compare_current_research_and_clear_stale_scope(monkeypatch, snapshot, server_factory):
    with server_factory() as config:
        monkeypatch.setattr(config_module, "settings", lambda: config)
        monkeypatch.setattr(config_module, "ROOT", config.root)
        engine = ResearchEngine(config)
        first_task = compile_task("整理回购进展", ["600100"], date(2026, 10, 14), snapshot)
        first_report = engine.run(snapshot, first_task)
        app = open_workspace(ROOT / "app.py", "diagnostics")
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

        app = open_workspace(ROOT / "app.py", "diagnostics")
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
        app.text_input[0].set_value(first_report["id"][:8]).run()
        assert app.selectbox(key=archive.key).value == first_report["id"]
        next(b for b in app.button if b.label == "查看公告证据").click().run()
        assert not app.exception
        assert app.sidebar.radio[0].value == "研究工作台"
        assert app.title[0].value == "研究工作台"
        assert app.subheader[0].value == "公告证据"
        assert app.session_state["result"]["id"] == first_report["id"]


def test_source_changes_and_manual_navigation_isolate_research(monkeypatch, snapshot, server_factory):
    with server_factory() as config:
        monkeypatch.setattr(config_module, "settings", lambda: config)
        monkeypatch.setattr(config_module, "ROOT", config.root)
        task = compile_task("整理回购进展", ["600100"], date(2026, 10, 14), snapshot)
        report = ResearchEngine(config).run(snapshot, task)
        ledger = Ledger(config.runtime / "ledger.sqlite", snapshot)
        ledger.create_account("较早的独立账户", date(2026, 10, 13))
        announcements = snapshot.model_copy(update={"id": "announcements-only", "bars": []})
        write_snapshot(snapshot, config.root / "data/demo/snapshot.json")
        write_snapshot(announcements, config.root / "data/local/announcements-only.json")
        app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=40)
        app.query_params.update(view="research", dataset=snapshot.id, run=report["id"])
        app.run()

        app.sidebar.selectbox(key="source-selection").set_value(announcements.id).run()
        assert not app.exception and "run" not in app.query_params
        assert not any(button.label == "查看公告证据" for button in app.button)
        app.sidebar.radio[0].set_value("模拟账户").run()
        assert not app.exception
        assert app.sidebar.selectbox(key="source-selection").value == snapshot.id
        assert not next(b for b in app.button if b.label == "提交模拟委托").disabled
        assert not any(button.label == "解除研究关联" for button in app.button)

        app.sidebar.radio[0].set_value("研究工作台").run()
        next(b for b in app.button if b.label == "查看公告证据").click().run()
        next(b for b in app.button if b.label == "用这份证据开始模拟").click().run()
        assert not app.exception and next(b for b in app.button if b.label == "提交模拟委托").disabled
        next(b for b in app.button if b.label == "解除研究关联").click().run()
        assert "run" not in app.query_params
        assert not next(b for b in app.button if b.label == "提交模拟委托").disabled


def test_language_switch_keeps_filters_and_research_route(monkeypatch, snapshot, server_factory):
    with server_factory() as config:
        monkeypatch.setattr(config_module, "settings", lambda: config)
        app = open_workspace(ROOT / "app.py", "research")
        cutoff = next(box for box in app.selectbox if box.label.startswith("研究截止日"))
        day = snapshot.calendar[3]
        cutoff.set_value(day).run()
        question = "整理 600100 的回购公告"
        app.text_area[0].set_value(question).run()
        app.button(key="language-action").click().run()
        assert not app.exception
        assert app.title[0].value == "Research Workbench"
        assert app.selectbox(key=cutoff.key).value == day
        assert app.text_area[0].value == question
        assert app.sidebar.radio(key="workspace-control-en").value == "研究工作台"
        section = "research-section-en"
        app.segmented_control(key=section).set_value("公告证据").run()
        assert app.subheader[0].value == "Filing Evidence"
        app.segmented_control(key=section).set_value("JEVDB 诊断").run()
        assert app.subheader[0].value == "Pairing Benchmark"
        assert not app.button(key="run-benchmark").disabled
        assert app.sidebar.selectbox(key="source-selection-en").value == snapshot.id


def test_case_demo_keeps_trade_in_the_case_and_restores_progress(monkeypatch, tmp_path):
    config = Settings(root=tmp_path, profile="live", fast_url="http://127.0.0.1:1/v1/")
    monkeypatch.setattr(config_module, "settings", lambda: config)

    def offline(*_args, **_kwargs):
        raise httpx.ConnectError("simulated outage")

    monkeypatch.setattr(httpx, "get", offline)
    case = CASES["saic"]
    trade = replace(case.trade, buy_limit="10.50", sell_limit="9.50")
    monkeypatch.setitem(CASES, "saic", replace(case, trade=trade))
    payload = historical_snapshot().model_dump(mode="json")
    payload["id"] = trade.snapshot_id
    citation = "详见《关于股份回购的回购报告书》（公告编号：临2023-027）。"
    for document, (doc_id, title, content) in zip(
        payload["announcements"],
        (
            (case.plan_id, "回购报告书", "公告编号：临2023-027"),
            ("progress", "回购进展公告", citation + "公司已累计回购股份100股。"),
            (trade.completion_id, "回购实施结果", citation + "公司完成回购股份。"),
        ),
    ):
        document.update(id=doc_id, title=title, text=content, sha256="")
    source = Snapshot.model_validate(payload)
    write_snapshot(source, tmp_path / f"data/local/{trade.snapshot_id}.json")

    app = open_workspace(ROOT / "app.py", "saic")
    assert not app.exception
    assert any("推理服务未连接" in item.value for item in app.sidebar.markdown)
    assert app.query_params["view"] == "cases"
    assert app.query_params["case"] == "saic"
    assert app.sidebar.radio[0].value == "案例演示"
    app.segmented_control[0].set_value("trade").run()
    assert any("完成公告从" in message.value for message in app.info)
    assert not (config.runtime / "cases/saic/practice.sqlite").exists()

    for label in [
        "切到 2024-06-14",
        "开始模拟买卖",
        "提交买入委托",
        ADVANCE_LABEL,
    ]:
        next(button for button in app.button if button.label == label).click().run()
        assert not app.exception and not app.error
        assert app.sidebar.radio[0].value == "案例演示"
    assert next(metric for metric in app.metric if metric.label == "可卖股数").value == "0"
    assert app.get("vega_lite_chart")
    assert not any(button.label == "提交卖出委托" for button in app.button)
    account = app.query_params["demo"]

    app = open_workspace(ROOT / "app.py", "strategies")
    app.segmented_control[0].set_value("trade").run()
    assert app.query_params["demo"] == account
    assert next(metric for metric in app.metric if metric.label == "持有股数").value == "100"
    for label in [ADVANCE_LABEL, "提交卖出委托", ADVANCE_LABEL]:
        next(button for button in app.button if button.label == label).click().run()
        assert not app.exception and not app.error
    assert next(metric for metric in app.metric if metric.label == "扣费后盈亏").value == "¥-11.52"
    ledger = Ledger(config.runtime / "cases/saic/practice.sqlite", source)
    for order in ledger.state(account)["orders"]:
        assert json.loads(order["research_json"])["evidence_type"] == "official_announcement"
    assert not (config.runtime / "ledger.sqlite").exists()

    app.segmented_control[0].set_value("rules").run()
    next(button for button in app.button if button.label == "运行五种规则对照").click().run()
    assert not app.exception and not app.error
    assert len(app.dataframe[0].value) == 5
    assert app.dataframe[0].value.iloc[-1]["扣费后盈亏（元）"] == 0
    assert len(ledger.accounts()) == 1
