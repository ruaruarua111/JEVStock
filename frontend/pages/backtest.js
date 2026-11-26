import { lineChart } from "../charts.js";
import {
  t,
  node,
  panel,
  heading,
  notice,
  table,
  badge,
  metrics,
  input,
  cashInput,
  select,
  checkbox,
  datePicker,
  button,
  busy,
  details,
  jsonView,
  download,
  watchForm,
  parameterFields,
  formParams,
  actionName,
  money,
  profit,
  pct,
  empty,
  executionTable,
} from "../ui.js";

const names = () => ({
  ai_events: t("公告＋行情＋AI 复核", "Events + prices + AI review"),
  events: t("公告＋行情", "Events + prices"),
  price: t("仅价格规则", "Price rules"),
  buy_hold: t("买入持有", "Buy and hold"),
  cash: t("现金", "Cash"),
});
function resultView(ctx, result, target) {
  target.replaceChildren(
    node("h2", "", t("历史验证结果", "Historical test result")),
    node(
      "p",
      "meta",
      `${result.start} — ${result.end} · ${result.id.slice(0, 10)}`,
    ),
  );
  target.append(
    notice(
      result.event_research === "frozen_reports"
        ? t(
            `沿用已核验报告，新增模型调用 ${result.new_model_calls} 次。`,
            `Verified research replay: ${result.new_model_calls} new model calls.`,
          )
        : t(
            `本次新模型调用 ${result.new_model_calls ?? "见研究记录"} 次。`,
            `New model calls: ${result.new_model_calls ?? "see research records"}.`,
          ),
    ),
  );
  target.append(
    table(
      [
        t("策略", "Strategy"),
        t("收益（元）", "PnL (CNY)"),
        t("收益率", "Return"),
        t("最大回撤", "Max drawdown"),
        t("费用（元）", "Fees (CNY)"),
        t("成交笔数", "Fills"),
      ],
      result.groups.map((g) => [
        names()[g.group],
        profit(g.pnl_fen),
        node(
          "span",
          g.return > 0 ? "up" : g.return < 0 ? "down" : "",
          `${g.return > 0 ? "+" : ""}${pct(g.return)}`,
        ),
        pct(g.max_drawdown),
        money(g.fees_fen),
        g.filled_orders,
      ]),
    ),
  );
  if (result.ai_review)
    target.append(
      notice(
        t(
          `独立 AI 组新增 ${result.ai_review_calls?.length || 0} 次入场复核，与相同参数的公告规则组比较。AI 只能推迟买入，不改风险退出或下单数量。`,
          `The independent AI group made ${result.ai_review_calls?.length || 0} entry reviews against the same event rules. AI can defer a buy; it cannot change sizing or risk exits.`,
        ),
      ),
    );
  const equity = [],
    drawdowns = [];
  for (const group of result.groups) {
    let peak = group.initial_cash_fen;
    const fillDays = new Set(
      group.orders.filter((o) => o.state === "filled").map((o) => o.filled_on),
    );
    equity.push({
      name: names()[group.group],
      points: group.equity_history.map((p) => ({
        day: p.day,
        value: p.total / 100,
        fill: fillDays.has(p.day),
      })),
    });
    drawdowns.push({
      name: names()[group.group],
      points: group.equity_history.map((p) => {
        peak = Math.max(peak, p.total);
        return { day: p.day, value: (p.total / peak - 1) * 100 };
      }),
    });
  }
  const chart = lineChart(equity, t("账户权益", "Account equity"));
  target.append(
    chart,
    lineChart(drawdowns, t("回撤", "Drawdown"), "%", { max: 0 }),
    node(
      "p",
      "hint",
      t(
        "实心点为实际成交日。期末持仓按收盘价估值，未强制平仓；A 股收益采用红涨绿跌，图线颜色仅区分策略。",
        "Filled dots mark execution days. Open positions are valued at the final close; no forced liquidation. Line colors identify strategies.",
      ),
    ),
  );
  const diff = table(
    [
      t("日期", "Date"),
      t("证券", "Symbol"),
      t("公告组动作", "Event action"),
      t("价格组动作", "Price action"),
      t("公告股数", "Event shares"),
      t("价格股数", "Price shares"),
      t("原因", "Reason"),
    ],
    result.differences.map((r) => [
      r.day,
      r.symbol,
      badge(
        actionName(r.event_action),
        r.event_action === "buy"
          ? "buy"
          : r.event_action === "sell"
            ? "sell"
            : "",
      ),
      badge(
        actionName(r.price_action),
        r.price_action === "buy"
          ? "buy"
          : r.price_action === "sell"
            ? "sell"
            : "",
      ),
      r.event_quantity,
      r.price_quantity,
      r.reasons.join("；"),
    ]),
  );
  diff.classList.add("differences-table");
  target.append(
    details(
      t(
        `公告改变了哪些决定（${result.differences.length} 条）`,
        `Decisions changed by events (${result.differences.length})`,
      ),
      diff,
      true,
    ),
  );
  if (result.ai_review)
    target.append(
      details(
        t(
          `AI 复核改变了哪些动作（${result.ai_differences?.length || 0} 条）`,
          `Actions changed by AI review (${result.ai_differences?.length || 0})`,
        ),
        table(
          [
            t("日期", "Date"),
            t("证券", "Symbol"),
            t("AI 组动作／股数", "AI action / shares"),
            t("规则组动作／股数", "Rule action / shares"),
            t("依据", "Reason"),
          ],
          (result.ai_differences || []).map((r) => [
            r.day,
            r.symbol,
            `${actionName(r.ai_action)} / ${r.ai_quantity}`,
            `${actionName(r.rule_action)} / ${r.rule_quantity}`,
            r.review?.reason || r.reasons.join("；"),
          ]),
        ),
        true,
      ),
    );
  const ledgers = node("section", "strategy-ledgers"),
    groupTabs = node("div", "result-tabs"),
    groupPanes = node("div");
  groupTabs.setAttribute("role", "tablist");
  groupTabs.setAttribute(
    "aria-label",
    t(
      "选择策略查看逐日决定和成交",
      "Choose a strategy to inspect decisions and fills",
    ),
  );
  ledgers.append(
    node("h3", "", t("逐日决定与成交", "Daily decisions and fills")),
    groupTabs,
    groupPanes,
  );
  target.append(ledgers);
  for (const [index, g] of result.groups.entries()) {
    const content = node("div");
    content.id = `strategy-${result.id}-${g.group}`;
    content.setAttribute("role", "tabpanel");
    content.hidden = index !== 0;
    const tab = button(names()[g.group], () => {
      groupTabs
        .querySelectorAll("button")
        .forEach((b) => b.setAttribute("aria-selected", String(b === tab)));
      [...groupPanes.children].forEach((p) => (p.hidden = p !== content));
    });
    tab.id = `tab-${content.id}`;
    tab.setAttribute("role", "tab");
    tab.setAttribute("aria-controls", content.id);
    tab.setAttribute("aria-selected", String(index === 0));
    content.setAttribute("aria-labelledby", tab.id);
    groupTabs.append(tab);
    content.append(
      table(
        [
          t("日期", "Date"),
          t("证券", "Symbol"),
          t("动作", "Action"),
          t("股数", "Shares"),
          t("依据", "Reason"),
        ],
        g.decisions.map((r) => [
          r.as_of,
          r.symbol,
          badge(
            actionName(r.action),
            r.action === "buy" ? "buy" : r.action === "sell" ? "sell" : "",
          ),
          r.quantity,
          r.reasons.join("；"),
        ]),
      ),
    );
    content.append(
      node("h3", "", t("期末持仓", "Open positions")),
      table(
        [
          t("证券", "Symbol"),
          t("持仓股数", "Held shares"),
          t("可卖股数", "Sellable shares"),
          t("市值（元）", "Market value (CNY)"),
        ],
        g.open_positions.map((p) => [
          p.symbol,
          p.qty,
          p.available,
          money(p.market_value),
        ]),
      ),
      node("h3", "", t("订单与费用", "Orders and fees")),
      executionTable(g.orders),
    );
    groupPanes.append(content);
  }
  groupTabs.addEventListener("keydown", (event) => {
    const buttons = [...groupTabs.querySelectorAll("button")],
      index = buttons.indexOf(document.activeElement);
    if (index < 0 || !["ArrowLeft", "ArrowRight"].includes(event.key)) return;
    event.preventDefault();
    const next =
      buttons[
        (index + (event.key === "ArrowRight" ? 1 : buttons.length - 1)) %
          buttons.length
      ];
    next.click();
    next.focus();
  });
  target.append(
    details(
      t("本次参数与研究来源", "Saved parameters and research provenance"),
      jsonView({
        params: result.params,
        research_from: result.research_from,
        research_provider: result.reuse_contract?.research_provider,
        research_inference: result.reuse_contract?.research_inference,
        research_sources: result.research_sources,
        new_model_calls: result.new_model_calls,
        elapsed_ms: result.elapsed_ms,
        ai_review_calls: result.ai_review_calls,
      }),
    ),
    button(t("导出完整实验 JSON", "Export full experiment JSON"), () =>
      download(`backtest-${result.id}.json`, result),
    ),
    button(t("导出权益矢量图 SVG", "Export equity SVG"), () =>
      download(
        `equity-${result.id}.svg`,
        chart.querySelector("svg").outerHTML,
        "image/svg+xml",
      ),
    ),
  );
}
export async function render(ctx) {
  const { root, dataset: d, draft } = ctx;
  heading(
    root,
    t("比较决策的历史表现", "Compare historical decision outcomes"),
    t(
      "看加入公告后，动作、数量、成本和权益发生了哪些变化。先做快速回放，再决定是否研究新的公告。",
      "Inspect how evidence changes actions, quantities, costs and equity. Replay verified evidence before running new model checks.",
    ),
  );
  const form = panel();
  const controls = node("form", "backtest-form");
  root.append(form);
  if (d.account_days.length < 2) {
    form.append(
      notice(
        t(
          "当前资料不足以进行模拟交易：需要至少两个规则与行情均已核验的交易日。请在资料库查看缺项；公告研究仍可使用。",
          "Trading requires at least two reviewed sessions. Check missing data in the library; announcement research can still be used.",
        ),
        "warning",
      ),
      button(t("查看资料缺项", "Inspect data gaps"), () => ctx.go("data")),
    );
    return;
  }
  const health = await ctx.api("/configuration");
  const records = (
    await ctx.api(`/records?dataset_key=${d.key}`)
  ).records.filter(
    (r) =>
      r.kind === "backtest" && r.has_event_research && r.status === "completed",
  );
  draft.start ||=
    d.account_days[
      Math.min(
        Math.max(
          health.strategy.trend_window - 1,
          health.strategy.volatility_window,
        ),
        d.account_days.length - 2,
      )
    ];
  draft.end ||= d.account_days.at(-1);
  const row = node("div", "grid three backtest-basics");
  row.append(
    datePicker(
      t("开始交易日", "Start session"),
      "start",
      d.account_days,
      draft.start,
      d.disabled_trade_days,
    ),
    datePicker(
      t("结束交易日", "End session"),
      "end",
      d.account_days,
      draft.end,
      d.disabled_trade_days,
    ),
  );
  row.append(
    cashInput(
      t("初始资金（元）", "Initial cash (CNY)"),
      "cash",
      draft.cash || "100000.00",
    ),
  );
  controls.append(row);
  const mode = select(
    t("验证方式", "Test mode"),
    "mode",
    [
      [
        "replay",
        t(
          "已核验公告＋行情（快速，四组）",
          "Verified events + prices (fast, four groups)",
        ),
      ],
      [
        "price",
        t(
          "仅行情与账本（不调用模型，三组）",
          "Prices and ledger only (no models, three groups)",
        ),
      ],
      [
        "live",
        t(
          "新公告实时核验（较慢，四组）",
          "New live event research (slow, four groups)",
        ),
      ],
    ],
    draft.mode || (records.length ? "replay" : "price"),
  );
  const researchRow = node("div", "grid backtest-research");
  researchRow.append(mode);
  const source = select(
    t("沿用哪次实验的公告研究", "Source experiment for verified research"),
    "research_from",
    records.map((r) => [
      r.id,
      `${d.companies.map((c) => c.name).join(" / ")} · ${t("截至", "through")} ${r.as_of} · ${r.created_at.slice(5, 16).replace("T", " ")} · ${r.id.slice(0, 8)}`,
    ]),
    draft.research_from,
  );
  researchRow.append(source);
  const researchProvider = select(
    t("新公告研究路线", "Research route for new evidence"),
    "research_provider",
    [
      ["codex", t("Laya＋Codex（原有默认）", "Laya + Codex (existing default)")],
      ["auto", t("自动级联（按模型池优先级）", "Automatic cascade (agent pool priority)")],
    ],
    draft.research_provider || "codex",
  );
  researchRow.append(researchProvider);
  const aiReview = checkbox(
    t(
      "添加 AI 入场复核对照组（DeepSeek，逐日按需调用）",
      "Add an AI entry-review group (DeepSeek, calls when needed)",
    ),
    "ai_review",
    Boolean(draft.ai_review),
  );
  controls.append(
    researchRow,
    aiReview,
    parameterFields(health.strategy, draft),
  );
  const explanation = notice("");
  controls.append(explanation);
  const updateMode = () => {
    const value = mode.querySelector("select").value;
    source.hidden = value !== "replay";
    researchProvider.hidden = value !== "live";
    researchProvider.querySelector("select").disabled = value !== "live";
    aiReview.hidden = value === "price";
    researchRow.classList.toggle("one", value === "price");
    explanation.textContent =
      value === "replay"
        ? t(
            "只沿用当时可见且日期不晚于决策日的研究；缺覆盖时拒绝，不借用未来结论。策略和账本逐日重新计算。",
            "Reuses only research available by each decision date. Missing coverage is rejected. Strategy and ledger are recomputed daily.",
          )
        : value === "price"
          ? t(
              "这次只验证均线、风险预算、撮合与费用，不代表验证了公告模型。",
              "Tests moving averages, risk sizing, execution and fees; not event model quality.",
            )
          : t(
              "按所选路线研究新可见公告，可能等待多分钟。自动级联由 Laya 初判，再按优先级选择一个可用核验服务。页面切换不受影响。",
              "Researches newly visible evidence using the selected route. Automatic mode runs Laya then selects one available reviewer by priority. This can take minutes; navigation remains available.",
            );
  };
  mode.querySelector("select").addEventListener("change", updateMode);
  updateMode();
  const run = button(t("运行历史验证", "Run historical test"));
  run.type = "submit";
  run.className = "primary";
  controls.append(run);
  watchForm(controls, draft);
  form.append(node("h2", "", t("实验条件", "Experiment settings")), controls);
  const output = panel();
  output.dataset.resultKind = "backtest";
  root.append(output);
  if (ctx.results.backtest) resultView(ctx, ctx.results.backtest, output);
  else
    empty(
      output,
      t("等待运行或恢复历史实验", "Run or restore an experiment"),
      t(
        "结果包含权益、回撤、逐笔成交和公告造成的决策差异。",
        "Results include equity, drawdown, fills and event-driven differences.",
      ),
    );
  ctx.subscribe("backtest", (result) => {
    resultView(ctx, result, output);
    const picker = source.querySelector("select");
    if (
      result.research_ids?.length &&
      ![...picker.options].some((o) => o.value === result.id)
    ) {
      const option = node(
        "option",
        "",
        `${d.companies.map((c) => c.name).join(" / ")} · ${t("截至", "through")} ${result.end} · ${result.id.slice(0, 8)}`,
      );
      option.value = result.id;
      picker.prepend(option);
    }
  });
  controls.addEventListener("submit", (event) => {
    event.preventDefault();
    busy(
      run,
      async () => {
        const values = new FormData(controls);
        const mode = values.get("mode");
        if (mode === "replay" && !values.get("research_from"))
          throw new Error(
            t(
              "没有可沿用的实验；可先运行仅行情模式，或完成一次实时事件验证。",
              "No verified experiment is available. Test prices first or run live event research.",
            ),
          );
        if (values.get("start") >= values.get("end"))
          throw new Error(
            t("结束日必须晚于开始日。", "End must be later than start."),
          );
        const missing = d.sessions.filter(
          (day) =>
            day >= values.get("start") &&
            day <= values.get("end") &&
            !d.account_days.includes(day),
        );
        if (missing.length)
          throw new Error(
            t(
              `区间内 ${missing.join(", ")} 不满足交易条件。`,
              `Unsupported sessions in window: ${missing.join(", ")}`,
            ),
          );
        await ctx.runJob("/backtests", {
          dataset_key: d.key,
          symbols: d.companies.map((c) => c.symbol),
          start: values.get("start"),
          end: values.get("end"),
          cash: String(values.get("cash")),
          params: formParams(controls, health.strategy),
          ai_review: mode !== "price" && values.has("ai_review"),
          with_events: mode !== "price",
          research_from: mode === "replay" ? values.get("research_from") : null,
          ...(mode === "live" ? {
            research_provider: values.get("research_provider"),
            research_inference: "cascade",
          } : {}),
        });
      },
      form,
    );
  });
}
