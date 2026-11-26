import { appIcon } from "./icons.js";
import { createNotifications } from "./notifications.js";
import { api, post, invalidate, requestKey, timings } from "./api.js";
import { t, node, notice, button, table, stateName, agentName } from "./ui.js";
import { taskCard, terminal } from "./tasks.js";
import { renderModelSettings } from "./service-settings.js";

const titles = {
  home: ["工作台", "Overview"],
  cases: ["案例演示", "Guided cases"],
  data: ["资料库", "Data library"],
  research: ["公告研究", "Announcement research"],
  decisions: ["决策建议", "Decision rules"],
  backtest: ["决策回测", "Decision backtests"],
  account: ["模拟账户", "Paper accounts"],
  evaluation: ["公告配对评测", "Pairing evaluation"],
  history: ["运行记录", "Run history"],
};
const aliases = { evidence: "research", diagnostics: "evaluation" };
const query = new URLSearchParams(location.search);
const requested = query.get("view") || "home";
const state = {
  view: aliases[requested] || (requested in titles ? requested : "home"),
  key: query.get("dataset") || localStorage.getItem("jev-dataset"),
  datasets: [],
  health: null,
  drafts: new Map(),
  results: new Map(),
};
const mounted = new Map();
const jobs = new Map();
const watching = new Set();
let notificationCenter;
let toastTimer;
let pendingRestore = query.get("run");
let navigationVersion = 0;
const resultViews = {
  research: "research",
  decision: "decisions",
  backtest: "backtest",
  case: "cases",
};

async function restoreResult(record) {
  const version = ++navigationVersion;
  const routes = {
    research: `/research-runs/${record.id}/facts`,
    decision: `/decision-runs/${record.id}`,
    backtest: `/backtests/${record.id}`,
    case: `/case-runs/${record.id}`,
  };
  if (!routes[record.kind])
    throw new Error(t("记录类型无效", "Invalid record kind"));
  const value = await api(routes[record.kind], { fresh: true });
  // 深链接加载较慢时，用户的新导航优先。旧响应不能把他拉回上一个页面。
  if (version !== navigationVersion) return;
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
              use_events:
                value.ai_review === "deepseek"
                  ? "ai"
                  : value.use_events
                    ? "yes"
                    : "no",
              ...value.params,
            }
          : {
              start: value.start,
              end: value.end,
              cash: (value.groups[0].initial_cash_fen / 100).toFixed(2),
              mode: value.research_ids?.length ? "replay" : "price",
              research_from: value.research_from || value.id,
              ai_review: Boolean(value.ai_review),
              ...value.params,
            };
  const navigation = go(resultViews[record.kind], values);
  const displayedVersion = navigationVersion;
  await navigation;
  if (displayedVersion !== navigationVersion) return;
  resultURL(record.kind, value);
  const target = document.querySelector(`[data-result-kind="${record.kind}"]`);
  if (target) {
    target.scrollIntoView({ block: "start", behavior: "smooth" });
    target.tabIndex = -1;
    target.focus({ preventScroll: true });
    target.classList.add("result-reveal");
    setTimeout(() => target.classList.remove("result-reveal"), 2000);
  }
  // 从历史记录或深链接读到同一结果，也视为已经查看；铃铛中的记录不删除。
  for (const job of jobs.values()) {
    if (
      (job.kind === record.kind ||
        (record.kind === "case" && job.kind === "case_rules")) &&
      jobResultId(job) === record.id
    ) {
      jobs.delete(job.id);
      notificationCenter?.acknowledge(job.id);
    }
  }
  saveJobs();
  jobBanner();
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
  if (kind === "research" || kind === "decision")
    url.searchParams.set("as_of", result.coverage_as_of || result.as_of);
  history.replaceState(null, "", url);
}
window.jevstock = { timings, state }; // Local diagnostics, no credentials or inference responses.

