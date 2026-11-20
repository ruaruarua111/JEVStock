from datetime import date
from urllib.parse import parse_qs, urlsplit

from streamlit.testing.v1 import AppTest

from jevstock.cases import CASES
from jevstock.config import ROOT, Settings
from jevstock.data import write_snapshot
from jevstock.evaluation_data import load_study


def test_wuxi_workbench_link_preserves_the_replay_date(prepared_evaluation, monkeypatch):
    root, _ = prepared_evaluation
    _, filings = load_study(root)
    case = CASES["wuxi-second"]
    market = filings.model_copy(
        update={
            "id": case.trade.snapshot_id,
            "calendar": [date(2024, 5, 27), date(2024, 5, 28)],
            "companies": [company for company in filings.companies if company.symbol == case.symbol],
            "announcements": [doc for doc in filings.announcements if doc.id.startswith("wuxi-second-")],
        }
    )
    write_snapshot(market, root / "data/local" / f"{market.id}.json")
    monkeypatch.setattr("jevstock.config.settings", lambda: Settings(root=root))

    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=40)
    app.query_params.update(view="cases", case="wuxi-second", on="2024-05-24")
    app.run()
    assert not app.exception and not app.error
    assert not any(button.label == "去研究工作台查看" for button in app.get("link_button"))
    assert any("2024-05-24" in item.value and "交易日历" in item.value for item in app.caption)

    app.selectbox(key="case-date-wuxi-second").set_value("2024-05-27").run()
    assert not app.exception and not app.error
    link = next(button for button in app.get("link_button") if button.label == "去研究工作台查看")
    assert parse_qs(urlsplit(link.proto.url).query) == {
        "view": ["research"],
        "dataset": [market.id],
        "as_of": ["2024-05-27"],
    }
