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
      actionName(o.side),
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
      const cell = node("td");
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
export async function busy(control, operation, target) {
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
    control.disabled = false;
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
  }
  function close() {
    calendar.hidden = true;
    trigger.setAttribute("aria-expanded", "false");
  }
  trigger.addEventListener("click", () => {
    if (!calendar.hidden) return close();
    render();
    calendar.hidden = false;
    trigger.setAttribute("aria-expanded", "true");
    calendar.querySelector(".selected")?.focus();
  });
  wrapper.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      close();
      trigger.focus();
    }
  });
  wrapper.addEventListener("focusout", (event) => {
    if (!wrapper.contains(event.relatedTarget)) close();
  });
  wrapper.append(labelNode, hidden, trigger, calendar);
  return wrapper;
}

export function parameterFields(defaults, draft = {}) {
  const box = node("div", "grid");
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
  for (const [key, value] of Object.entries(defaults)) {
    if (!(key in names)) continue;
    box.append(
      input(t(...names[key]), key, draft[key] ?? value, {
        type: "number",
        step: Number.isInteger(value) ? "1" : "0.0005",
        min: "0",
        required: true,
      }),
    );
  }
  return details(t("策略与风险参数", "Strategy and risk parameters"), box);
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
