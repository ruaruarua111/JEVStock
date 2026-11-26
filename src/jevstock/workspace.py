"""Shared status and appearance controls for the Streamlit workspace."""

from datetime import datetime
from html import escape

import httpx
import streamlit as st

from .config import Settings
from .data import SHANGHAI, Snapshot
from .i18n import language, tr


@st.cache_data(ttl=10, max_entries=16, show_spinner=False)
def _read_service(url: str) -> tuple[dict | None, str]:
    try:
        response = httpx.get(url, timeout=1.5, trust_env=False)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or payload.get("status") != "ok" or not payload.get("profile"):
            payload = None
    except (httpx.HTTPError, ValueError):
        payload = None
    return payload, datetime.now(SHANGHAI).strftime("%H:%M:%S")


def show_service(config: Settings) -> bool:
    """Show the health check everywhere and return whether the model profile matches."""
    health_url = config.fast_url.rstrip("/").removesuffix("/v1") + "/health"
    health, checked_at = _read_service(health_url)
    online = health is not None
    # 测试服务也会返回 OK。页面和服务的模式一致才开放研究与对照。
    matches = online and health["profile"] == config.profile
    laya = health.get("laya") if matches else None
    ready = matches and (laya is None or laya["available"])
    with st.container(key="service-status", gap="small"):
        if ready:
            st.badge(tr("推理服务已连接", "Inference connected"), color="green")
        elif matches:
            st.badge(tr("本地 Laya 未就绪", "Local Laya not ready"), color="orange")
        elif online:
            st.badge(tr("服务模式不匹配", "Mode mismatch"), color="orange")
        else:
            st.badge(tr("推理服务未连接", "Inference offline"), color="orange")
        with st.popover(tr("推理服务详情", "Inference details"), type="tertiary", width="stretch"):
            st.caption(
                "Laya + Codex"
                if config.profile == "live"
                else tr("测试判定器 · fixture", "Test service · fixture")
            )
            if laya and laya["error"]:
                st.caption(laya["error"])
            st.caption(tr(f"检查于 {checked_at}（上海时间）", f"Checked at {checked_at} (Shanghai time)"))
            st.code(health_url, language=None)
            if online:
                st.caption(
                    tr(
                        f"页面 {config.profile} · 服务 {health['profile']}",
                        f"App {config.profile} · service {health['profile']}",
                    )
                )
                if health["profile"] == "live" and health.get("slow_model"):
                    st.caption(f"Codex {health['slow_model']} · {health.get('slow_reasoning_effort', '—')}")
            st.button(
                tr("刷新连接", "Refresh"),
                icon=":material/refresh:",
                key="refresh-service",
                on_click=_read_service.clear,
                args=(health_url,),
            )
    return ready


def show_snapshot_details(snapshot: Snapshot):
    with st.container(key="source-details"):
        st.markdown(tr("**资料覆盖**", "**Coverage**"))
        st.write(snapshot.description)
        st.caption(
            f"{len(snapshot.companies)} 家公司 · {len(snapshot.announcements)} 份公告"
            f" · 历史日历 {snapshot.calendar[0]} 至 {snapshot.calendar[-1]}"
        )
        st.markdown(tr("**来源与校验**", "**Sources and verification**"))
        for paragraph in snapshot.source_note.split("\n\n"):
            st.markdown(paragraph)
        st.caption(f"快照 {snapshot.id} · SHA256 {snapshot.digest[:12]}")


def _toggle_language():
    st.query_params["lang"] = "zh" if language() == "en" else "en"


