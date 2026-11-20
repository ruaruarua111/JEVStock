"""Shared visual treatment for workspace panels and announcement text."""

from __future__ import annotations

import re
from html import escape

import streamlit as st

APP_STYLE = """
<style>
[data-testid="stApp"] {
    --jev-panel: light-dark(#ffffff, #191b21);
    --jev-edge: light-dark(#e2e7ee, #333842);
    --jev-soft: light-dark(#f5f7fb, #22262f);
    --jev-muted: light-dark(#566276, #adb6c6);
    --jev-accent: light-dark(#2258bf, #8ab2ff);
    --jev-shadow: 0 2px 5px light-dark(#19233806, #00000024),
                  0 9px 25px light-dark(#19233808, #00000028);
}
.block-container { padding-top: 2.9rem; max-width: 1320px; }
[data-testid="stMain"] h1 { letter-spacing: -.035em; }
[data-testid="stApp"] button[kind="primary"]:not(:disabled) {
    color: light-dark(#ffffff, #101115);
}
.st-key-workspace [role="radiogroup"] label {
    min-height: 2.5rem; padding: .4rem .6rem; border-radius: .75rem; width: 100%;
}
.st-key-workspace [role="radiogroup"] label:hover {
    background: color-mix(in srgb, currentColor 5%, transparent);
}
.st-key-workspace [role="radiogroup"] label:has(input:checked) {
    background: var(--jev-soft);
}
:is(.st-key-manual-account, .st-key-account-clock, .st-key-paper-chart,
    .st-key-order-entry, .st-key-case-controls, .st-key-case-summary, .st-key-case-stage,
    .st-key-case-settlement, .st-key-case-orders, .st-key-replay-overview,
    [class*="st-key-announcement-sheet-"], .st-key-service-status) {
    background: var(--jev-panel);
    border-color: var(--jev-edge);
    border-radius: 1rem;
    box-shadow: var(--jev-shadow);
}
:is(.st-key-account-clock, .st-key-account-metrics, .st-key-case-summary, .st-key-case-settlement)
    [data-testid="stMetricValue"] {
    font-variant-numeric: tabular-nums;
    letter-spacing: -.025em;
}
.st-key-account-metrics [data-testid="stMetric"] {
    background: var(--jev-panel);
    border-color: var(--jev-edge);
    border-radius: .85rem;
}
.st-key-account-clock [data-testid="stMetricValue"],
.st-key-case-summary [data-testid="stMetricValue"] { font-size: clamp(1.08rem, 1.8vw, 1.52rem); }
.st-key-paper-panels { align-items: stretch; }
.st-key-paper-panels > [data-testid="stLayoutWrapper"] {
    flex: 1 1 min(100%, 19rem); min-width: 0; max-width: 100%;
}
.st-key-paper-panels > [data-testid="stLayoutWrapper"]:has(> .st-key-paper-chart) {
    flex: 1.35 1 min(100%, 22rem);
}
:is(.st-key-order-entry, .st-key-manual-account, .st-key-case-controls, .st-key-new_account)
    :is([data-testid="stSelectbox"] [role="group"], [data-testid="stNumberInputContainer"],
        [data-testid="stTextInputRootElement"]) {
    background: var(--jev-soft);
    border-radius: .65rem;
    box-shadow: inset 0 0 0 1px var(--jev-edge);
}
:is(.st-key-order-entry, .st-key-manual-account, .st-key-case-controls, .st-key-new_account)
    :is([data-testid="stSelectbox"] [role="group"], [data-testid="stNumberInputContainer"],
        [data-testid="stTextInputRootElement"]):focus-within {
    box-shadow: inset 0 0 0 1px var(--jev-accent);
}
.st-key-paper-chart [data-testid="stVegaLiteChart"] { background: transparent; }
.jev-card-title { display: flex; align-items: center; gap: .55rem; font-weight: 650; }
.jev-icon {
    display: inline-grid; place-items: center; width: 1.8rem; height: 1.8rem; flex: 0 0 1.8rem;
    border-radius: .53rem; background: var(--jev-soft); color: var(--jev-accent);
    font-family: "Segoe UI Symbol", system-ui, sans-serif; font-size: .94rem; line-height: 1;
}
.jev-progress { width: 100%; padding-top: .22rem; font-variant-numeric: tabular-nums; }
.jev-progress-label { display: flex; justify-content: space-between; gap: .75rem; align-items: baseline;
    color: var(--jev-muted); font-size: .8rem; margin-bottom: .32rem; }
.jev-progress-value { font-weight: 650; color: inherit; }
.jev-progress progress { display: block; width: 100%; height: .36rem; appearance: none;
    border: 0; border-radius: 999px; overflow: hidden; background: var(--jev-soft); }
.jev-progress progress::-webkit-progress-bar { background: var(--jev-soft); border-radius: 999px; }
.jev-progress progress::-webkit-progress-value {
    background: linear-gradient(90deg, color-mix(in srgb, var(--jev-accent) 75%, var(--jev-panel)), var(--jev-accent));
    border-radius: 999px;
}
.jev-progress progress::-moz-progress-bar { background: var(--jev-accent); border-radius: 999px; }
.jev-plot-context {
    color: var(--jev-muted); font-size: .82rem; font-weight: 600; font-variant-numeric: tabular-nums;
}
.jev-plot-legend {
    display: flex; gap: .36rem 1rem; flex-wrap: wrap; color: var(--jev-muted); font-size: .8rem;
}
.jev-plot-key { display: inline-flex; align-items: center; gap: .38rem; }
.jev-plot-key::before { content: ""; display: inline-block; width: .85rem; height: 0; }
.jev-plot-key[data-kind="trade"]::before {
    width: .45rem; height: .45rem; border: 1.5px solid var(--jev-accent); border-radius: 50%;
}
.jev-plot-key[data-kind="today"]::before {
    width: 0; height: .7rem; border-left: 1px dashed var(--jev-muted);
}
.jev-plot-key[data-kind="start"]::before { border-top: 1px dashed var(--jev-muted); }
.jev-announcement-title { margin: .3rem 0 .48rem; line-height: 1.4; font-size: 1.22rem; font-weight: 680;
    overflow-wrap: anywhere; }
.jev-announcement-meta { margin: 0; color: var(--jev-muted); font-size: .82rem; }
.jev-announcement-divider { margin: 0; border: 0; border-top: 1px solid var(--jev-edge); }
.st-key-settlement-result [data-testid="stMetric"] {
    background: var(--jev-soft);
    border-color: var(--jev-edge);
}
.st-key-settlement-result [data-testid="stMetricValue"] { font-size: 1.85rem; }
.jev-document { max-width: 76ch; margin-inline: auto; line-height: 1.9; }
.jev-document p { margin: 0 0 1em; white-space: pre-wrap; overflow-wrap: anywhere; }
.jev-document h4 { font-size: 1rem; margin: 1.15rem 0 .45rem; font-weight: 680; line-height: 1.5; }
.jev-evidence-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .8rem; }
.jev-evidence-item { background: var(--jev-soft); border: 1px solid var(--jev-edge);
    border-radius: .78rem; padding: .8rem .95rem; }
.jev-evidence-item h4 { margin: 0 0 .45rem; font-size: .93rem; font-weight: 680; }
.jev-evidence-item blockquote { margin: .42rem 0; line-height: 1.72; white-space: pre-wrap;
    overflow-wrap: anywhere; }
.jev-evidence-item p { margin: .35rem 0 0; font-size: .82rem; color: var(--jev-muted); }
.jev-quote {
    background: var(--jev-soft); border: 1px solid var(--jev-edge);
    border-left: 2px solid var(--jev-accent); border-radius: .65rem;
    margin: 0; padding: .72rem .9rem; white-space: pre-wrap; line-height: 1.8; overflow-wrap: anywhere;
}
.st-key-service-status [data-testid="stHorizontalBlock"]:first-child {
    align-items: center;
}
:is(.st-key-advance-day, .st-key-case-advance, .st-key-order-entry, .st-key-refresh-service,
    [class*="st-key-announcement-sheet-"])
    :is(button, a) [data-has-shortcut]:has([data-testid="stIconMaterial"]) {
    display: grid; grid-template-columns: 1.05rem auto 1.05rem; column-gap: .42rem;
    justify-content: center; align-items: center;
}
:is(.st-key-advance-day, .st-key-case-advance, .st-key-order-entry, .st-key-refresh-service,
    [class*="st-key-announcement-sheet-"])
    :is(button, a) [data-has-shortcut]:has([data-testid="stIconMaterial"])::after { content: ""; width: 1.05rem; }
.st-key-refresh-service button { padding-inline: .25rem; }
.st-key-refresh-service button [data-has-shortcut]:has([data-testid="stIconMaterial"]) {
    grid-template-columns: .9rem auto .9rem; column-gap: .24rem;
}
.st-key-refresh-service button [data-has-shortcut]:has([data-testid="stIconMaterial"])::after {
    width: .9rem;
}
@media(max-width: 720px) {
    .block-container { padding-top: 2.7rem; }
    .st-key-paper-panels { flex-direction: column; }
    .st-key-paper-panels > [data-testid="stLayoutWrapper"] { flex: 0 0 auto; width: 100%; }
    .jev-evidence-grid { grid-template-columns: minmax(0, 1fr); }
}
</style>
"""

_ANNOUNCEMENT_HEADING = r"(?:[一二三四五六七八九十]+[、．.]|重要内容提示[：:])"
_ANNOUNCEMENT_BREAK = re.compile(rf"\n[ \t\u3000]*\n+|\n(?=[ \t\u3000]*{_ANNOUNCEMENT_HEADING})")


def show_quote(text: str):
    st.html(f'<blockquote class="jev-quote">{escape(text.strip())}</blockquote>')


def show_document_text(text: str):
    blocks = []
    for part in _ANNOUNCEMENT_BREAK.split(text.strip()):
        heading, _, body = part.strip().partition("\n")
        if re.match(_ANNOUNCEMENT_HEADING, heading):
            blocks.append(f"<h4>{escape(heading)}</h4>")
            if body.strip():
                blocks.append(f"<p>{escape(body.strip())}</p>")
        elif part.strip():
            blocks.append(f"<p>{escape(part.strip())}</p>")
    st.html('<article class="jev-document">' + "".join(blocks) + "</article>")
