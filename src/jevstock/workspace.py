"""Shared status and appearance controls for the Streamlit workspace."""

from datetime import datetime
from html import escape

import httpx
import streamlit as st

from .config import Settings
from .data import SHANGHAI, Snapshot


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
    ready = online and health["profile"] == config.profile
    with st.container(border=True, key="service-status"):
        title, refresh = st.columns([3, 2], vertical_alignment="center")
        title.html(
            '<div class="jev-card-title"><span class="jev-icon" aria-hidden="true">⇄</span>推理服务</div>'
        )
        refresh.button(
            "刷新",
            icon=":material/refresh:",
            help="重新检查推理服务",
            key="refresh-service",
            on_click=_read_service.clear,
            args=(health_url,),
        )
        if ready:
            st.badge("推理服务已连接", color="green")
        elif online:
            st.badge("服务模式不匹配", color="orange")
        else:
            st.badge("推理服务未连接", color="orange")
        st.caption("本地 Laya + Codex" if config.profile == "live" else "测试判定器 · fixture")
        with st.expander("连接详情"):
            st.caption(f"最近检查 {checked_at}（上海时间）")
            st.code(health_url, language=None)
            if online:
                st.caption(f"页面模式 {config.profile} · 服务模式 {health['profile']}")
                if health["profile"] == "live" and health.get("slow_model"):
                    st.caption(
                        f"Codex {health['slow_model']} · {health.get('slow_reasoning_effort', '未报告')}"
                    )
                    st.caption("Codex 登录状态在模型调用时核验。")
            else:
                st.caption(f"启动 {config.profile} 服务后，点上方刷新。")
    return ready


def show_snapshot_details(snapshot: Snapshot):
    with st.container(key="source-details"):
        st.markdown("**资料覆盖**")
        st.write(snapshot.description)
        st.caption(
            f"{len(snapshot.companies)} 家公司 · {len(snapshot.announcements)} 份公告"
            f" · 历史日历 {snapshot.calendar[0]} 至 {snapshot.calendar[-1]}"
        )
        st.markdown("**来源与校验**")
        for paragraph in snapshot.source_note.split("\n\n"):
            st.markdown(paragraph)
        st.caption(f"快照 {snapshot.id} · SHA256 {snapshot.digest[:12]}")


def show_topbar(page: str):
    # Only this static, repository-owned HTML executes JavaScript. The native
    # menu controls Streamlit's charts, widgets and per-browser preference.
    markup = """
<style>
.jev-topbar{display:flex;align-items:center;justify-content:space-between;gap:.6rem}
.jev-topbar[hidden],.stElementContainer:has(#jev-topbar-source[hidden]){display:none}
.jev-topbar-page{font-size:.84rem;font-weight:650;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
[data-testid="stHeader"]:has(.jev-topbar){
    background:light-dark(#fafbfdf2,#121419f2);
    border-bottom:1px solid var(--jev-edge);
    backdrop-filter:blur(12px);
}
[data-testid="stHeader"] .jev-topbar{
    position:absolute;inset:.25rem 3.5rem .25rem 3.6rem;pointer-events:none;z-index:10;
}
[data-testid="stHeader"]:has(.jev-topbar) [data-testid="stToolbar"]{z-index:1}
[data-testid="stHeader"] .jev-appearance{pointer-events:auto}
.jev-appearance{display:flex;align-items:center;justify-content:flex-end;gap:.6rem;flex-wrap:wrap}
.jev-appearance-label{font-size:.8rem;font-weight:600}
.jev-appearance-toggle{
    display:grid;grid-template-columns:1.62rem minmax(3.25rem,auto) 1.62rem;align-items:center;
    column-gap:.38rem;font:inherit;font-size:.81rem;font-weight:650;color:inherit;
    padding:.2rem .32rem;border:1px solid var(--jev-edge);border-radius:.72rem;cursor:pointer;
    background:var(--jev-panel);
}
.jev-appearance-toggle::after{content:""}
.jev-appearance-toggle .jev-icon{width:1.62rem;height:1.62rem}
.jev-appearance-toggle:hover{background:var(--jev-soft)}
.jev-appearance-toggle:focus-visible{outline:2px solid var(--jev-accent);outline-offset:1px}
.jev-appearance [role="status"]:empty{display:none}
.jev-appearance [role="status"]{flex-basis:100%;text-align:right;font-size:.8rem}
.jev-setting-appearance [data-testid="stMainMenuList"]{visibility:hidden}
@media(max-width:600px){
    [data-testid="stHeader"] .jev-topbar{justify-content:flex-end}
    .jev-topbar-page,.jev-appearance-label{display:none}
}
</style>
<nav id="jev-topbar-source" class="jev-topbar" aria-label="顶部栏">
  <span class="jev-topbar-page">__JEV_PAGE__</span>
  <div class="jev-appearance">
    <span class="jev-appearance-label" aria-hidden="true">外观</span>
    <button type="button" class="jev-appearance-toggle" data-mode="System"
            aria-label="外观，当前跟随系统，点击切换到深色">
      <span class="jev-icon" aria-hidden="true">◐</span>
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
    source.hidden = true;
  }
  if (root.dataset.ready) return;
  root.dataset.ready = "true";
  const modes = ["System", "Dark", "Light"];
  const appearances = {
    System: {label: "跟随系统", icon: "◐"},
    Dark: {label: "深色", icon: "☾"},
    Light: {label: "浅色", icon: "☀︎"},
  };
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
    const current = appearances[mode];
    if (!current) return;
    const description = "外观，当前" + current.label + "，点击切换到" + appearances[nextMode(mode)].label;
    document.querySelectorAll(".jev-appearance-toggle").forEach(button => {
      button.dataset.mode = mode;
      button.querySelector(".jev-appearance-mode").textContent = current.label;
      button.querySelector(".jev-icon").textContent = current.icon;
      button.setAttribute("aria-label", description);
      button.title = description;
    });
  }

  markMode(savedMode() || "System");
  if (!document.documentElement.dataset.jevAppearanceListener) {
    document.documentElement.dataset.jevAppearanceListener = "true";
    document.addEventListener("click", event => {
      const item = event.target.closest?.('[data-testid^="' + menuPrefix + '"]');
      if (item) markMode(item.dataset.testid.slice(menuPrefix.length));
    }, true);
  }

  root.addEventListener("click", async event => {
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
        note.textContent = "外观切换暂不可用，可用右上角菜单。";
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
    st.html(markup.replace("__JEV_PAGE__", escape(page)), unsafe_allow_javascript=True)
