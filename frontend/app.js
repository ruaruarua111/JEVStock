import { api, post, invalidate, requestKey, timings } from "./api.js";
import { t, node, notice, button, table, stateName } from "./ui.js";

const titles = {
  cases: ["案例演示", "Guided cases"],
  data: ["资料库", "Data library"],
  research: ["公告研究", "Announcement research"],
  decisions: ["决策建议", "Decision rules"],
  backtest: ["历史验证", "Historical tests"],
  account: ["模拟账户", "Paper accounts"],
  evaluation: ["公告配对评测", "Pairing evaluation"],
  history: ["运行记录", "Run history"],
};
const aliases = { evidence: "research", diagnostics: "evaluation" };
const query = new URLSearchParams(location.search);
const requested = query.get("view") || "research";
const state = {
  view: aliases[requested] || (requested in titles ? requested : "research"),
  key: query.get("dataset") || localStorage.getItem("jev-dataset"),
  datasets: [],
  health: null,
  drafts: new Map(),
  results: new Map(),
};
const mounted = new Map();
const jobs = new Map();
let toastTimer;
let pendingRestore = query.get("run");
const resultViews = {
  research: "research",
  decision: "decisions",
  backtest: "backtest",
  case: "cases",
};

async function restoreResult(record) {
  const routes = {
    research: `/research-runs/${record.id}/facts`,
    decision: `/decision-runs/${record.id}`,
    backtest: `/backtests/${record.id}`,
    case: `/case-runs/${record.id}`,
  };
  if (!routes[record.kind])
    throw new Error(t("记录类型无效", "Invalid record kind"));
  const value = await api(routes[record.kind], { fresh: true });
  results(record.kind === "case" ? "__cases" : value.dataset_key)[record.kind] =
    value;
  clearViews();
  if (value.dataset_key !== state.key) state.key = value.dataset_key;
  const values =
    record.kind === "case"
      ? { case_id: value.case_id }
      : record.kind === "research"
        ? { as_of: value.as_of }
        : record.kind === "decision"
          ? {
              as_of: value.as_of,
              cash: value.cash,
              account_id: value.account_id || "",
              ...value.params,
            }
          : {
              start: value.start,
              end: value.end,
              cash: (value.groups[0].initial_cash_fen / 100).toFixed(2),
              mode: value.research_ids?.length ? "replay" : "price",
              research_from: value.research_from || value.id,
              ...value.params,
            };
  go(resultViews[record.kind], values);
  resultURL(record.kind, value);
}
function resultURL(kind, result) {
  if (
    state.view !== resultViews[kind] ||
    (kind !== "case" && result.dataset_key !== state.key)
  )
    return;
  const url = new URL(location.href);
  // A decision also contains its evidence's research_id; its own ID restores the decision.
  url.searchParams.set(
    "run",
    kind === "research" ? result.research_id : result.id,
  );
  url.searchParams.set("kind", kind);
  history.replaceState(null, "", url);
}
window.jevstock = { timings, state }; // Local diagnostics, no credentials or inference responses.

