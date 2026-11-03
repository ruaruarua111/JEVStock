"""Verify a fresh live workspace session restores its existing research report."""

import json
import os

from streamlit.testing.v1 import AppTest

from jevstock.config import ROOT

os.environ["JEVSTOCK_PROFILE"] = "live"
# Edits made through Windows may not emit inotify events on the WSL mount.
for path in (ROOT / "app.py", ROOT / "src/jevstock/research.py"):
    path.touch()
app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=90).run()
assert not app.exception, [exc.message for exc in app.exception]
report = app.session_state["result"]
assert report["profile"] == "live" and report["events"]
assert any("已载入本地保存" in item.value for item in app.info)
assert "核验状态" in app.dataframe[0].value.columns
next(button for button in app.button if button.label == "查看公告原文与核验差异 →").click().run()
assert not app.exception
assert app.sidebar.radio[0].value == "公告证据"
result = {
    "passed": True,
    "run_id": report["id"],
    "profile": report["profile"],
    "as_of": report["task"]["as_of"],
    "events": len(report["events"]),
    "verified": ["fresh session restores saved evidence", "Chinese result table", "evidence navigation"],
}
(ROOT / "runtime/workspace-check.json").write_text(
    json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
)
print(json.dumps(result, ensure_ascii=True), flush=True)