function toast(text, action) {
  const box = document.querySelector("#toast");
  box.textContent = text;
  if (action)
    box.append(
      button(t("查看结果 →", "Open result →"), action, "compact primary"),
    );
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(
    () => {
      box.hidden = true;
    },
    action ? 15000 : 4500,
  );
}
function localize() {
  const en = localStorage.getItem("jev-lang") === "en";
  document.documentElement.lang = en ? "en" : "zh-CN";
  document.title = t("JEVStock · 回购研究台", "JEVStock · Buyback Research");
  document.querySelectorAll("[data-zh]").forEach((element) => {
    element.textContent = en ? element.dataset.en : element.dataset.zh;
  });
  document.querySelector("#language-button").textContent = en ? "中文" : "EN";
  notificationCenter?.update();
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
function clearAccountSuggestion(key) {
  const id = `${key}:account`;
  const draft = state.drafts.get(id);
  if (draft?.decision_id) {
    for (const name of [
      "decision_id",
      "decision_symbol",
      "decision_dataset_key",
      "prepare_new",
      "on",
      "cash",
    ])
      delete draft[name];
  }
  const page = mounted.get(id);
  if (page) {
    page.abort.abort();
    page.root.remove();
    mounted.delete(id);
  }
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
    summary.replaceChildren(
      node(
        "strong",
        "scope-company",
        current.companies.map((c) => `${c.name} ${c.symbol}`).join(" / "),
      ),
      node(
        "span",
        "scope-dates",
        `${current.sessions[0]} — ${current.sessions.at(-1)}`,
      ),
      node(
        "span",
        "scope-count",
        `${current.announcement_count} ${t("份公告", "filings")}`,
      ),
    );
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
          ? `${row.companies.map((c) => c.name).join(" vs ")} · ${row.companies.length > 1 ? t("跨公司对照", "Cross-company control") : t("跨轮次对照", "Cross-round control")}`
          : row.companies.map((c) => c.name).join(" / ");
      const option = node(
        "option",
        "",
        `${text} (${row.sessions[0]} — ${row.sessions.at(-1)})`,
      );
      if (
        rows.some(
          (other) =>
            other.key !== row.key &&
            other.companies.map((c) => c.symbol).join(",") ===
              row.companies.map((c) => c.symbol).join(",") &&
            other.sessions[0] === row.sessions[0] &&
            other.sessions.at(-1) === row.sessions.at(-1),
        )
      )
        option.textContent += ` · ${Object.values(row.bar_counts).reduce((a, b) => a + b, 0)} ${t("条行情", "prices")} · ${row.key.slice(0, 6)}`;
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
      if (state.view === resultViews[kind] && !root.hidden)
        requestAnimationFrame(() => {
          const output = root.querySelector(`[data-result-kind="${kind}"]`);
          output?.scrollIntoView({ block: "start", behavior: "smooth" });
          output?.classList.add("result-reveal");
          setTimeout(() => output?.classList.remove("result-reveal"), 2000);
        });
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
      home: "home",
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
  navigationVersion += 1;
  pendingRestore = null;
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
    if (view !== "account")
      for (const name of ["account", "decision", "decision_symbol"])
        url.searchParams.delete(name);
    url.searchParams.set("view", view);
    url.searchParams.delete("run");
    url.searchParams.delete("kind");
    history.pushState(null, "", url);
  }
  state.view = view;
  if (view === "account" && values?.decision_id) {
    const url = new URL(location.href);
    url.searchParams.set("decision", values.decision_id);
    url.searchParams.set("decision_symbol", values.decision_symbol);
    if (values.account_id) url.searchParams.set("account", values.account_id);
    else url.searchParams.delete("account");
    history.replaceState(null, "", url);
  }
  document.body.classList.remove("menu-open");
  if (changed) {
    window.scrollTo(0, 0);
    document.querySelector("#content").focus({ preventScroll: true });
  }
  const started = performance.now();
  return render().then(() =>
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
    const loading = state.health.models_boot;
    const bootLabels = {
      checking_weights: t("校验本地权重", "Checking local weights"),
      importing_runtime: t("加载模型运行库", "Loading model libraries"),
      loading_checkpoint: t("加载 Laya 权重", "Loading Laya checkpoint"),
      starting_http: t("启动模型接口", "Starting model HTTP service"),
      failed: t(
        "加载失败，请查看启动终端",
        "Loading failed; inspect model terminal",
      ),
    };
    document.querySelector(".status-dot").classList.toggle("online", ready);
    document.querySelector("#service-label").textContent = ready
      ? t("模型服务已连接", "Models connected")
      : loading
        ? t("Laya 加载中", "Laya loading")
        : t("模型未就绪 · 可查看记录", "Models offline · Saved runs available");
    document.querySelector("#service-details").replaceChildren(
      table(
        [t("服务", "Service"), t("状态", "Status")],
        [
          [t("网页（8501）", "Web (8501)"), "HTML / CSS / JavaScript"],
          [t("业务 API（8000）", "Business API (8000)"), state.health.profile],
          [
            button(
              t("模型服务（8765）· 配置 ↓", "Models (8765) · Settings ↓"),
              () =>
                document
                  .querySelector("#model-settings")
                  .scrollIntoView({ block: "start", behavior: "smooth" }),
              "compact quiet",
            ),
            ready
              ? "Laya + Codex / DeepSeek / GPT Astra"
              : loading
                ? `${bootLabels[loading.stage] || loading.stage} · ${Math.max(0, Math.floor(Date.now() / 1000 - loading.started_at))}s`
                : t("未就绪", "Not ready"),
          ],
          [
            "Codex",
            `${state.health.models?.slow_model || "—"} / ${state.health.models?.slow_reasoning_effort || "—"}`,
          ],
          [
            t("深度核验", "Deep review"),
            state.health.models?.providers?.codex_deep?.thinking || "—",
          ],
          [
            "DeepSeek Flash",
            state.health.models?.providers?.deepseek?.available
              ? t("已配置，关闭长思考", "Configured, thinking disabled")
              : t("未配置密钥", "API key not configured"),
          ],
          [
            t("自动级联模型池", "Automatic cascade agent pool"),
            state.health.models?.providers?.auto?.available
              ? (state.health.models.providers.auto.priority || []).map(agentName).join(" → ") + t("（按配置选择，连通性需测试）", " (selected by configuration; test connectivity)")
              : state.health.models?.providers?.auto?.reason || t("未就绪", "Not ready"),
          ],
        ],
      ),
      button(t("刷新服务状态", "Refresh service status"), async () => {
        await health();
        toast(
          t(
            "服务状态已更新。下方测试按钮会实际向模型发送请求。",
            "Service status updated. Use the test buttons below to send real model requests.",
          ),
        );
      }),
    );
  } catch (error) {
    document.querySelector(".status-dot").classList.remove("online");
    document.querySelector("#service-label").textContent = t(
      "业务 API 未连接",
      "Business API offline",
    );
    document
      .querySelector("#service-details")
      .replaceChildren(notice(error.message, "error"));
  }
}
function saveJobs() {
  localStorage.setItem(
    "jev-active-jobs",
    JSON.stringify(
      [...jobs.values()]
        .filter((j, index, all) => !terminal(j) || index >= all.length - 5)
        .map((j) => j.id),
    ),
  );
}
function jobResultId(job) {
  // 决策中的 research_id 指向公告证据，不能拿它去读决策文件。
  return job.kind === "research"
    ? job.result?.research_id
    : job.kind === "backtest"
      ? job.result?.backtest_id
      : job.result?.id;
}
async function openJobResult(job) {
  const kind = {
    research: "research",
    decision: "decision",
    backtest: "backtest",
    case_rules: "case",
  }[job.kind];
  if (job.kind === "model_test") {
    document.querySelector("#service-dialog").showModal();
    await renderModelSettings(document.querySelector("#model-settings"), {
      api,
      post,
      runJob,
      toast,
      health,
    });
    window.dispatchEvent(new CustomEvent("jev-model-test", { detail: job }));
    jobs.delete(job.id);
    notificationCenter?.acknowledge(job.id);
    saveJobs();
    jobBanner();
    return;
  }
  if (!kind) {
    if (job.result?.key) state.key = job.result.key;
    await go("data");
  } else {
    await restoreResult({
      kind,
      id: jobResultId(job),
    });
  }
  jobs.delete(job.id);
  notificationCenter?.acknowledge(job.id);
  saveJobs();
  jobBanner();
}
async function cancelTask(job) {
  if (
    !window.confirm(
      t(
        "取消这个任务？已保存的结果会保留。",
        "Cancel this task? Saved results will remain.",
      ),
    )
  )
    return;
  try {
    jobs.set(job.id, await post(`/jobs/${job.id}/cancel`, {}));
    jobBanner();
  } catch (error) {
    toast(error.message);
  }
}
function jobBanner() {
  const box = document.querySelector("#job-banner");
  const sidebar = document.querySelector("#side-tasks");
  const active = [...jobs.values()].filter((j) => !terminal(j));
  sidebar.hidden = !active.length;
  sidebar.replaceChildren();
  for (const job of active.slice(0, 2)) {
    const mini = node("article", "side-task");
    mini.append(
      node(
        "strong",
        "",
        {
          research: t("公告核验", "Evidence review"),
          backtest: t("决策回测", "Backtest"),
          collection: t("资料采集", "Collection"),
          model_test: t("连接测试", "Connection test"),
          decision: t("AI 决策复核", "AI action review"),
        }[job.kind] || t("后台任务", "Background task"),
      ),
    );
    const progress = node("progress");
    if (job.total) {
      progress.max = job.total;
      progress.value = job.processed;
    }
    const current = job.model_activity?.current;
    mini.append(
      progress,
      node(
        "span",
        "meta",
        current
          ? `${current.agent_id || current.display_name ? agentName(current) : current.stage === "fast" ? "Laya" : agentName(current.provider || "codex")} · ${current.phase === "switching_agent" ? t("切换中 · ", "Switching · ") : ""}${Math.max(0, Math.floor(Date.now() / 1000 - current.started_at))}s`
          : job.status === "queued"
            ? t("排队中", "Queued")
            : t("正在处理", "Processing"),
      ),
    );
    const actions = node("div", "actions");
    actions.append(
      button(
        t("查看进度", "Progress"),
        () => {
          box.scrollIntoView({ block: "start", behavior: "smooth" });
        },
        "compact quiet",
      ),
    );
    const cancel = button(
      job.status === "cancelling"
        ? t("取消中…", "Cancelling…")
        : t("取消", "Cancel"),
      () => cancelTask(job),
      "compact quiet",
    );
    cancel.disabled = job.status === "cancelling";
    actions.append(cancel);
    mini.append(actions);
    sidebar.append(mini);
  }
  const focused = document.activeElement?.closest("#job-banner article");
  const focusId = focused?.dataset.jobId;
  const focusIndex = focused
    ? [...focused.querySelectorAll("button")].indexOf(document.activeElement)
    : -1;
  box.hidden = !jobs.size;
  box.replaceChildren();
  for (const job of jobs.values()) {
    const dataset = state.datasets.find(
      (d) => d.key === job.inputs?.dataset_key,
    );
    const card = taskCard(job, {
      name:
        dataset?.companies.map((c) => c.name).join(" / ") ||
        job.result?.companies?.map((c) => c.name).join(" / ") ||
        job.inputs?.symbols?.join(", ") ||
        t("后台任务", "Background task"),
      cancel: () => cancelTask(job),
      dismiss: () => {
        jobs.delete(job.id);
        notificationCenter?.acknowledge(job.id);
        jobBanner();
        saveJobs();
      },
      open: () => {
        openJobResult(job).catch((error) => toast(error.message));
      },
    });
    card.dataset.jobId = job.id;
    box.append(card);
  }
  if (focusIndex >= 0)
    box
      .querySelector(`[data-job-id="${focusId}"]`)
      ?.querySelectorAll("button")
      [focusIndex]?.focus({ preventScroll: true });
}
async function watchJob(id, restored = false) {
  if (watching.has(id)) return;
  watching.add(id);
  let job;
  let observedActive = false;
  try {
    while (true) {
      try {
        job = await api(`/jobs/${id}`, { fresh: true });
      } catch (error) {
        if (error.status === 404) throw error;
        const previous = jobs.get(id) || {
          id,
          kind: "research",
          status: "running",
          created_at: new Date().toISOString(),
        };
        jobs.set(id, { ...previous, offline: true });
        jobBanner();
        saveJobs();
        await new Promise((resolve) => setTimeout(resolve, 5000));
        continue;
      }
      jobs.set(id, job);
      jobBanner();
      saveJobs();
      if (terminal(job)) break;
      observedActive = true;
      await new Promise((resolve) =>
        setTimeout(resolve, document.hidden ? 5000 : 1500),
      );
    }
    notificationCenter.record(job);
    if (job.kind === "model_test") {
      window.dispatchEvent(new CustomEvent("jev-model-test", { detail: job }));
      if (!restored || observedActive)
        toast(
          job.status === "succeeded"
            ? t(
                `${job.inputs.provider} 连接测试通过`,
                `${job.inputs.provider} connection test passed`,
              )
            : job.error || t("连接测试失败", "Connection test failed"),
          () => openJobResult(job),
        );
      return;
    }
    // 刷新保留完成消息，但不把旧日期结果自动写回用户正在编辑的新表单。
    if (restored && !observedActive) return;
    if (job.status !== "succeeded") {
      toast(
        job.status === "cancelled"
          ? t("任务已取消。", "Task cancelled.")
          : job.error?.replace(/^[A-Za-z][\w.]*: /, "") ||
              t("任务中断，请查看消息。", "Task interrupted. Check messages."),
      );
      return;
    }
    const kind = {
      research: "research",
      decision: "decision",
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
          `${result.companies.map((c) => c.name).join(" / ")}：${result.data_status === "partial" ? "公告或行情有缺项，部分资料已保存" : "资料已保存"}，点击查看。`,
          `${result.companies.map((c) => c.name).join(" / ")}: ${result.data_status === "partial" ? "partial data saved with gaps" : "data saved"}. Open to inspect.`,
        ),
        () => openJobResult(job),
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
      const completedName =
        {
          research: t("公告核验", "Evidence review"),
          backtest: t("决策回测", "Decision backtest"),
          decision: t("AI 决策复核", "AI action review"),
          case: t("案例策略对照", "Case comparison"),
        }[kind] || t("后台任务", "Background task");
      toast(
        t(
          `${completedName}完成，结果已保存。`,
          `${completedName} completed; results saved.`,
        ),
        () => openJobResult(job),
      );
    }
    return result;
  } catch (error) {
    jobs.set(id, {
      ...(job || jobs.get(id)),
      status: "failed",
      stage: "failed",
      error: error.message,
    });
    toast(error.message);
  } finally {
    watching.delete(id);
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
  watchJob(job.id);
  toast(
    t(
      "任务已提交。可切换页面，完成后点顶部的“查看结果”。",
      "Task submitted. Keep working; use Open result when it completes.",
    ),
  );
  return job;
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
    navigationVersion += 1;
    pendingRestore = null;
    clearAccountSuggestion(state.key);
    clearAccountSuggestion(event.target.value);
    state.key = event.target.value;
    // A saved run/account belongs to its source dataset. Do not carry its deep link into another company.
    const url = new URL(location.href);
    url.searchParams.set("dataset", state.key);
    for (const name of ["run", "kind", "account", "decision", "decision_symbol"])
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
  renderModelSettings(document.querySelector("#model-settings"), {
    api,
    post,
    runJob,
    toast,
    health,
  });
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
  navigationVersion += 1;
  pendingRestore = null;
  const url = new URL(location.href);
  state.view =
    url.searchParams.get("view") in titles
      ? url.searchParams.get("view")
      : "home";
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
document.querySelectorAll(".nav-icon").forEach((icon) => {
  icon.replaceChildren(appIcon(icon.parentElement.dataset.view));
});
localize();
notificationCenter = createNotifications({
  api,
  open: openJobResult,
  history: () => go("history"),
  datasets: () => state.datasets,
});
theme();
render();
loadCatalog();
health();
setInterval(health, 30000);
try {
  for (const id of JSON.parse(localStorage.getItem("jev-active-jobs") || "[]"))
    watchJob(id, true).catch((error) => toast(error.message));
} catch {
  localStorage.removeItem("jev-active-jobs");
}
