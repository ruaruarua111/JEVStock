from streamlit.testing.v1 import AppTest

import jevstock.config as config_module
from jevstock.config import ROOT
from jevstock.trading import Ledger


def test_research_evidence_and_manual_account_pages(monkeypatch, snapshot, server_factory):
    app_path = ROOT / "app.py"
    with server_factory() as config:
        monkeypatch.setattr(config_module, "settings", lambda: config)
        monkeypatch.setattr(config_module, "ROOT", config.root)
        app = AppTest.from_file(str(app_path), default_timeout=40).run()
        assert not app.exception
        assert app.title[0].value == "把回购公告，整理成可核验的事件。"
        next(b for b in app.button if b.label == "运行回购研究 →").click().run()
        assert not app.exception
        assert app.session_state["result"]["status"] == "completed"
        saved_id = app.session_state["result"]["id"]
        # A new browser session must immediately show the persisted evidence.
        app = AppTest.from_file(str(app_path), default_timeout=40).run()
        assert not app.exception
        assert app.session_state["result"]["id"] == saved_id
        assert any("已载入本地保存" in info.value for info in app.info)
        assert "核验状态" in app.dataframe[0].value.columns
        assert any(button.label == "查看公告原文与核验差异 →" for button in app.button)
        app.sidebar.radio[0].set_value("公告证据").run()
        assert not app.exception
        next(b for b in app.button if b.label == "带入模拟委托 →").click().run()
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
        next(b for b in app.button if b.label == "推进到下一交易日 →").click().run()
        assert not app.exception and not app.error
        for page in ["JEVDB 诊断", "运行记录", "研究工作台"]:
            app.sidebar.radio[0].set_value(page).run()
            assert not app.exception
