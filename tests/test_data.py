from datetime import date

import pytest

from jevstock.data import Bar, Snapshot


def test_malformed_price_is_validation_error(snapshot):
    bar = snapshot.bars[0].model_dump()
    bar["open"] = "not-a-price"
    with pytest.raises(ValueError, match="十进制"):
        Bar.model_validate(bar)


def test_real_data_cannot_silently_default_market_flags(snapshot):
    data = snapshot.model_dump(mode="json")
    data["kind"] = "source"
    for document in data["announcements"]:
        document["source_url"] = "https://www.sse.com.cn/" + document["id"] + ".pdf"
    data["bars"][0].pop("corporate_action")
    with pytest.raises(ValueError, match="显式核验"):
        Snapshot.model_validate(data)


def test_day_precision_and_text_hash_are_enforced(snapshot):
    docs_15 = snapshot.visible_documents(date(2026, 10, 15), ["600102"])
    docs_16 = snapshot.visible_documents(date(2026, 10, 16), ["600102"])
    assert "u-c-day" not in {d.id for d in docs_15}
    assert "u-c-day" in {d.id for d in docs_16}
    data = snapshot.model_dump(mode="json")
    data["announcements"][0]["text"] += " altered"
    with pytest.raises(ValueError, match="SHA256"):
        Snapshot.model_validate(data)
