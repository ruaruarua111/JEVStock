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
.block-container { padding-top: 4.35rem; max-width: 1280px; }
[data-testid="stMain"] { scroll-padding-top: 4.35rem; }
[data-testid="stMain"] :is(h1,h2,h3,button,summary) { scroll-margin-top: .5rem; }
[data-testid="stMain"] h1 { font-size: clamp(1.88rem, 3.2vw, 2.55rem); letter-spacing: -.028em; text-wrap: balance; }
[data-testid="stMain"] h3 { text-wrap: pretty; }
[data-testid="stApp"] button:is([kind="primary"], [kind="primaryFormSubmit"]):not(:disabled) {
    color: light-dark(#ffffff, #101115);
}
[data-testid="stApp"] button:is([kind="primary"], [kind="primaryFormSubmit"]):not(:disabled):hover {
    background: light-dark(#17479f, #a6c5ff);
    border-color: transparent;
}
[data-testid="stSidebarContent"] {
    display: flex; flex-direction: column; overflow: hidden;
}
[data-testid="stSidebarHeader"] { flex-shrink: 0; }
[data-testid="stSidebarUserContent"] {
    display: flex; flex-direction: column; flex: 1 1 auto; min-height: 0; padding-bottom: 1rem;
}
[data-testid="stSidebarUserContent"] > div:has(> [data-testid="stVerticalBlock"]) {
    display: flex; flex-direction: column; flex: 1 1 auto; min-height: 0;
}
[data-testid="stSidebarUserContent"] > div > [data-testid="stVerticalBlock"] {
    flex: 1 1 auto; min-height: 0;
}
[data-testid="stSidebarUserContent"] [data-testid="stLayoutWrapper"]:has(> .st-key-sidebar-controls) {
    flex: 1 1 auto; min-height: 0; overflow-y: auto; overscroll-behavior-y: contain;
    scrollbar-width: thin; padding-bottom: .25rem;
}
[data-testid="stSidebarUserContent"] [data-testid="stLayoutWrapper"]:has(> :is(.st-key-sidebar-brand, .st-key-sidebar-footer)) {
    flex-shrink: 0;
}
.jev-brand { display: flex; align-items: center; gap: .55rem; font-size: 1.18rem; font-weight: 680; }
.jev-brand .jev-icon { color: white; background: #27528f; }
.st-key-service-status { border-top: 1px solid var(--jev-edge); padding-top: .6rem; }
.st-key-service-status [data-testid="stPopoverButton"] { justify-content: space-between; padding-inline: 0; }
.st-key-sidebar-source :is([data-testid="stWidgetLabel"], summary, [data-testid="stCaptionContainer"]) {
    min-width: 0; overflow-wrap: anywhere;
}
.st-key-sidebar-source summary p { white-space: normal; }
[role="listbox"] [role="option"] { white-space: normal; overflow-wrap: anywhere; }
.st-key-sidebar-source [class*="st-key-source-selection"] [data-testid="stWidgetLabel"] p { font-weight: 660; }
.st-key-sidebar-source .react-aria-ComboBox > div:has([role="combobox"]),
:is(.st-key-research-controls,.st-key-evidence-scope,.st-key-contrast-controls,.st-key-history-controls,.st-key-evaluation-controls)
    .react-aria-ComboBox > div:has([role="combobox"]),
.st-key-research-controls [data-testid="stTextAreaRootElement"],
.st-key-history-controls [data-testid="stTextInputRootElement"] {
    border-radius: .65rem;
    background: var(--jev-soft);
    box-shadow: inset 0 0 0 1px var(--jev-edge);
}
.st-key-sidebar-source [class*="st-key-source-selection"] .react-aria-ComboBox > div:has([role="combobox"]) {
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--jev-accent) 45%, var(--jev-edge));
}
.st-key-sidebar-source .react-aria-ComboBox > div:focus-within,
.st-key-research-controls .react-aria-ComboBox > div:focus-within,
.st-key-research-controls [data-testid="stTextAreaRootElement"]:focus-within {
    box-shadow: inset 0 0 0 1px var(--jev-accent);
}
.st-key-sidebar-navigation [data-testid="stWidgetLabel"] p { color: var(--jev-muted); font-size: .8rem; }
.st-key-sidebar-navigation [role="radiogroup"] { align-items: stretch; width: 100%; gap: .17rem; }
.st-key-sidebar-navigation [role="radiogroup"] label {
    min-height: 2.5rem; padding: .35rem .62rem; border-radius: .64rem; width: 100%; cursor: pointer;
}
.st-key-sidebar-navigation [role="radiogroup"] label:hover {
    background: color-mix(in srgb, currentColor 5%, transparent);
}
.st-key-sidebar-navigation [role="radiogroup"] label:has(input:focus-visible) {
    outline: 2px solid var(--jev-accent); outline-offset: -2px;
}
.st-key-sidebar-navigation [role="radiogroup"] label:has(input:checked) {
    background: color-mix(in srgb, var(--jev-accent) 10%, var(--jev-panel));
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--jev-accent) 28%, var(--jev-edge));
    font-weight: 650;
}
[data-testid="stMain"] [data-testid="stLayoutWrapper"]:has(> :is(.st-key-case-controls, .st-key-research-navigation)) {
    position: sticky; top: 3.75rem; z-index: 12; background: light-dark(#f6f7fa, #101115);
}
[data-testid="stMain"]:has(.st-key-research-navigation) { scroll-padding-top: 10.5rem; }
[data-testid="stMain"]:has(.st-key-case-controls) { scroll-padding-top: 13rem; }
@supports (container-type: scroll-state) {
    /* The case toolbar shrinks at the sticky threshold. Scroll anchoring
       otherwise offsets that shrink and pulls a slow scroll back across it. */
    [data-testid="stMain"]:has(.st-key-case-controls) { overflow-anchor: none; }
}
[data-testid="stLayoutWrapper"]:has(> .st-key-case-controls) {
    container-name: case-navigation; container-type: scroll-state;
}
.st-key-case-filters [data-testid="stColumn"] { min-width: 0; }
:is(.st-key-case-actions, .st-key-research-navigation) [data-testid="stButtonGroup"] button {
    flex: 1 1 0; min-width: 0; min-height: 3rem; padding: .36rem .5rem;
    justify-content: center; font-weight: 650; text-align: center; touch-action: manipulation;
}
:is(.st-key-case-actions, .st-key-research-navigation) [data-testid="stButtonGroup"] button p {
    white-space: normal; overflow-wrap: anywhere; line-height: 1.25;
}
:is(.st-key-case-actions, .st-key-research-navigation) [data-testid="stButtonGroup"]
    button:is([aria-checked="true"], [aria-pressed="true"]) {
    background: color-mix(in srgb, var(--jev-accent) 12%, var(--jev-panel)); color: var(--jev-accent);
}
:is(.st-key-case-actions, .st-key-research-navigation) [data-testid="stButtonGroup"] button:focus-visible {
    outline: 2px solid var(--jev-accent); outline-offset: -2px;
}
.st-key-section-intro { gap: .35rem; }
.st-key-section-intro [data-testid="stHeading"] [data-testid="stMarkdownContainer"] { margin-bottom: 0; }
.st-key-section-intro :is(h2, h3) { font-size: 1.34rem; margin: 0; padding: 0; line-height: 1.4; }
.st-key-section-intro [data-testid="stCaptionContainer"] { color: var(--jev-muted); }
@container case-navigation scroll-state(stuck: top) {
    .st-key-case-controls { padding: .52rem .62rem; gap: .38rem; border-radius: .76rem; }
    .st-key-case-controls [data-testid="stWidgetLabel"] {
        position: absolute; inline-size: 1px; block-size: 1px; overflow: hidden; clip-path: inset(50%);
    }
    .st-key-case-controls .st-key-case-actions [data-testid="stButtonGroup"] button { min-height: 2.75rem; }
    @media (min-width: 1180px) {
        .st-key-case-controls {
            display: grid; grid-template-columns: minmax(0, 1.1fr) minmax(0, 1fr); align-items: center;
        }
    }
}
.st-key-account-dock {
    display: grid; grid-template-columns: minmax(14rem, 1fr) minmax(0, 1.6fr); align-items: center;
    padding: .5rem .75rem; background: var(--jev-panel); border: 1px solid var(--jev-edge);
    border-radius: .8rem; box-shadow: var(--jev-shadow);
}
.st-key-account-dock > [data-testid="stLayoutWrapper"] { width: 100%; min-width: 0; }
.st-key-account-dock-picker [data-testid="stWidgetLabel"] p { font-size: .78rem; }
.jev-account-dock-links {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: .3rem .7rem;
    color: var(--jev-muted); font-size: .8rem; font-variant-numeric: tabular-nums;
}
.jev-account-dock-links span { white-space: nowrap; }
.jev-account-dock-links strong { color: light-dark(#192338, #edf0f7); }
.jev-account-dock-links a {
    display: inline-flex; align-items: center; min-height: 2.75rem; padding-inline: .48rem;
    color: var(--jev-accent); border-radius: .5rem; text-decoration: none; font-weight: 650;
}
.jev-account-dock-links a:hover { background: var(--jev-soft); }
.jev-account-dock-links a:focus-visible { outline: 2px solid var(--jev-accent); outline-offset: -2px; }
:is(.st-key-manual-account, .st-key-account-clock, .st-key-paper-chart,
    .st-key-order-entry, .st-key-case-controls, .st-key-research-navigation, .st-key-case-summary, .st-key-case-stage,
    .st-key-case-settlement, .st-key-case-orders, .st-key-replay-overview,
    .st-key-sidebar-source, .st-key-account-positions, .st-key-account-orders, .st-key-research-controls,
    .st-key-research-result, .st-key-saved-research, .st-key-evaluation-controls,
    .st-key-evidence-scope, .st-key-contrast-controls, .st-key-history-controls,
    [class*="st-key-paired-filing-"], [class*="st-key-announcement-sheet-"]) {
    background: var(--jev-panel);
    border-color: var(--jev-edge);
    border-radius: 1rem;
    box-shadow: var(--jev-shadow);
}
.st-key-source-details p, .st-key-source-details a { overflow-wrap: anywhere; }
.st-key-evidence-pair { align-items: stretch; }
.st-key-evidence-pair > [data-testid="stLayoutWrapper"] { flex: 1 1 min(100%, 20rem); min-width: 0; }
.st-key-evidence-pair [class*="st-key-paired-filing-"] h3 {
    font-size: 1.12rem; line-height: 1.45; overflow-wrap: anywhere;
}
.st-key-evidence-pair [data-testid="stLayoutWrapper"]:has(> [class*="st-key-filing-footer-"]) {
    margin-top: auto;
}
.jev-order-quote {
    display: flex; flex-wrap: wrap; justify-content: space-between; gap: .4rem .75rem;
    padding: .55rem .72rem; border: 1px solid var(--jev-edge); border-radius: .65rem;
    background: var(--jev-soft); color: var(--jev-muted); font-size: .83rem;
    font-variant-numeric: tabular-nums;
}
.jev-order-quote strong { color: light-dark(#192338, #edf0f7); }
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
.jev-icon {
    display: inline-grid; place-items: center; width: 1.8rem; height: 1.8rem; flex: 0 0 1.8rem;
    border-radius: .53rem; background: var(--jev-soft); color: var(--jev-accent);
    font-family: "Segoe UI Symbol", system-ui, sans-serif; font-size: .94rem; line-height: 1;
}
.jev-progress { width: 100%; padding-top: .22rem; font-variant-numeric: tabular-nums; }
.jev-progress-label, .jev-progress-dates { display: flex; justify-content: space-between; gap: .6rem; align-items: baseline;
    color: var(--jev-muted); font-size: .8rem; margin-bottom: .32rem; }
.jev-progress-value { font-weight: 650; color: inherit; }
.jev-progress-dates { margin-top: .42rem; margin-bottom: 0; font-size: .74rem; }
.jev-progress progress { display: block; width: 100%; height: .45rem; appearance: none;
    border: 0; border-radius: 999px; overflow: hidden; background: var(--jev-edge); }
.jev-progress progress::-webkit-progress-bar { background: var(--jev-edge); border-radius: 999px; }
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
.jev-document {
    max-width: 46rem; margin-inline: auto; padding: clamp(.85rem, 2vw, 1.55rem);
    border: 1px solid var(--jev-edge); border-radius: .78rem; background: var(--jev-panel);
    line-height: 1.8; font-size: .95rem;
}
.jev-document p {
    margin: 0 0 .75em; white-space: pre-line; overflow-wrap: anywhere; line-height: inherit;
}
.jev-document p:last-child { margin-bottom: 0; }
.jev-document h4 {
    font-size: 1rem; margin: 1.35rem 0 .5rem; padding: 0 0 0 .65rem;
    border-left: 2px solid var(--jev-accent); font-weight: 680; line-height: 1.5;
}
.jev-document h4:first-child { margin-top: 0; }
.jev-document .jev-document-point { padding-inline-start: .65rem; }
.jev-evidence-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .8rem; }
.jev-evidence-item { background: var(--jev-soft); border: 1px solid var(--jev-edge);
    border-radius: .78rem; padding: .8rem .95rem; }
.jev-evidence-item h4 { margin: 0 0 .45rem; font-size: .93rem; font-weight: 680; }
.jev-evidence-item blockquote { margin: .42rem 0; line-height: 1.72; white-space: pre-line;
    padding-inline-start: .6rem; border-inline-start: 2px solid var(--jev-edge);
    overflow-wrap: anywhere; }
.jev-evidence-item p { margin: .35rem 0 0; font-size: .82rem; color: var(--jev-muted); }
.jev-quote {
    background: var(--jev-soft); border: 1px solid var(--jev-edge);
    border-left: 2px solid var(--jev-accent); border-radius: .65rem;
    margin: 0; padding: .72rem .9rem; white-space: pre-wrap; line-height: 1.8; overflow-wrap: anywhere;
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
    .block-container { padding-top: 4.1rem; }
    .st-key-case-filters [data-testid="stHorizontalBlock"] { flex-wrap: nowrap; gap: .4rem; }
    .st-key-case-filters [data-testid="stColumn"] { flex-shrink: 1; }
    :is(.st-key-case-actions, .st-key-research-navigation) [data-testid="stButtonGroup"] button { font-size: .81rem; }
    .st-key-account-dock { grid-template-columns: minmax(0, 1fr); gap: .2rem; padding: .35rem .5rem; }
    .jev-account-dock-links { justify-content: flex-start; gap: 0 .38rem; font-size: .75rem; }
    :is(.st-key-paper-panels,.st-key-evidence-pair) { flex-direction: column; }
    :is(.st-key-paper-panels,.st-key-evidence-pair) > [data-testid="stLayoutWrapper"] { flex: 0 0 auto; width: 100%; }
    .jev-evidence-grid { grid-template-columns: minmax(0, 1fr); }
}
@media (prefers-reduced-motion: reduce) {
    .jev-toolbar-controls button { transition: none; }
}
</style>
"""

_ANNOUNCEMENT_HEADING = r"(?:[一二三四五六七八九十]+[、．.]|重要内容提示[：:])"
_ANNOUNCEMENT_POINT = r"(?:[●•□√]|[（(][一二三四五六七八九十\d]+[）)]|\d{1,2}、)"
_ANNOUNCEMENT_BREAK = re.compile(
    rf"\n[ \t\u3000]*\n+|\n(?=[ \t\u3000]*(?:{_ANNOUNCEMENT_HEADING}|{_ANNOUNCEMENT_POINT}))"
)


def show_section_intro(title: str, description: str):
    with st.container(gap=None, key="section-intro"):
        st.subheader(title)
        st.caption(description)


def show_quote(text: str):
    st.html(f'<blockquote class="jev-quote">{escape(text.strip())}</blockquote>')


def show_document_text(text: str):
    # 展示时按标题和条目拆段，转义后按原句显示。资料快照仍保存完整正文。
    blocks = []
    for part in _ANNOUNCEMENT_BREAK.split(text.strip().replace("\r\n", "\n")):
        heading, _, body = part.strip().partition("\n")
        if re.match(_ANNOUNCEMENT_HEADING, heading):
            blocks.append(f"<h4>{escape(heading)}</h4>")
            if body.strip():
                blocks.append(f"<p>{escape(body.strip())}</p>")
        elif re.match(_ANNOUNCEMENT_POINT, heading):
            blocks.append(f'<p class="jev-document-point">{escape(part.strip())}</p>')
        elif heading:
            blocks.append(f"<p>{escape(part.strip())}</p>")
    st.html('<article class="jev-document">' + "".join(blocks) + "</article>")
