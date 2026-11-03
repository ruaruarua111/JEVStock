"""Read actual Streamlit WebSocket messages from port 8501, without AppTest."""

import json
import time

import httpx
from google.protobuf.json_format import MessageToDict
from streamlit.proto.BackMsg_pb2 import BackMsg
from streamlit.proto.ForwardMsg_pb2 import ForwardMsg
from websockets.sync.client import connect

from jevstock.config import ROOT

base = "http://127.0.0.1:8501"
httpx.get(base + "/_stcore/health", timeout=10, trust_env=False).raise_for_status()
print("HTTP health ready; connecting actual WebSocket", flush=True)
elements = []
with connect(
    "ws://127.0.0.1:8501/_stcore/stream",
    origin=base,
    subprotocols=["streamlit"],
    proxy=None,
    open_timeout=15,
    max_size=8 * 1024 * 1024,
    ping_interval=None,
) as connection:
    print("WebSocket connected; requesting page", flush=True)
    request = BackMsg()
    request.rerun_script.context_info.url = base
    request.rerun_script.context_info.locale = "zh-CN"
    connection.send(request.SerializeToString())
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        message = ForwardMsg()
        message.ParseFromString(connection.recv(timeout=90))
        kind = message.WhichOneof("type")
        if kind == "delta" and message.delta.HasField("new_element"):
            element = message.delta.new_element
            element_kind = element.WhichOneof("type")
            if (element_kind and "arrow" in element_kind) or element_kind == "download_button":
                elements.append({"type": element_kind})
            else:
                elements.append(MessageToDict(element, preserving_proto_field_name=True))
        if kind == "script_finished":
            break
text = json.dumps(elements, ensure_ascii=False)
report = {
    "url": base,
    "transport": "actual Streamlit WebSocket",
    "has_research_result": "公告对应证据" in text,
    "has_import_error": "ImportError" in text,
    "elements": elements,
}
(ROOT / "runtime/served-page-check.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
)
print(
    json.dumps({key: value for key, value in report.items() if key != "elements"}, ensure_ascii=False),
    flush=True,
)
raise SystemExit(0 if report["has_research_result"] and not report["has_import_error"] else 1)
