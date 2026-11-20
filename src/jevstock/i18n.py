"""Translate interface labels while keeping reports and source data intact."""

from urllib.parse import urlencode

import streamlit as st

_EVENT_STATES = {
    "已披露方案": "Plan disclosed",
    "进行中": "In progress",
    "已完成": "Completed",
    "已终止": "Terminated",
    "待核验": "Needs review",
    "方案尚不可见": "Plan not yet visible",
}


def language() -> str:
    return "en" if st.query_params.get("lang") == "en" else "zh-CN"


def tr(zh: str, en: str) -> str:
    return en if language() == "en" else zh


def event_label(value: str) -> str:
    return tr(value, _EVENT_STATES.get(value, value))


def localized_key(key: str) -> str:
    """Separate widgets whose option labels change on the wire."""
    return tr(key, f"{key}-en")


def app_url(**query) -> str:
    if language() == "en":
        query["lang"] = "en"
    return "?" + urlencode(query)
