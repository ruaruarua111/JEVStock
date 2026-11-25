import { lineChart } from "../charts.js";
import { requestKey } from "../api.js";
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
  datePicker,
  button,
  busy,
  details,
  jsonView,
  watchForm,
  actionName,
  stateName,
  money,
  empty,
  feeSummary,
} from "../ui.js";

export async function render(ctx) {
  const { root, dataset: d, draft } = ctx;
  const query = new URLSearchParams(location.search);
  if (!draft.decision_id && query.get("decision")) {
    draft.decision_id = query.get("decision");
    draft.decision_symbol = query.get("decision_symbol");
    draft.prepare_new = !query.get("account");
  }
  heading(
    root,
    t("模拟账户与订单", "Paper accounts and orders"),
    t(
      "模拟你买卖股票，不是替公司执行回购。提交委托后，推进到下一交易日，才会尝试按开盘价撮合。",
      "Simulate your own stock trades. Orders are attempted at the next session's open after you advance the account.",
    ),
  );
  let suggestion = draft.decision_id
    ? await ctx.api(`/decision-runs/${draft.decision_id}`)
    : ctx.results.decision;
  if (ctx.signal.aborted) return;
  if (suggestion && suggestion.dataset_key !== d.key) {
    const rejectedId = draft.decision_id;
    suggestion = null;
    for (const name of [
      "decision_id",
      "decision_symbol",
      "decision_dataset_key",
      "prepare_new",
      "on",
      "cash",
    ])
      delete draft[name];
    const url = new URL(location.href);
    if (url.searchParams.get("decision") === rejectedId) {
      url.searchParams.delete("decision");
      url.searchParams.delete("decision_symbol");
      history.replaceState(null, "", url);
    }
    root.append(
      notice(
        t(
          "原建议属于另一资料版本，已清除。请按当前资料重新生成建议，或填写手动委托。",
          "The saved action belongs to another dataset version and was cleared. Generate actions for this dataset or enter a manual order.",
        ),
        "warning",
      ),
    );
  }
  if (suggestion) draft.decision_dataset_key = suggestion.dataset_key;
  if (draft.prepare_new) draft.account_id = "";
  else draft.account_id ||= query.get("account") || "";
  if (draft.prepare_new && suggestion?.dataset_key === d.key) {
    draft.on ||= suggestion.as_of;
    draft.cash ||= suggestion.cash;
  }
  if (suggestion && suggestion.dataset_key === d.key) {
    const pending = panel(t("待执行建议", "Action to review"));
    const rows = suggestion.decisions.filter(
      (r) =>
        ["buy", "sell"].includes(r.action) &&
        (!draft.decision_symbol || draft.decision_symbol === r.symbol),
    );
    pending.append(
      node(
        "p",
        "meta",
        `${suggestion.as_of} · ${t("原建议", "Source")}: ${suggestion.id.slice(0, 10)}`,
      ),
    );
    pending.append(
      table(
        [
          t("证券", "Stock"),
          t("方向", "Side"),
          t("股数", "Shares"),
          t("限价（元）", "Limit (CNY)"),
        ],
        rows.map((r) => [
          `${d.companies.find((c) => c.symbol === r.symbol)?.name || ""} ${r.symbol}`,
          badge(actionName(r.action), r.action === "buy" ? "buy" : "sell"),
          r.quantity,
          r.limit,
        ]),
      ),
    );
    pending.append(
      node(
        "p",
        "hint",
        t(
          "先创建同日账户或选择匹配的账户；下方委托会带入建议，人工确认后才提交。",
          "Create a same-date account or select a matching one. Review the prefilled order before submitting.",
        ),
      ),
    );
    root.append(pending);
  }
  const target = node("div");
  root.append(target);
  let refreshVersion = 0;
  async function refresh() {
    const version = ++refreshVersion;
    const accounts = (
      await ctx.api(`/accounts?dataset_key=${d.key}`, { fresh: true })
    ).accounts;
    if (version !== refreshVersion || ctx.signal.aborted) return;
    target.replaceChildren();
    if (!draft.prepare_new && !accounts.some((a) => a.id === draft.account_id))
      draft.account_id = accounts[0]?.id || "";
    const toolbar = panel();
    toolbar.classList.add("account-toolbar");
    if (accounts.length)
      toolbar.append(
        select(
          t("当前模拟账户", "Current paper account"),
          "account_id",
          [
            ...(draft.prepare_new
              ? [
                  [
                    "",
                    t(
                      "新建同日账户（下方填写）",
                      "Create a same-date account below",
                    ),
                  ],
                ]
              : []),
            ...accounts.map((a) => [a.id, `${a.name} · ${a.day}`]),
          ],
          draft.account_id,
          (value) => {
            draft.account_id = value;
            draft.prepare_new = !value;
            refresh();
          },
        ),
      );
    const create = node("form");
    const row = node("div", "grid");
    row.append(
      input(
        t("账户名称", "Account name"),
        "name",
        draft.name || t("回购研究练习", "Buyback research practice"),
        { required: true, maxLength: 100 },
      ),
      datePicker(
        t("起始交易日", "Starting session"),
        "on",
        d.account_days,
        draft.on || d.account_days[0],
        d.disabled_trade_days,
      ),
    );
    create.append(
      row,
      cashInput(
        t("初始资金（元）", "Initial cash (CNY)"),
        "cash",
        (draft.prepare_new ? draft.cash : draft.creation_cash) || "100000.00",
      ),
    );
    const createButton = button(t("创建模拟账户", "Create paper account"));
    createButton.type = "submit";
    createButton.className = "primary";
    createButton.disabled = !d.account_days.length;
    create.append(createButton);
    watchForm(create, draft);
    create
      .querySelector('[name="cash"]')
      .addEventListener("change", (event) => {
        draft.creation_cash = event.target.value;
      });
    if (!d.account_days.length) {
      create.append(
        notice(
          t(
            "当前资料没有可交易日期。行情下载成功不等于交易状态已核验；请先补齐资料。不会通过扩大规则区间来绕过检查。",
            "No eligible trading dates. Downloaded prices still need reviewed market flags. Complete the evidence before trading.",
          ),
          "warning",
        ),
        button(t("查看数据缺项", "Inspect data gaps"), () => ctx.go("data")),
      );
    }
    if (!accounts.length || draft.prepare_new)
      toolbar.append(
        node("h3", "", t("创建新账户", "Create a new account")),
        create,
      );
    else {
      const modal = node("dialog");
      modal.setAttribute("aria-label", t("创建新账户", "Create a new account"));
      const header = node("div", "dialog-heading");
      header.append(
        node("h2", "", t("创建新账户", "Create a new account")),
        button("×", () => modal.close(), "icon-button"),
      );
      modal.append(header, create);
      toolbar.append(
        button(t("＋ 新建账户", "＋ New account"), () => modal.showModal()),
        modal,
      );
    }
    target.append(toolbar);
    create.addEventListener("submit", (event) => {
      event.preventDefault();
      busy(
        createButton,
        async () => {
          const values = new FormData(create);
          const account = await ctx.post("/accounts", {
            dataset_key: d.key,
            name: values.get("name"),
            on: values.get("on"),
            cash: String(values.get("cash")),
          });
          draft.account_id = account.id;
          draft.prepare_new = false;
          const createDialog = create.closest("dialog");
          await refresh();
          createDialog?.close();
          ctx.toast(t("账户已创建。", "Account created."));
        },
        toolbar,
      );
    });
    if (!draft.account_id) return;
    ctx.selectAccount(draft.account_id);
    let state = await ctx.api(
      `/accounts/${draft.account_id}?dataset_key=${d.key}`,
      { fresh: true },
    );
    // 快速切换账户时，较早返回的请求不能把旧账户面板接到新选择器下。
    if (
      version !== refreshVersion ||
      state.id !== draft.account_id ||
      ctx.signal.aborted
    )
      return;
    const operation = () => ({
      dataset_key: d.key,
      expected_day: state.day,
      expected_version: state.version,
      request_key: requestKey(),
    });
    const next = d.sessions.find((day) => day > state.day);
    const replay = panel(t("交易日回放", "Session playback"));
    replay.classList.add("playback-toolbar");
    const progress = node("progress");
    progress.max = Math.max(d.sessions.length - 1, 1);
    progress.value = d.sessions.indexOf(state.day);
    progress.setAttribute(
      "aria-label",
      t("交易日回放进度", "Session playback progress"),
    );
    replay.append(
      metrics([
        [t("账户日期", "Account date"), state.day],
        [
          t("下一个交易日", "Next session"),
          next || t("已到期末", "End of data"),
        ],
      ]),
      progress,
    );
    const advance = button(
      t("推进到下一个交易日", "Advance to next session"),
      () =>
        busy(
          advance,
          async () => {
            await ctx.post(`/accounts/${state.id}/advance`, operation());
            await refreshState();
          },
          replay,
          () => {
            const day = d.sessions.find((day) => day > state.day);
            return Boolean(day && d.account_days.includes(day));
          },
        ),
      "primary",
    );
    advance.disabled = !next || !d.account_days.includes(next);
    replay.append(
      advance,
      button(t("按账户日期生成建议", "Generate actions for account date"), () =>
        ctx.go("decisions", { as_of: state.day, account_id: state.id }),
      ),
    );
    target.append(replay);
    const split = node("div", "split wide-left");
    const curve = panel(t("账户权益", "Account equity"));
    function drawCurve() {
      const pnl = state.equity - state.initial_cash;
      curve.replaceChildren(
        node("h2", "", t("账户权益", "Account equity")),
        metrics([
          [t("总权益（元）", "Equity (CNY)"), money(state.equity)],
          [
            t("可用现金（元）", "Available cash (CNY)"),
            money(state.available_cash),
          ],
          [
            t("累计损益（元）", "PnL (CNY)"),
            (pnl > 0 ? "+" : "") + money(pnl),
            pnl > 0 ? "up" : pnl < 0 ? "down" : "",
          ],
        ]),
        lineChart(
          [
            {
              name: state.name,
              points: state.equity_history.map((p) => ({
                day: p.day,
                value: p.total / 100,
              })),
            },
          ],
          t("权益", "Equity"),
        ),
      );
    }
    drawCurve();
    const orderPanel = panel(t("提交限价委托", "Place a limit order"));
    const order = node("form");
    order.className = "order-grid";
    const valid =
      suggestion?.dataset_key === d.key &&
      suggestion.as_of === state.day &&
      (!suggestion.account_id || suggestion.account_id === state.id) &&
      (!suggestion.account_version ||
        suggestion.account_version === state.version);
    const rowSuggestion = valid
      ? suggestion.decisions.find(
          (r) =>
            ["buy", "sell"].includes(r.action) &&
            (!draft.decision_symbol || r.symbol === draft.decision_symbol),
        )
      : null;
    if (rowSuggestion)
      orderPanel.append(
        notice(
          t(
            "已带入当前有效建议，可核对并调整；提交后仍需推进交易日。",
            "Current valid action is prefilled. Review it, then advance the session for execution.",
          ),
        ),
      );
    else if (suggestion)
      orderPanel.append(
        node(
          "p",
          "hint",
          t(
            "此前建议不适用于当前账户状态。可手动委托，或按当前账户日重新生成建议。",
            "The saved action does not match this account state. Place a manual order or regenerate it.",
          ),
        ),
      );
    order.append(
      select(
        t("股票", "Stock"),
        "symbol",
        d.companies.map((c) => [c.symbol, `${c.name} (${c.symbol})`]),
        rowSuggestion?.symbol,
      ),
      select(
        t("买卖方向", "Side"),
        "side",
        [
          ["buy", t("买入", "Buy")],
          ["sell", t("卖出", "Sell")],
        ],
        rowSuggestion?.action,
      ),
      input(
        t("数量（股，买入须整手）", "Shares (round lots for buys)"),
        "quantity",
        rowSuggestion?.quantity || 100,
        { type: "number", min: "1", step: "1", required: true },
      ),
      input(
        t("限价（元）", "Limit price (CNY)"),
        "limit",
        rowSuggestion?.limit || "",
        { type: "number", min: "0.01", step: "0.01", required: true },
      ),
    );
    const submit = button(t("确认并提交委托", "Confirm and submit order"));
    submit.type = "submit";
    submit.className = "primary";
    const sideControl = order.querySelector('[name="side"]');
    const showSide = () => {
      sideControl.className = "";
      submit.className =
        sideControl.value === "buy"
          ? "primary submit-buy"
          : "primary submit-sell";
      submit.textContent =
        sideControl.value === "buy"
          ? t("提交买入委托", "Submit buy order")
          : t("提交卖出委托", "Submit sell order");
    };
    sideControl.addEventListener("change", showSide);
    showSide();
    order.append(
      submit,
      node(
        "p",
        "hint",
        t(
          "买入当日不可卖；未达到成交条件的委托会保留实际回执，不保证成交。",
          "T+1 applies. Orders may remain unfilled; inspect the actual execution receipt.",
        ),
      ),
    );
    const quoteBox = node("section", "order-quote");
    order.insertBefore(quoteBox, order.children[2]);
    const stock = order.querySelector('[name="symbol"]'),
      price = order.querySelector('[name="limit"]');
    let quoteVersion = 0,
      quoteCanSubmit = false;
    async function showQuote() {
      const version = ++quoteVersion;
      quoteCanSubmit = false;
      submit.disabled = true;
      quoteBox.replaceChildren(
        node(
          "p",
          "hint",
          t("读取账户当日参考价…", "Loading the account-date quote…"),
        ),
      );
      try {
        const quote = await ctx.api(
          `/accounts/${state.id}/quote?dataset_key=${d.key}&symbol=${stock.value}`,
          { fresh: true },
        );
        if (
          version !== quoteVersion ||
          refreshVersion !== versionOfAccount ||
          ctx.signal.aborted
        )
          return;
        if (quote.account_version !== state.version)
          throw new Error(
            t(
              "账户已发生变化，请重新选择账户刷新。",
              "Account changed. Select the account again to refresh.",
            ),
          );
        const header = node("div", "quote-heading");
        header.append(
          node("strong", "", `${quote.name} ${quote.symbol}`),
          node("span", "meta", quote.day),
        );
        quoteBox.replaceChildren(
          header,
          node(
            "div",
            "reference-price",
            `${t("参考收盘价", "Reference close")}  ¥ ${quote.close_fen == null ? "—" : money(quote.close_fen)}`,
          ),
        );
        if (quote.can_submit) {
          quoteBox.append(
            node(
              "p",
              "limit-range",
              t(
                `可填限价：¥ ${money(quote.lower_fen)} — ¥ ${money(quote.upper_fen)}`,
                `Allowed limit: ¥ ${money(quote.lower_fen)} — ¥ ${money(quote.upper_fen)}`,
              ),
            ),
          );
          price.min = (quote.lower_fen / 100).toFixed(2);
          price.max = (quote.upper_fen / 100).toFixed(2);
          quoteBox.append(
            button(
              t("按参考收盘价填写", "Use reference close"),
              () => {
                price.value = (quote.close_fen / 100).toFixed(2);
              },
              "compact",
            ),
          );
        } else quoteBox.append(notice(quote.reason, "warning"));
        quoteBox.append(
          node(
            "p",
            "hint",
            t(
              `可卖 ${quote.sellable_shares} 股 · 可用现金 ¥ ${money(quote.available_cash_fen)}。下一交易日 ${quote.next_session || "无"}，满足条件才尝试成交。`,
              `Sellable ${quote.sellable_shares} shares · Cash ¥ ${money(quote.available_cash_fen)}. Next session ${quote.next_session || "none"}; execution depends on conditions.`,
            ),
          ),
        );
        quoteCanSubmit = quote.can_submit;
        submit.disabled = !quoteCanSubmit;
      } catch (error) {
        quoteBox.replaceChildren(notice(error.message, "error"));
      }
    }
    const versionOfAccount = version;
    stock.addEventListener("change", showQuote);
    showQuote();
    let pending;
    order.addEventListener("submit", (event) => {
      event.preventDefault();
      busy(
        submit,
        async () => {
          const values = new FormData(order);
          const payload = {
            ...operation(),
            symbol: values.get("symbol"),
            side: values.get("side"),
            quantity: Number(values.get("quantity")),
            limit: String(values.get("limit")),
            decision_id:
              rowSuggestion &&
              suggestion.dataset_key === d.key &&
              values.get("symbol") === rowSuggestion.symbol &&
              suggestion.as_of === state.day &&
              (!suggestion.account_version ||
                suggestion.account_version === state.version)
                ? suggestion.id
                : null,
          };
          const signature = JSON.stringify([
            payload.symbol,
            payload.side,
            payload.quantity,
            payload.limit,
            state.version,
          ]);
          if (pending?.signature !== signature)
            pending = { signature, key: requestKey() };
          payload.request_key = pending.key;
          await ctx.post(`/accounts/${state.id}/orders`, payload);
          pending = null;
          ctx.toast(
            t(
              "委托已提交，尚未成交。",
              "Order submitted; execution is pending.",
            ),
          );
          await refreshState();
        },
        orderPanel,
        () => quoteCanSubmit,
      );
    });
    orderPanel.append(order);
    split.append(curve, orderPanel);
    target.append(split);
    const records = panel(t("持仓、订单与资金", "Positions, orders and cash"));
    function drawRecords() {
      records.replaceChildren(
        node("h2", "", t("持仓、订单与资金", "Positions, orders and cash")),
        node(
          "h3",
          "",
          t("持仓与可卖数量", "Positions and sellable quantities"),
        ),
        table(
          [
            t("证券", "Symbol"),
            t("持仓", "Held"),
            t("可卖", "Sellable"),
            t("市值（元）", "Market value (CNY)"),
            t("浮动损益（元）", "Unrealized PnL (CNY)"),
          ],
          state.positions.map((p) => [
            p.symbol,
            p.qty,
            p.available,
            money(p.market_value),
            money(p.unrealized),
          ]),
        ),
        node("h3", "", t("订单与成交", "Orders and fills")),
      );
      records.append(
        table(
          [
            t("下单日", "Order date"),
            t("证券", "Symbol"),
            t("方向", "Side"),
            t("数量", "Quantity"),
            t("限价（元）", "Limit (CNY)"),
            t("状态", "Status"),
            t("成交日", "Fill date"),
            t("成交价（元）", "Fill (CNY)"),
            t("费用明细（元）", "Fees (CNY)"),
            t("操作", "Action"),
          ],
          state.orders.map((o) => {
            const cancel = button(
              t("撤单", "Cancel"),
              () =>
                busy(
                  cancel,
                  async () => {
                    await ctx.post(
                      `/accounts/${state.id}/orders/${o.id}/cancel`,
                      operation(),
                    );
                    await refreshState();
                  },
                  records,
                ),
              "compact",
            );
            cancel.disabled = o.state !== "open";
            return [
              o.submitted_on,
              o.symbol,
              badge(actionName(o.side), o.side === "buy" ? "buy" : "sell"),
              o.qty,
              money(o.limit_price),
              badge(
                stateName(o.state),
                o.state === "filled"
                  ? "good"
                  : o.state === "open"
                    ? "warn"
                    : "",
              ),
              o.filled_on,
              o.fill_price == null ? null : money(o.fill_price),
              feeSummary(o),
              cancel,
            ];
          }),
        ),
        details(
          t("资金流水与完整回执", "Cash ledger and full receipts"),
          jsonView({
            cash_events: state.cash_events,
            last_advance: state.last_advance,
            orders: state.orders,
          }),
        ),
      );
    }
    drawRecords();
    target.append(records);

    // 委托表单保持原节点，只刷新会受交易影响的数据，避免方向、限价和焦点被重置。
    async function refreshState() {
      const updated = await ctx.api(
        `/accounts/${state.id}?dataset_key=${d.key}`,
        { fresh: true },
      );
      if (
        refreshVersion !== versionOfAccount ||
        draft.account_id !== updated.id ||
        ctx.signal.aborted
      )
        return;
      state = updated;
      const following = d.sessions.find((day) => day > state.day);
      replay.querySelector(".metrics").replaceWith(
        metrics([
          [t("账户日期", "Account date"), state.day],
          [
            t("下一个交易日", "Next session"),
            following || t("已到期末", "End of data"),
          ],
        ]),
      );
      progress.value = d.sessions.indexOf(state.day);
      advance.disabled = !following || !d.account_days.includes(following);
      const option = toolbar.querySelector("select")?.selectedOptions[0];
      if (option) option.textContent = `${state.name} · ${state.day}`;
      drawCurve();
      drawRecords();
      orderPanel.querySelector(":scope > .notice")?.remove();
      await showQuote();
    }
  }
  await refresh();
}