function toast(text) {
  const box = document.querySelector("#toast");
  box.textContent = text;
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    box.hidden = true;
  }, 4500);
}
function localize() {
  const en = localStorage.getItem("jev-lang") === "en";
  document.documentElement.lang = en ? "en" : "zh-CN";
  document.title = t("JEVStock · 回购研究台", "JEVStock · Buyback Research");
  document.querySelectorAll("[data-zh]").forEach((element) => {
    element.textContent = en ? element.dataset.en : element.dataset.zh;
  });
  document.querySelector("#language-button").textContent = en ? "中文" : "EN";
}
function theme() {
  const choice = localStorage.getItem("jev-theme") || "system";
  const dark =
    choice === "dark" ||
    (choice === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  document.querySelector('meta[name="theme-color"]').content = dark
    ? "#101216"
    : "#f5f7fb";
  document.querySelector("#theme-button").textContent = {
    system: t("◐ 跟随系统", "◐ System"),
    dark: t("☾ 深色", "☾ Dark"),
    light: t("☀ 浅色", "☀ Light"),
  }[choice];
}
function clearViews() {
  for (const item of mounted.values()) {
    item.abort.abort();
    item.root.remove();
  }
  mounted.clear();
}
function selected() {
  return state.datasets.find((d) => d.key === state.key);
}
function results(key) {
  if (!state.results.has(key)) state.results.set(key, {});
  return state.results.get(key);
}
function updateQuery() {
  const url = new URL(location.href);
  url.searchParams.set("view", state.view);
  if (state.key) {
    url.searchParams.set("dataset", state.key);
    localStorage.setItem("jev-dataset", state.key);
  }
  history.replaceState(null, "", url);
}
function header() {
  document.querySelector(".context-bar").hidden = [
    "cases",
    "evaluation",
  ].includes(state.view);
  document.querySelector("#breadcrumb").textContent = t(...titles[state.view]);
  document.querySelectorAll("[data-view]").forEach((link) => {
    if (link.dataset.view === state.view)
      link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  const current = selected();
  const purpose = current?.purpose;
  const kind = document.querySelector("#dataset-kind");
  kind.textContent =
    purpose === "evaluation"
      ? t("配对评测资料", "Pairing evaluation")
      : purpose === "test"
        ? t("合成测试资料", "Synthetic test")
        : t("真实历史资料", "Historical source");
  const summary = document.querySelector("#dataset-summary");
  if (current)
    summary.textContent = `${current.companies.map((c) => `${c.name} ${c.symbol}`).join(" / ")} · ${current.announcement_count} ${t("份公告", "announcements")} · ${current.sessions[0]} — ${current.sessions.at(-1)} · ${t("资料版本", "Version")} ${current.key.slice(0, 8)}`;
}
function datasetOptions() {
  const select = document.querySelector("#dataset-select");
  select.replaceChildren();
  const groups =
    state.view === "evaluation"
      ? ["evaluation"]
      : state.view === "data"
        ? ["research", "evaluation", "test"]
        : state.health?.profile === "fixture"
          ? ["test"]
          : ["research"];
  if (selected() && !groups.includes(selected().purpose))
    groups.push(selected().purpose);
  const names = {
    research: t("研究与模拟", "Research and simulation"),
    evaluation: t("仅用于公告配对评测", "Pairing evaluation only"),
    test: t("合成测试数据", "Synthetic tests"),
  };
  for (const purpose of groups) {
    const rows = state.datasets.filter((d) => d.purpose === purpose);
    if (!rows.length) continue;
    const group = node("optgroup");
    group.label = names[purpose];
    for (const row of rows) {
      const text =
        purpose === "evaluation"
          ? `${row.companies.map((c) => c.name).join(" / ")} · ${t("跨公告配对", "Pairing study")}`
          : row.companies.map((c) => c.name).join(" / ");
      const option = node(
        "option",
        "",
        `${text} (${row.sessions[0]} — ${row.sessions.at(-1)})`,
      );
      option.value = row.key;
      group.append(option);
    }
    select.append(group);
  }
  if (state.key) select.value = state.key;
}
async function render() {
  const view = state.view;
  header();
  datasetOptions();
  updateQuery();
  const content = document.querySelector("#content");
  if (!state.datasets.length) {
    content.replaceChildren(
      notice(
        t(
          "正在读取资料。导航已就绪，数据返回后会显示在这里。",
          "Loading saved datasets. Navigation is ready.",
        ),
      ),
    );
    return;
  }
  const independent = ["cases", "evaluation"].includes(view);
  const id = independent ? view : `${state.key}:${view}`;
  for (const item of mounted.values()) item.root.hidden = true;
  if (mounted.has(id)) {
    const current = mounted.get(id);
    current.root.hidden = false;
    mounted.delete(id);
    mounted.set(id, current);
    return;
  }
  // Keep warm navigation bounded when users inspect many dataset versions.
  if (mounted.size >= 12) {
    const oldest = mounted.keys().next().value;
    mounted.get(oldest).abort.abort();
    mounted.get(oldest).root.remove();
    mounted.delete(oldest);
  }
  if (!mounted.size) content.replaceChildren();
  const root = node("section");
  const abort = new AbortController();
  mounted.set(id, { root, abort });
  content.append(root);
  const draftKey = id;
  if (!state.drafts.has(draftKey)) state.drafts.set(draftKey, {});
  const key = state.key;
  const resultKey = view === "cases" ? "__cases" : key;
  const context = {
    root,
    dataset: selected(),
    api,
    post,
    toast,
    go,
    reload: loadCatalog,
    draft: state.drafts.get(draftKey),
    results: results(resultKey),
    health: state.health,
    signal: abort.signal,
    runJob,
    selectAccount(id) {
      if (state.view !== "account") return;
      const url = new URL(location.href);
      url.searchParams.set("account", id);
      history.replaceState(null, "", url);
    },
    openDataset(key, view, values) {
      const match = state.datasets.find((d) => d.key === key || d.id === key);
      if (!match)
        throw new Error(
          t(
            "当前未导入配套行情，请先准备案例数据。",
            "Import the case price data first.",
          ),
        );
      state.key = match.key;
      go(view, values);
    },
    restore: restoreResult,
    notify(kind, value) {
      results(resultKey)[kind] = value;
      resultURL(kind, value);
      window.dispatchEvent(
        new CustomEvent("jev-result", {
          detail: { key: resultKey, kind, value },
        }),
      );
    },
    subscribe(kind, callback) {
      window.addEventListener(
        "jev-result",
        (event) => {
          const scope =
            kind === "any" ? event.detail.value.dataset_key : event.detail.key;
          if (
            scope === resultKey &&
            (event.detail.kind === kind || kind === "any")
          )
            callback(event.detail.value);
        },
        { signal: abort.signal },
      );
    },
  };
  try {
    const files = {
      data: "data",
      research: "research",
      decisions: "research",
      backtest: "backtest",
      account: "accounts",
      history: "records",
      evaluation: "evaluation",
      cases: "cases",
    };
    const page = await import(`./pages/${files[view]}.js`);
    await page.render({ ...context, view });
  } catch (error) {
    root.replaceChildren(
      notice(error.message, "error"),
      button(t("重试", "Retry"), () => {
        mounted.delete(id);
        root.remove();
        render();
      }),
    );
  }
}
function go(view, values) {
  const changed = state.view !== view;
  if (values) {
    const id = ["cases", "evaluation"].includes(view)
      ? view
      : `${state.key}:${view}`;
    state.drafts.set(id, { ...state.drafts.get(id), ...values });
    if (mounted.has(id)) {
      mounted.get(id).abort.abort();
      mounted.get(id).root.remove();
      mounted.delete(id);
    }
  }
  if (changed) {
    const url = new URL(location.href);
    url.searchParams.set("view", view);
    url.searchParams.delete("run");
    url.searchParams.delete("kind");
    history.pushState(null, "", url);
  }
  state.view = view;
  document.body.classList.remove("menu-open");
  if (changed) {
    window.scrollTo(0, 0);
    document.querySelector("#content").focus({ preventScroll: true });
  }
  const started = performance.now();
  render().then(() =>
    requestAnimationFrame(() =>
      timings.push({
        path: `navigation:${view}`,
        ms: +(performance.now() - started).toFixed(1),
        status: 200,
      }),
    ),
  );
}
async function loadCatalog() {
  try {
    const data = await api("/datasets", { fresh: true });
    state.datasets = data.datasets;
    const requestedDataset = state.datasets.find((d) =>
      [d.key, d.id].includes(state.key),
    );
    state.key =
      requestedDataset?.key ||
      state.datasets.find(
        (d) => d.purpose === "research" && d.account_days.length >= 2,
      )?.key ||
      state.datasets.find((d) => d.purpose === "research")?.key ||
      state.datasets[0]?.key;
    clearViews();
    await render();
    if (pendingRestore) {
      const id = pendingRestore;
      pendingRestore = null;
      try {
        await restoreResult({ id, kind: query.get("kind") || "research" });
      } catch (error) {
        toast(error.message);
      }
    }
    if (data.errors.length)
      toast(
        t(
          "部分资料未通过校验，请到资料库查看。",
          "Some datasets failed validation. Check the data library.",
        ),
      );
  } catch (error) {
    document.querySelector("#dataset-summary").textContent = error.message;
    document
      .querySelector("#content")
      .replaceChildren(
        notice(error.message, "error"),
        button(t("重新连接", "Reconnect"), loadCatalog),
      );
  }
}
async function health() {
  try {
    state.health = await api("/health", { fresh: true });
    const ready = state.health.models?.profile === state.health.profile;
    document.querySelector(".status-dot").classList.toggle("online", ready);
    document.querySelector("#service-label").textContent = ready
      ? t("模型服务已连接", "Models connected")
      : t("模型未就绪 · 可查看记录", "Models offline · Saved runs available");
    document.querySelector("#service-details").replaceChildren(
      table(
        [t("服务", "Service"), t("状态", "Status")],
        [
          [t("网页（8501）", "Web (8501)"), "HTML / CSS / JavaScript"],
          [t("业务 API（8000）", "Business API (8000)"), state.health.profile],
          [
            t("模型服务（8765）", "Models (8765)"),
            ready ? "Laya + Codex" : t("未就绪", "Not ready"),
          ],
          [
            "Codex",
            `${state.health.models?.slow_model || "—"} / ${state.health.models?.slow_reasoning_effort || "—"}`,
          ],
        ],
      ),
      button(t("重新检查连接", "Check connection"), health),
    );
  } catch (error) {
    document.querySelector("#service-label").textContent = t(
      "业务 API 未连接",
      "Business API offline",
    );
    document
      .querySelector("#service-details")
      .replaceChildren(notice(error.message, "error"));
  }
}
const stages = {
  queued: ["等待前一个任务", "Waiting for previous task"],
  starting: ["准备任务", "Preparing"],
  model_research: [
    "JEVDB 配对 → Laya 初判 → Codex 核验",
    "JEVDB pairing → Laya → Codex review",
  ],
  daily_backtest: [
    "逐日重算决策与账本",
    "Recomputing daily decisions and ledger",
  ],
  historical_decisions: [
    "逐日重算决策与账本",
    "Recomputing daily decisions and ledger",
  ],
  fixed_rules: ["比较五种固定交易规则", "Comparing five fixed trading rules"],
  completed: ["完成", "Completed"],
  failed: ["失败", "Failed"],
};
function saveJobs() {
  localStorage.setItem("jev-active-jobs", JSON.stringify([...jobs.keys()]));
}
function jobBanner() {
  const box = document.querySelector("#job-banner");
  box.hidden = !jobs.size;
  box.replaceChildren();
  for (const job of jobs.values()) {
    const seconds = Math.max(
      0,
      Math.floor((Date.now() - Date.parse(job.created_at)) / 1000),
    );
    box.append(
      node("span", "spinner"),
      document.createTextNode(
        ` ${t(...(stages[job.stage] || [job.stage, job.stage]))} · ${t("已等待", "Elapsed")} ${seconds}s `,
      ),
      button(t("查看任务", "View task"), () => go("history"), "compact quiet"),
    );
    const progress = node("progress");
    progress.setAttribute(
      "aria-label",
      t("后台任务进度", "Background task progress"),
    );
    if (job.total) {
      progress.max = job.total;
      progress.value = job.processed;
    }
    box.append(progress);
  }
}
async function watchJob(id) {
  let job;
  try {
    while (true) {
      job = await api(`/jobs/${id}`, { fresh: true });
      jobs.set(id, job);
      jobBanner();
      saveJobs();
      if (["succeeded", "failed", "interrupted"].includes(job.status)) break;
      await new Promise((resolve) =>
        setTimeout(resolve, document.hidden ? 5000 : 1500),
      );
    }
    if (job.status !== "succeeded") throw new Error(job.error || job.status);
    const kind = {
      research: "research",
      backtest: "backtest",
      collection: "collection",
      case_rules: "case",
    }[job.kind];
    let result = job.result;
    if (kind === "backtest")
      result = await api(`/backtests/${result.backtest_id}`, { fresh: true });
    if (kind === "collection") {
      await loadCatalog();
      toast(
        t(
          "新资料已保存，请选择查看。",
          "New dataset saved. Select it to inspect.",
        ),
      );
    } else {
      const resultKey = kind === "case" ? "__cases" : result.dataset_key;
      results(resultKey)[kind] = result;
      resultURL(kind, result);
      window.dispatchEvent(
        new CustomEvent("jev-result", {
          detail: { key: resultKey, kind, value: result },
        }),
      );
      toast(
        t("后台计算完成，可查看结果。", "Background calculation completed."),
      );
    }
    return result;
  } finally {
    jobs.delete(id);
    jobBanner();
    saveJobs();
  }
}
async function runJob(path, payload) {
  // Keep the same request key on a network retry; changing inputs creates a new operation.
  const signature = JSON.stringify([path, payload]);
  let pending;
  try {
    pending = JSON.parse(sessionStorage.getItem("jev-request"));
  } catch {
    /* No pending submission. */
  }
  if (pending?.signature !== signature)
    pending = { signature, key: requestKey() };
  sessionStorage.setItem("jev-request", JSON.stringify(pending));
  const job = await post(path, { ...payload, request_key: pending.key });
  sessionStorage.removeItem("jev-request");
  jobs.set(job.id, job);
  saveJobs();
  jobBanner();
  return watchJob(job.id);
}
document.addEventListener("click", (event) => {
  const nav = event.target.closest("a[data-view]");
  if (
    nav &&
    event.button === 0 &&
    !event.ctrlKey &&
    !event.metaKey &&
    !event.shiftKey &&
    !event.altKey
  ) {
    event.preventDefault();
    go(nav.dataset.view);
  }
  const close = event.target.closest("[data-close]");
  if (close) close.closest("dialog").close();
});
document
  .querySelector("#dataset-select")
  .addEventListener("change", (event) => {
    state.key = event.target.value;
    // A saved run/account belongs to its source dataset. Do not carry its deep link into another company.
    const url = new URL(location.href);
    url.searchParams.set("dataset", state.key);
    for (const name of ["run", "kind", "account"])
      url.searchParams.delete(name);
    history.pushState(null, "", url);
    render();
  });
document.querySelector("#refresh-data").addEventListener("click", () => {
  invalidate();
  loadCatalog();
});
document
  .querySelector("#menu-button")
  .addEventListener("click", () => document.body.classList.toggle("menu-open"));
document.querySelector("#service-button").addEventListener("click", () => {
  document.querySelector("#service-dialog").showModal();
  health();
});
document.querySelector("#language-button").addEventListener("click", () => {
  localStorage.setItem("jev-lang", t("en", "zh"));
  localize();
  theme();
  clearViews();
  render();
  health();
});
document.querySelector("#theme-button").addEventListener("click", () => {
  const modes = ["system", "dark", "light"];
  localStorage.setItem(
    "jev-theme",
    modes[
      (modes.indexOf(localStorage.getItem("jev-theme") || "system") + 1) %
        modes.length
    ],
  );
  theme();
});
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", theme);
window.addEventListener("popstate", () => {
  const url = new URL(location.href);
  state.view =
    url.searchParams.get("view") in titles
      ? url.searchParams.get("view")
      : "research";
  const dataset = state.datasets.find((d) =>
    [d.id, d.key].includes(url.searchParams.get("dataset")),
  );
  if (dataset) state.key = dataset.key;
  const run = url.searchParams.get("run"),
    kind = url.searchParams.get("kind");
  const restored = results(kind === "case" ? "__cases" : state.key)[kind];
  if (
    run &&
    kind in resultViews &&
    (restored?.id || restored?.research_id) !== run
  )
    restoreResult({ id: run, kind }).catch((error) => toast(error.message));
  else render();
});
const iconPaths = {
  data: '<ellipse cx="12" cy="5" rx="7" ry="3"/><path d="M5 5v14c0 4 14 4 14 0V5M5 12c0 4 14 4 14 0"/>',
  research: '<path d="M5 3h10l4 4v14H5zM14 3v5h5M8 12h8M8 16h5"/>',
  decisions: '<path d="m12 3 9 9-9 9-9-9Z"/><path d="m8 12 3 3 5-6"/>',
  backtest: '<path d="M3 4v17h18M6 16l4-6 4 3 6-8"/>',
  account:
    '<rect x="3" y="5" width="18" height="15" rx="3"/><path d="M3 9h18M15 14h3"/>',
  evaluation:
    '<rect x="3" y="3" width="18" height="18" rx="3"/><path d="M3 9h18M3 15h18M9 3v18M15 3v18"/>',
  history: '<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',
  cases: '<path d="M3 4h7l2 2 2-2h7v16h-7l-2 2-2-2H3zM12 6v16"/>',
};
document.querySelectorAll(".nav-icon").forEach((icon) => {
  const path = iconPaths[icon.parentElement.dataset.view];
  icon.innerHTML = `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true">${path}</svg>`;
});
localize();
theme();
render();
loadCatalog();
health();
setInterval(health, 30000);
try {
  for (const id of JSON.parse(localStorage.getItem("jev-active-jobs") || "[]"))
    watchJob(id).catch((error) => toast(error.message));
} catch {
  localStorage.removeItem("jev-active-jobs");
}