def show_topbar(page: str, view: str):
    st.button("Switch interface language", key="language-action", on_click=_toggle_language)
    # Only this static, repository-owned HTML executes JavaScript. The native
    # menu controls Streamlit's charts, widgets and per-browser preference.
    markup = """
<style>
.jev-topbar{display:flex;align-items:center;justify-content:space-between;gap:.6rem}
.jev-topbar[hidden],.stElementContainer:has(#jev-topbar-source[hidden]),.st-key-language-action{display:none}
.jev-topbar-page{font-size:.85rem;font-weight:640;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
[data-testid="stHeader"]:has(.jev-topbar){
    background:light-dark(#fafbfdf2,#121419f2);
    border-bottom:1px solid var(--jev-edge);
    backdrop-filter:blur(12px);
}
[data-testid="stHeader"] .jev-topbar{
    position:absolute;inset:.25rem 3.5rem .25rem 3.6rem;pointer-events:none;z-index:10;
}
[data-testid="stHeader"]:has(.jev-topbar) [data-testid="stToolbar"]{z-index:1}
[data-testid="stHeader"] .jev-toolbar-controls{pointer-events:auto}
.jev-toolbar-controls{display:flex;align-items:center;justify-content:flex-end;gap:.42rem;flex-shrink:0;position:relative}
.jev-toolbar-controls button{
    display:inline-flex;align-items:center;justify-content:center;gap:.33rem;
    min-height:2.12rem;font:inherit;font-size:.83rem;font-weight:620;color:inherit;
    padding:.25rem .56rem;border:1px solid var(--jev-edge);border-radius:.68rem;cursor:pointer;
    background:var(--jev-panel);white-space:nowrap;touch-action:manipulation;
    transition:background-color 120ms ease,border-color 120ms ease;
}
.jev-toolbar-controls button:hover{background:var(--jev-soft);border-color:var(--jev-accent)}
.jev-toolbar-controls button:focus-visible{outline:2px solid var(--jev-accent);outline-offset:2px}
.jev-toolbar-controls svg,.jev-mode-icon{color:var(--jev-accent);font-size:.94rem;line-height:1}
.jev-lang-toggle{min-width:2.5rem;font-variant-numeric:tabular-nums}
.jev-toolbar-controls [role="status"]:empty{display:none}
.jev-toolbar-controls [role="status"]{
    position:absolute;top:calc(100% + .5rem);right:0;width:max-content;max-width:15rem;
    padding:.45rem .65rem;background:var(--jev-panel);border:1px solid var(--jev-edge);border-radius:.6rem;
    font-size:.8rem;
}
.jev-setting-appearance [data-testid="stMainMenuList"]{visibility:hidden}
@media(max-width:600px){
    [data-testid="stHeader"] .jev-topbar{justify-content:flex-end}
    .jev-topbar-page{display:none}
}
</style>
<nav id="jev-topbar-source" class="jev-topbar" aria-label="__JEV_NAV__" data-lang="__JEV_LANG__" data-view="__JEV_VIEW__">
  <span class="jev-topbar-page">__JEV_PAGE__</span>
  <div class="jev-toolbar-controls">
    <button type="button" class="jev-lang-toggle" translate="no" aria-label="__JEV_LANG_LABEL__" title="__JEV_LANG_LABEL__">__JEV_LANG_NEXT__</button>
    <button type="button" class="jev-appearance-toggle" data-mode="System">
      <span class="jev-mode-icon" aria-hidden="true">◐</span>
      <span class="jev-appearance-mode">跟随系统</span>
    </button>
    <span role="status"></span>
  </div>
</nav>
<script>
(() => {
  const source = document.getElementById("jev-topbar-source");
  if (!source) return;
  const header = document.querySelector('[data-testid="stHeader"]');
  let root = source;
  if (header) {
    root = header.querySelector("#jev-topbar");
    if (!root) {
      root = source.cloneNode(true);
      root.id = "jev-topbar";
      header.append(root);
    }
    root.querySelector(".jev-topbar-page").textContent = source.querySelector(".jev-topbar-page").textContent;
    const langButton = root.querySelector(".jev-lang-toggle");
    const nextLanguage = source.querySelector(".jev-lang-toggle");
    langButton.textContent = nextLanguage.textContent;
    langButton.title = nextLanguage.title;
    langButton.setAttribute("aria-label", nextLanguage.title);
    root.setAttribute("aria-label", source.getAttribute("aria-label"));
    if (root.dataset.view !== source.dataset.view) {
      requestAnimationFrame(() => document.querySelector('[data-testid="stMain"]')?.scrollTo({top:0, behavior:"instant"}));
    }
    source.hidden = true;
  }
  root.dataset.lang = document.documentElement.lang = source.dataset.lang;
  root.dataset.view = source.dataset.view;
  const modes = ["System", "Dark", "Light"];
  const labels = {
    "zh-CN": {System:"跟随系统", Dark:"深色", Light:"浅色"},
    en: {System:"System", Dark:"Dark", Light:"Light"},
  };
  const icons = {System:"◐", Dark:"☾", Light:"☀︎"};
  const menuPrefix = "stMainMenuItem-theme-";
  const menuItem = mode => document.querySelector('[data-testid="' + menuPrefix + mode + '"]');
  const nextMode = mode => modes[(modes.indexOf(mode) + 1) % modes.length];

  function savedMode() {
    try {
      // Streamlit 1.66 persists the chosen mode independently of the OS color scheme.
      const mode = JSON.parse(localStorage.getItem("stActiveTheme-" + location.pathname + "-v2"));
      return modes.includes(mode) ? mode : null;
    } catch {
      return null;
    }
  }

  function markMode(mode) {
    const appearance = labels[root.dataset.lang];
    const current = appearance[mode];
    if (!current) return;
    const description = root.dataset.lang === "en"
      ? `Appearance: ${current}. Switch to ${appearance[nextMode(mode)]}`
      : `外观，当前${current}，切换到${appearance[nextMode(mode)]}`;
    document.querySelectorAll(".jev-appearance-toggle").forEach(button => {
      button.dataset.mode = mode;
      button.querySelector(".jev-appearance-mode").textContent = current;
      button.querySelector(".jev-mode-icon").textContent = icons[mode];
      button.setAttribute("aria-label", description);
      button.title = description;
    });
  }

  markMode(savedMode() || "System");
  if (root.dataset.ready) return;
  root.dataset.ready = "true";
  if (!document.documentElement.dataset.jevAppearanceListener) {
    document.documentElement.dataset.jevAppearanceListener = "true";
    document.addEventListener("click", event => {
      const item = event.target.closest?.('[data-testid^="' + menuPrefix + '"]');
      if (item) markMode(item.dataset.testid.slice(menuPrefix.length));
    }, true);
  }

  root.addEventListener("click", async event => {
    if (event.target.closest(".jev-lang-toggle")) {
      document.querySelector(".st-key-language-action button")?.click();
      return;
    }
    const button = event.target.closest(".jev-appearance-toggle");
    if (!button || root.dataset.switching) return;
    root.dataset.switching = "true";
    button.disabled = true;
    const note = root.querySelector('[role="status"]');
    note.textContent = "";
    const mode = nextMode(button.dataset.mode);
    document.documentElement.classList.add("jev-setting-appearance");
    try {
      // Open the native menu after the external click has finished bubbling.
      await new Promise(resolve => setTimeout(resolve, 0));
      const menu = document.querySelector('[data-testid="stMainMenuButton"]');
      if (!menuItem(mode)) menu?.click();
      for (let attempt = 0; attempt < 20 && !menuItem(mode); attempt += 1) {
        await new Promise(resolve => setTimeout(resolve, 30));
      }
      const item = menuItem(mode);
      if (!item) {
        if (menu?.getAttribute("aria-expanded") === "true") menu.click();
        note.textContent = root.dataset.lang === "en" ? "Use the application menu to change appearance." : "可从右上角菜单切换外观。";
        return;
      }
      item.click();
      markMode(mode);
      if (menu?.getAttribute("aria-expanded") === "true") menu.click();
      await new Promise(resolve => requestAnimationFrame(resolve));
    } finally {
      document.documentElement.classList.remove("jev-setting-appearance");
      delete root.dataset.switching;
      button.disabled = false;
      button.focus({preventScroll: true});
    }
  });
})();
</script>
"""
    values = {
        "PAGE": page,
        "VIEW": view,
        "LANG": language(),
        "NAV": tr("顶部栏", "Top bar"),
        "LANG_NEXT": tr("EN", "中文"),
        "LANG_LABEL": tr("切换为英文界面", "Switch interface to Chinese"),
    }
    for key, value in values.items():
        markup = markup.replace(f"__JEV_{key}__", escape(value))
    st.html(markup, unsafe_allow_javascript=True)
