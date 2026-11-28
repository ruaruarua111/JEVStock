export const t = (zh, en) =>
  localStorage.getItem("jev-lang") === "en" ? en : zh;
export function node(tag, className = "", text) {
  const element = document.createElement(tag);
  element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}
export const money = (value) =>
  Number(value / 100).toLocaleString(t("zh-CN", "en-US"), {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
export const pct = (value) => `${(value * 100).toFixed(3)}%`;
export function agentName(value) {
  if (value?.display_name) return value.display_name;
  const id = typeof value === "string" ? value : value?.agent_id || value?.provider;
  return (
    {
      laya: "Laya",
      deepseek: "DeepSeek Flash",
      gpt_astra: "GPT Astra max",
      codex: "Codex",
      codex_deep: "Codex high",
      auto: t("自动级联", "Automatic cascade"),
    }[id] || id || t("尚未选择", "Not selected")
  );
}
export function researchServiceName(result, includeModel = false) {
  if (result.profile === "fixture")
    return t("Fixture 测试判定器", "Fixture test oracle");
  if (result.mode === "fast")
    return t("Laya（仅本地初判）", "Laya (local initial judgment only)");
  const route = result.agent_route;
  if (!route) return agentName(result.model_provider || "codex");
  if (route.attempt_count === 0)
    return t("未调用核验池", "Reviewer pool not called");
  if (route.successful_calls === 0)
    return t("未取得有效核验结果", "No accepted verification result");
  const describe = (id) => {
    const agent = route.agents?.[id];
    return [
      agentName(agent || id),
      ...(includeModel ? [agent?.model, agent?.reasoning_effort] : []),
    ].filter(Boolean).join(" · ");
  };
  // The selected resource may be an unused fallback. Prefer adopted answers.
  const accepted = new Set([
    ...Object.entries(route.completed_by_agent || {})
      .filter(([, count]) => count > 0)
      .map(([agent]) => agent),
    ...(route.attempts || [])
      .filter((attempt) => attempt.accepted)
      .map((attempt) => attempt.agent_id),
  ]);
  return accepted.size
    ? [...accepted].map(describe).join(" / ")
    : describe(route.selected_agent);
}
export function researchCapabilityNotice(dataset) {
  const capability = dataset.research_capability;
  if (!capability || capability.status === "ready") return null;
  const box = notice(
    capability.status === "unavailable"
      ? t(
          "当前没有可参与模型研究的完整公告，请先补齐资料。",
          "No complete filings are eligible for model research. Complete the data first.",
        )
      : t(
          "部分公告不能参与模型研究；当它们在所选截至日前可见时，研究覆盖会不完整。原文及已有报告仍可查看。",
          "Some filings are ineligible for model research. Coverage is incomplete when they are visible at the selected cutoff. Original text and saved reports remain available.",
        ),
    "warning",
  );
  const list = node("ul");
  for (const document of capability.excluded_documents) {
    const reason =
      document.reason === "too_long"
        ? t(
            `全文 ${document.characters} 字，超过 ${capability.max_document_chars} 字上限，需核验分段后重新导入`,
            `Full text has ${document.characters} characters, exceeding the ${capability.max_document_chars}-character limit. Review and split it before reimporting`,
          )
        : document.reason === "empty"
          ? t(
              "正文为空，需补齐可读取的原文",
              "Text is empty; provide readable original text",
            )
          : t(
              "正文提取不完整，需重新核对原件",
              "Extraction is incomplete; review the original file",
            );
    list.append(
      node("li", "", `${document.title || document.id} (${document.id})：${reason}`),
    );
  }
  box.append(list);
  return box;
}
export function feeSummary(order) {
  if (!order.fee_json) return "—";
  let values;
  try {
    values =
      typeof order.fee_json === "string"
        ? JSON.parse(order.fee_json)
        : order.fee_json;
  } catch {
    return t("见原始回执", "See original receipt");
  }
  const names = {
    commission: t("佣金", "Commission"),
    stamp: t("印花税", "Stamp duty"),
    transfer: t("过户费", "Transfer fee"),
  };
  return Object.entries(values)
    .map(([key, value]) => `${names[key] || key} ${money(value)}`)
    .join(" · ");
}
export function executionTable(orders) {
  return table(
    [
      t("下单日", "Order date"),
      t("成交日", "Fill date"),
      t("证券", "Symbol"),
      t("方向", "Side"),
      t("股数", "Shares"),
      t("限价（元）", "Limit (CNY)"),
      t("成交价（元）", "Fill (CNY)"),
      t("费用明细（元）", "Fees (CNY)"),
      t("状态", "Status"),
    ],
    orders.map((o) => [
      o.submitted_on,
      o.filled_on,
      o.symbol,
      badge(actionName(o.side), o.side === "buy" ? "buy" : "sell"),
      o.qty,
      money(o.limit_price),
      o.fill_price == null ? null : money(o.fill_price),
      feeSummary(o),
      badge(
        stateName(o.state),
        o.state === "filled" ? "good" : o.state === "open" ? "warn" : "",
      ),
    ]),
  );
}
export const profit = (value) =>
  node(
    "span",
    value > 0 ? "up" : value < 0 ? "down" : "",
    `${value > 0 ? "+" : ""}${money(value)}`,
  );
export function button(text, action, className = "") {
  const element = node("button", className, text);
  element.type = "button";
  if (action) element.addEventListener("click", action);
  return element;
}
export function notice(text, type = "") {
  const element = node("div", `notice ${type}`, text);
  element.setAttribute("role", type === "error" ? "alert" : "status");
  return element;
}
export function badge(text, type = "") {
  return node("span", `badge ${type}`, text);
}
export function panel(title) {
  const element = node("div", "panel");
  if (title) element.append(node("h2", "", title));
  return element;
}
export function heading(root, title, description) {
  root.append(node("h1", "", title), node("p", "lead", description));
}
export function field(label, control) {
  const wrapper = node("div", "field");
  const id = `field-${crypto.randomUUID()}`;
  const labelNode = node("label", "", label);
  labelNode.htmlFor = id;
  control.id = id;
  wrapper.append(labelNode, control);
  return wrapper;
}
export function input(label, name, value = "", options = {}) {
  const control = node("input");
  Object.assign(control, {
    name,
    value,
    type: "text",
    autocomplete: "off",
    ...options,
  });
  return field(label, control);
}
export function cashInput(label, name, value = "100000.00") {
  const wrapper = input(label, name, value, {
    type: "number",
    min: "0.01",
    step: "0.01",
    required: true,
  });
  const control = wrapper.querySelector("input"),
    shortcuts = node("div", "cash-shortcuts");
  for (const [amount, label] of [
    [10000, t("1 万", "10k")],
    [100000, t("10 万", "100k")],
    [1000000, t("100 万", "1m")],
  ]) {
    const pick = button(
      `¥ ${label}`,
      () => {
        if (control.disabled) return;
        control.value = amount.toFixed(2);
        control.dispatchEvent(new Event("change", { bubbles: true }));
      },
      "compact",
    );
    shortcuts.append(pick);
  }
  wrapper.append(shortcuts);
  return wrapper;
}
export function select(label, name, rows, value, onChange) {
  const control = node("select");
  control.name = name;
  for (const item of rows) {
    const [key, text] = Array.isArray(item) ? item : [item, item];
    const option = node("option", "", text);
    option.value = key;
    control.append(option);
  }
  if (value !== undefined) control.value = value;
  if (onChange)
    control.addEventListener("change", () => onChange(control.value));
  return field(label, control);
}
export function checkbox(label, name, value) {
  const wrapper = node("label", "check");
  const control = node("input");
  Object.assign(control, { type: "checkbox", name, checked: value });
  wrapper.append(control, node("span", "", label));
  return wrapper;
}
export function watchForm(form, draft) {
  form.addEventListener("change", (event) => {
    const c = event.target;
    if (c.name && c.type !== "file")
      draft[c.name] = c.type === "checkbox" ? c.checked : c.value;
  });
}
export function table(headers, rows) {
  const wrapper = node("div", "table-wrap");
  const element = node("table");
  const head = node("thead");
  const hr = node("tr");
  for (const value of headers) hr.append(node("th", "", value));
  head.append(hr);
  const body = node("tbody");
  for (const values of rows) {
    const tr = node("tr");
    for (const value of values) {
      const cell = node("td", typeof value === "number" ? "numeric" : "");
      if (value instanceof Node) cell.append(value);
      else
        cell.textContent = value === null || value === undefined ? "—" : value;
      tr.append(cell);
    }
    body.append(tr);
  }
  element.append(head, body);
  wrapper.append(element);
  if (!rows.length)
    wrapper.append(
      node("p", "empty", t("暂无符合条件的记录", "No matching records")),
    );
  return wrapper;
}
export function metrics(values) {
  const wrapper = node("div", "metrics");
  for (const [label, value, color] of values) {
    const item = node("div", "metric");
    item.append(node("label", "", label), node("strong", color || "", value));
    wrapper.append(item);
  }
  return wrapper;
}
export function coverageRing(value, total) {
  const box = node("div", "coverage-ring");
  const ratio = total ? Math.min(1, Math.max(0, value / total)) : 0;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 80 80");
  svg.setAttribute("aria-hidden", "true");
  for (const [color, dash] of [
    ["var(--line)", null],
    ["var(--accent)", `${ratio * 201.062} 201.062`],
  ]) {
    const circle = document.createElementNS(svg.namespaceURI, "circle");
    for (const [key, val] of Object.entries({
      cx: 40,
      cy: 40,
      r: 32,
      fill: "none",
      stroke: color,
      "stroke-width": 4,
      transform: "rotate(-90 40 40)",
    }))
      circle.setAttribute(key, val);
    if (dash) circle.setAttribute("stroke-dasharray", dash);
    svg.append(circle);
  }
  const center = node("div", "coverage-value");
  center.append(
    node("strong", "", `${Math.round(ratio * 100)}%`),
    node("small", "", t("已核验", "Reviewed")),
  );
  box.append(svg, center);
  box.setAttribute(
    "aria-label",
    t(
      `可模拟交易日 ${value}/${total}`,
      `Eligible trading sessions ${value}/${total}`,
    ),
  );
  return box;
}
export function details(title, content, open = false) {
  const element = node("details");
  element.open = open;
  element.append(node("summary", "", title), content);
  return element;
}
export const jsonView = (data) =>
  node("pre", "", JSON.stringify(data, null, 2));
export function download(name, data, type = "application/json") {
  const link = node("a");
  link.download = name;
  link.href = URL.createObjectURL(
    new Blob(
      [typeof data === "string" ? data : JSON.stringify(data, null, 2)],
      { type },
    ),
  );
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
export function empty(root, title, description, action) {
  const box = node("div", "empty");
  box.append(node("h3", "", title), node("p", "", description));
  if (action) box.append(action);
  root.append(box);
}
export async function busy(control, operation, target, available = () => true) {
  control.disabled = true;
  const original = control.textContent;
  control.replaceChildren(
    node("span", "spinner"),
    node("span", "", t("处理中…", "Working…")),
  );
  try {
    return await operation();
  } catch (error) {
    target.querySelector(":scope > .notice.error")?.remove();
    target.prepend(notice(error.message, "error"));
  } finally {
    control.textContent = original;
    control.disabled = !available();
  }
}

// Allowed dates come from the API. Calendar dates without evidence or rules stay visible but disabled.
export function datePicker(label, name, dates, value, reasons = {}) {
  const allowed = new Set(dates);
  const wrapper = node("div", "field date-field");
  const labelNode = node("span", "field-label", label);
  const hidden = node("input");
  Object.assign(hidden, {
    type: "hidden",
    name,
    value: allowed.has(value) ? value : dates.at(-1) || "",
  });
  const trigger = button(
    hidden.value || t("暂无可用日期", "No available dates"),
  );
  trigger.className = "date-trigger";
  trigger.setAttribute("aria-label", label);
  trigger.setAttribute("aria-haspopup", "dialog");
  trigger.setAttribute("aria-expanded", "false");
  trigger.disabled = !dates.length;
  const calendar = node("div", "calendar");
  calendar.setAttribute("role", "dialog");
  calendar.setAttribute("aria-label", label);
  calendar.hidden = true;
  const floating = typeof calendar.showPopover === "function";
  if (floating) calendar.setAttribute("popover", "manual");
  let month = hidden.value.slice(0, 7);
  function render() {
    calendar.replaceChildren();
    const current = new Date(`${month}-01T12:00:00Z`);
    const header = node("div", "calendar-head");
    const change = (offset) => {
      current.setUTCMonth(current.getUTCMonth() + offset);
      month = current.toISOString().slice(0, 7);
      render();
    };
    const prev = button("‹", () => change(-1), "icon-button");
    prev.setAttribute("aria-label", t("上个月", "Previous month"));
    prev.disabled = month <= dates[0].slice(0, 7);
    const next = button("›", () => change(1), "icon-button");
    next.setAttribute("aria-label", t("下个月", "Next month"));
    next.disabled = month >= dates.at(-1).slice(0, 7);
    header.append(prev, node("strong", "", month), next);
    const grid = node("div", "calendar-grid");
    for (const text of t("一 二 三 四 五 六 日", "M T W T F S S").split(" "))
      grid.append(node("span", "calendar-weekday", text));
    const offset = (current.getUTCDay() + 6) % 7;
    for (let i = 0; i < offset; i++) grid.append(node("span"));
    const count = new Date(
      current.getUTCFullYear(),
      current.getUTCMonth() + 1,
      0,
    ).getDate();
    for (let n = 1; n <= count; n++) {
      const day = `${month}-${String(n).padStart(2, "0")}`;
      const b = button(
        String(n),
        () => {
          hidden.value = day;
          trigger.textContent = `${day}  ▾`;
          hidden.dispatchEvent(new Event("change", { bubbles: true }));
          close();
        },
        day === hidden.value ? "selected" : "",
      );
      b.disabled = !allowed.has(day);
      b.setAttribute("aria-label", day);
      b.title = allowed.has(day)
        ? day
        : (
            reasons[day] || [
              t(
                "非可用交易日或缺少所需数据",
                "Unavailable session or required data missing",
              ),
            ]
          ).join("；");
      grid.append(b);
    }
    calendar.append(
      header,
      grid,
      node(
        "p",
        "hint",
        t(
          "彩色日期可选，灰色日期不可选。",
          "Enabled dates are selectable; gray dates are unavailable.",
        ),
      ),
    );
    if (!calendar.hidden)
      calendar
        .querySelector(".selected, button:not(:disabled)")
        ?.focus({ preventScroll: true });
  }
  function close() {
    if (floating && calendar.matches(":popover-open")) calendar.hidePopover();
    calendar.hidden = true;
    trigger.setAttribute("aria-expanded", "false");
    window.removeEventListener("resize", positionCalendar);
    window.removeEventListener("scroll", scrollOutside, true);
  }
  function scrollOutside(event) {
    if (!calendar.contains(event.target)) positionCalendar();
  }
  function positionCalendar() {
    if (!floating || calendar.hidden) return;
    const anchor = trigger.getBoundingClientRect(),
      size = calendar.getBoundingClientRect();
    calendar.style.left = `${Math.max(12, Math.min(anchor.left, innerWidth - size.width - 12))}px`;
    calendar.style.top = `${Math.max(12, anchor.bottom + size.height + 8 < innerHeight ? anchor.bottom + 6 : anchor.top - size.height - 6)}px`;
  }
  trigger.addEventListener("click", () => {
    if (!calendar.hidden) return close();
    render();
    calendar.hidden = false;
    if (floating) {
      calendar.showPopover();
      positionCalendar();
    }
    trigger.setAttribute("aria-expanded", "true");
    calendar.querySelector(".selected")?.focus({ preventScroll: true });
    window.addEventListener("resize", positionCalendar);
    window.addEventListener("scroll", scrollOutside, true);
  });
  wrapper.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      close();
      trigger.focus();
    }
  });
  wrapper.addEventListener("focusout", (event) => {
    // 月份切换会重建日期按钮；等新焦点落下后再判断，不能当成点击到了外部。
    if (wrapper.contains(event.relatedTarget)) return;
    requestAnimationFrame(() => {
      if (!wrapper.contains(document.activeElement)) close();
    });
  });
  wrapper.append(labelNode, hidden, trigger, calendar);
  return wrapper;
}

