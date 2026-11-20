"""Shared status and appearance controls for the Streamlit workspace."""

from datetime import datetime
from html import escape

import httpx
import streamlit as st

from .config import Settings
from .data import SHANGHAI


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
        title.markdown("**推理服务**")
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


def show_topbar(page: str):
    # Only this static, repository-owned HTML executes JavaScript. The native
    # menu controls Streamlit's charts, widgets and per-browser preference.
    markup = """
<style>
.jev-topbar{display:flex;align-items:center;justify-content:space-between;gap:.6rem}
.jev-topbar[hidden],.stElementContainer:has(#jev-topbar-source[hidden]){display:none}
.jev-topbar-page{font-size:.84rem;font-weight:650;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
[data-testid="stHeader"]:has(.jev-topbar){
    background:light-dark(#f6f7faf2,#101115f2);
    border-bottom:1px solid light-dark(#dde2ea,#343a48);
    backdrop-filter:blur(12px);
}
[data-testid="stHeader"] .jev-topbar{
    position:absolute;inset:.25rem 3.5rem .25rem 3.6rem;pointer-events:none;z-index:10;
}
[data-testid="stHeader"]:has(.jev-topbar) [data-testid="stToolbar"]{z-index:1}
[data-testid="stHeader"] .jev-appearance{pointer-events:auto}
.jev-appearance{display:flex;align-items:center;justify-content:flex-end;gap:.6rem;flex-wrap:wrap}
.jev-appearance-label{font-size:.8rem;font-weight:600}
.jev-appearance-options{display:inline-flex;padding:.2rem;border-radius:.8rem;
    background:color-mix(in srgb,currentColor 7%,transparent)}
.jev-appearance button{font:inherit;font-size:.8rem;color:inherit;border:0;
    background:transparent;padding:.32rem .64rem;border-radius:.6rem;cursor:pointer;min-height:2rem}
.jev-appearance button[aria-pressed="true"]{background:light-dark(#fff,#292e38);
    box-shadow:0 1px 3px #0002;font-weight:650}
.jev-appearance button:hover:not([aria-pressed="true"]){background:color-mix(in srgb,currentColor 6%,transparent)}
.jev-appearance button:focus-visible{outline:2px solid light-dark(#2258bf,#8ab2ff);outline-offset:1px}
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
    <div class="jev-appearance-options" role="group" aria-label="界面外观">
      <button type="button" data-mode="System" aria-pressed="true">跟随系统</button>
      <button type="button" data-mode="Light" aria-pressed="false">浅色</button>
      <button type="button" data-mode="Dark" aria-pressed="false">深色</button>
    </div>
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
  const modes = ["System", "Light", "Dark"];
  const menuPrefix = "stMainMenuItem-theme-";
  const menuItem = mode => document.querySelector('[data-testid="' + menuPrefix + mode + '"]');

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
    document.querySelectorAll(".jev-topbar button[data-mode]").forEach(button => {
      button.setAttribute("aria-pressed", String(button.dataset.mode === mode));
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
    const button = event.target.closest("button[data-mode]");
    if (!button || root.dataset.switching || button.getAttribute("aria-pressed") === "true") return;
    root.dataset.switching = "true";
    const note = root.querySelector('[role="status"]');
    note.textContent = "";
    const mode = button.dataset.mode;
    const menu = document.querySelector('[data-testid="stMainMenuButton"]');
    document.documentElement.classList.add("jev-setting-appearance");
    try {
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
      requestAnimationFrame(() => button.focus({preventScroll: true}));
    } finally {
      document.documentElement.classList.remove("jev-setting-appearance");
      delete root.dataset.switching;
    }
  });
})();
</script>
"""
    st.html(markup.replace("__JEV_PAGE__", escape(page)), unsafe_allow_javascript=True)
