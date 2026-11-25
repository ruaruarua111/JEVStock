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
  draft.account_id ||=
    new URLSearchParams(location.search).get("account") || "";
  heading(
    root,
    t("模拟账户与订单", "Paper accounts and orders"),
    t(
      "模拟你买卖股票，不是替公司执行回购。提交委托后，推进到下一交易日，才会尝试按开盘价撮合。",
      "Simulate your own stock trades. Orders are attempted at the next session's open after you advance the account.",
    ),
  );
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
    if (!accounts.some((a) => a.id === draft.account_id))
      draft.account_id = accounts[0]?.id || "";
    const toolbar = panel();
    toolbar.classList.add("account-toolbar");
    if (accounts.length)
      toolbar.append(
        select(
          t("当前模拟账户", "Current paper account"),
          "account_id",
          accounts.map((a) => [a.id, `${a.name} · ${a.day}`]),
          draft.account_id,
          (value) => {
            draft.account_id = value;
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
      input(
        t("初始资金（元）", "Initial cash (CNY)"),
        "cash",
        draft.cash || "100000.00",
        { type: "number", min: "0.01", step: "0.01", required: true },
      ),
    );
    const createButton = button(t("创建模拟账户", "Create paper account"));
    createButton.type = "submit";
    createButton.className = "primary";
    createButton.disabled = !d.account_days.length;
    create.append(createButton);
    watchForm(create, draft);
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
    toolbar.append(
      details(
        t("创建新账户", "Create a new account"),
        create,
        !accounts.length || draft.prepare_new,
      ),
    );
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
          ctx.toast(t("账户已创建。", "Account created."));
          await refresh();
        },
        toolbar,
      );
    });
    if (!draft.account_id) return;
    ctx.selectAccount(draft.account_id);
    const state = await ctx.api(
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
            await refresh();
          },
          replay,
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
    const pnl = state.equity - state.initial_cash;
    curve.append(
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
    const orderPanel = panel(t("提交限价委托", "Place a limit order"));
    const order = node("form");
    order.className = "order-grid";
    const suggestion = ctx.results.decision;
    const valid =
      suggestion?.as_of === state.day &&
      (!suggestion.account_id || suggestion.account_id === state.id) &&
      (!suggestion.account_version ||
        suggestion.account_version === state.version);
    const rowSuggestion = valid
      ? suggestion.decisions.find((r) => ["buy", "sell"].includes(r.action))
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
    submit.disabled = !d.account_days.includes(state.day);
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
            decision_id: rowSuggestion ? suggestion.id : null,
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
          await refresh();
        },
        orderPanel,
      );
    });
    orderPanel.append(order);
    split.append(curve, orderPanel);
    target.append(split);
    const records = panel(t("持仓、订单与资金", "Positions, orders and cash"));
    records.append(
      node("h3", "", t("持仓与可卖数量", "Positions and sellable quantities")),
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
                  await refresh();
                },
                records,
              ),
            "compact",
          );
          cancel.disabled = o.state !== "open";
          return [
            o.submitted_on,
            o.symbol,
            actionName(o.side),
            o.qty,
            money(o.limit_price),
            badge(
              stateName(o.state),
              o.state === "filled" ? "good" : o.state === "open" ? "warn" : "",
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
    target.append(records);
  }
  await refresh();
}