// PDF 的换行多是版面折行；仅整理阅读排版，原始正文仍由资料接口保留。
export function documentView(text) {
  const article = node("article", "document document-prose");
  let paragraph = "";
  function flush() {
    if (paragraph) article.append(node("p", "", paragraph));
    paragraph = "";
  }
  for (const raw of String(text || "").split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) {
      flush();
      continue;
    }
    if (
      /^(证券代码|证券简称|公告编号|[一二三四五六七八九十]+[、．.]|[（(][一二三四五六七八九十0-9]+[）)]|特此公告)/.test(
        line,
      )
    ) {
      flush();
      article.append(
        node(
          "p",
          line.startsWith("证券") || line.startsWith("公告编号")
            ? "document-reference"
            : "document-section",
          line,
        ),
      );
    } else {
      paragraph +=
        (/[A-Za-z0-9]$/.test(paragraph) && /^[A-Za-z0-9]/.test(line)
          ? " "
          : "") + line;
    }
  }
  flush();
  return article;
}

export function parameterFields(defaults, draft = {}) {
  const box = node("section", "parameters");
  const top = node("div", "section-heading");
  top.append(node("h3", "", t("仓位与风险", "Position and risk")));
  const basic = node("div", "grid three");
  const names = {
    trend_window: ["均线交易日数", "Moving average sessions"],
    volatility_window: ["波动估计日数", "Volatility returns"],
    max_event_age: ["事件有效交易日", "Event age limit"],
    daily_risk_budget: [
      "日波动风险预算（比例）",
      "Daily volatility budget (ratio)",
    ],
    max_position: ["单证券仓位上限（比例）", "Per-symbol cap (ratio)"],
    max_exposure: ["总仓位上限（比例）", "Total exposure cap (ratio)"],
    stop_loss: ["止损比例", "Stop loss fraction"],
  };
  const visible = new Set(["daily_risk_budget", "max_position", "stop_loss"]);
  const percents = new Set([
    "daily_risk_budget",
    "max_position",
    "max_exposure",
    "stop_loss",
  ]);
  const controls = new Map();
  const percentageNames = {
    daily_risk_budget: t("日波动预算（%）", "Daily volatility budget (%)"),
    max_position: t("单证券仓位上限（%）", "Per-symbol cap (%)"),
    max_exposure: t("总仓位上限（%）", "Total exposure cap (%)"),
    stop_loss: t("止损幅度（%）", "Stop loss (%)"),
  };
  function editField(key, value, onChange) {
    const percent = percents.has(key);
    const wrapper = input(
      percent ? percentageNames[key] : t(...names[key]),
      "",
      percent ? +(value * 100).toFixed(4) : value,
      {
        type: "number",
        required: true,
        step: percent ? "0.05" : "1",
        min: percent ? "0.05" : key === "max_event_age" ? "1" : "2",
        max: percent
          ? key === "daily_risk_budget"
            ? "10"
            : key === "stop_loss"
              ? "99.95"
              : "100"
          : key === "max_event_age"
            ? "500"
            : "250",
      },
    );
    wrapper
      .querySelector("input")
      .addEventListener("change", (e) =>
        onChange(Number(e.target.value) / (percent ? 100 : 1)),
      );
    wrapper.append(
      node(
        "span",
        "hint parameter-default",
        t(
          `默认 ${percent ? +(defaults[key] * 100).toFixed(4) + "%" : defaults[key] + " 日"}`,
          `Default ${percent ? +(defaults[key] * 100).toFixed(4) + "%" : defaults[key] + " sessions"}`,
        ),
      ),
    );
    return wrapper;
  }
  for (const [key, value] of Object.entries(defaults)) {
    if (!(key in names)) continue;
    const hidden = node("input");
    Object.assign(hidden, {
      type: "hidden",
      name: key,
      value: draft[key] ?? value,
    });
    controls.set(key, hidden);
    box.append(hidden);
    if (visible.has(key))
      basic.append(
        editField(key, Number(hidden.value), (next) => {
          hidden.value = next;
          hidden.dispatchEvent(new Event("change", { bubbles: true }));
        }),
      );
  }
  const modal = node("dialog", "parameter-dialog");
  const header = node("div", "dialog-heading");
  header.append(
    node("h2", "", t("高级策略参数", "Advanced strategy settings")),
    button("×", () => modal.close(), "icon-button"),
  );
  const editors = node("div", "grid"),
    footer = node("div", "actions");
  modal.addEventListener("close", () => editors.replaceChildren());
  let pending = {};
  footer.append(
    button(t("取消", "Cancel"), () => modal.close()),
    button(
      t("应用设置", "Apply settings"),
      () => {
        if (
          ![...editors.querySelectorAll("input")].every((c) =>
            c.reportValidity(),
          )
        )
          return;
        for (const [key, value] of Object.entries(pending)) {
          controls.get(key).value = value;
          controls
            .get(key)
            .dispatchEvent(new Event("change", { bubbles: true }));
        }
        updateSummary();
        modal.close();
      },
      "primary",
    ),
  );
  modal.append(header, editors, footer);
  top.append(
    button(
      t("⚙ 高级设置", "⚙ Advanced"),
      () => {
        pending = {};
        editors.replaceChildren();
        for (const [key, control] of controls)
          if (!visible.has(key)) {
            pending[key] = Number(control.value);
            editors.append(
              editField(key, pending[key], (next) => {
                pending[key] = next;
              }),
            );
          }
        modal.showModal();
      },
      "compact",
    ),
  );
  const summary = node("p", "hint");
  function updateSummary() {
    summary.textContent = t(
      `均线 ${controls.get("trend_window").value} 日 · 波动 ${controls.get("volatility_window").value} 日 · 事件有效 ${controls.get("max_event_age").value} 日 · 总仓位 ≤ ${+(Number(controls.get("max_exposure").value) * 100).toFixed(2)}%`,
      `MA ${controls.get("trend_window").value} sessions · Volatility ${controls.get("volatility_window").value} returns · Event age ${controls.get("max_event_age").value} sessions · Total exposure ≤ ${+(Number(controls.get("max_exposure").value) * 100).toFixed(2)}%`,
    );
  }
  updateSummary();
  box.prepend(top, basic);
  box.append(summary, modal);
  return box;
}
export function formParams(form, defaults) {
  const data = new FormData(form);
  return Object.fromEntries(
    Object.entries(defaults).map(([key, value]) => [
      key,
      data.has(key) ? Number(data.get(key)) : value,
    ]),
  );
}
export const actionName = (value) =>
  ({
    buy: t("买入", "Buy"),
    sell: t("卖出", "Sell"),
    hold: t("持有", "Hold"),
    skip: t("跳过", "Skip"),
  })[value] || value;
export const stateName = (value) =>
  ({
    active: t("实施中", "In progress"),
    进行中: t("进行中", "In progress"),
    已完成: t("已完成", "Completed"),
    已终止: t("已终止", "Terminated"),
    completed: t("已完成", "Completed"),
    terminated: t("已终止", "Terminated"),
    review: t("待核验", "Needs review"),
    partial: t("证据未齐", "Partial"),
    failed: t("失败", "Failed"),
    open: t("待撮合", "Open"),
    filled: t("已成交", "Filled"),
    cancelled: t("已撤单", "Cancelled"),
    expired: t("未成交过期", "Expired"),
    succeeded: t("成功", "Succeeded"),
    queued: t("排队中", "Queued"),
    running: t("处理中", "Running"),
    interrupted: t("已中断", "Interrupted"),
  })[value] || value;
