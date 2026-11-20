"""Independent paper-account workbench."""

from __future__ import annotations

import json
import uuid
from datetime import date
from hashlib import sha256

import streamlit as st

from .catalog import default_research_day
from .data import Snapshot
from .i18n import tr
from .paper_view import (
    ADVANCE_LABEL,
    ORDER_STATUS,
    money,
    order_side,
    order_status,
    show_account_chart,
    show_order_table,
)
from .trading import Ledger, TradingError, fen


def _prepare_order():
    st.session_state["order_nonce"] = uuid.uuid4().hex
    st.session_state.pop("last_order", None)


def show_independent_account(ledger: Ledger, state: dict | None, context: dict | None, *, dock_status):
    snapshot = ledger.snapshot
    start_day = default_research_day(snapshot)
    if context:
        evidence_date = date.fromisoformat(context["as_of"])
        if evidence_date in snapshot.calendar:
            start_day = evidence_date
    with (
        st.expander(tr("创建独立模拟账户", "Create a paper account"), expanded=state is None),
        st.form("new_account", border=False),
    ):
        st.caption(
            tr("起始资金 ¥100,000.00 · 当日收盘起算", "Starting cash ¥100,000.00 · starts at market close")
        )
        name_box, date_box = st.columns(2)
        name = name_box.text_input(
            tr("账户名称", "Account name"), tr("回购研究练习", "Buyback practice"), key="new-account-name"
        )
        start = date_box.selectbox(
            tr("起始交易日", "Start date"),
            snapshot.calendar,
            index=snapshot.calendar.index(start_day),
            format_func=lambda day: tr(f"{day} · 周{'一二三四五六日'[day.weekday()]}", day.isoformat()),
            key=f"new-account-start-{snapshot.digest}",
        )
        if st.form_submit_button(tr("创建账户", "Create account"), type="primary"):
            try:
                st.session_state["next_account"] = ledger.create_account(name, start)
                st.rerun()
            except TradingError as exc:
                st.error(str(exc))
    if state is None:
        dock_status.html(
            f'<div class="jev-account-dock-links"><a href="#paper-accounts">'
            f"{tr('创建账户', 'Create account')}</a></div>"
        )
        st.caption(
            tr(
                "创建后即可提交委托和推进交易日。",
                "Create an account to place orders and advance through trading days.",
            )
        )
        return

    day = date.fromisoformat(state["day"])
    next_day = next((day_in_snapshot for day_in_snapshot in snapshot.calendar if day_in_snapshot > day), None)
    dock_status.html(
        f'<div class="jev-account-dock-links">'
        f"<span>{tr('当前', 'Current')} <strong>{day}</strong></span>"
        f"<span>{tr('下一交易日', 'Next')} <strong>{next_day or '—'}</strong></span>"
        f'<a href="#paper-replay">{tr("回放", "Replay")}</a>'
        f'<a href="#paper-orders">{tr("订单", "Orders")}</a></div>'
    )
    pending = [order for order in state["orders"] if order["state"] == "open"]
    _show_clock(ledger, state, next_day, len(pending))
    _show_receipt(state)
    with st.container(key="account-metrics"):
        for column, (label, amount) in zip(
            st.columns(4),
            (
                (tr("账户权益", "Equity"), state["equity"]),
                (tr("可用现金", "Available cash"), state["available_cash"]),
                (tr("冻结现金", "Reserved cash"), state["frozen_cash"]),
                (tr("已实现盈亏", "Realized P&L"), state["realized"]),
            ),
        ):
            column.metric(label, money(amount), border=True)

    with st.container(horizontal=True, vertical_alignment="distribute", gap="small", key="paper-panels"):
        with st.container(border=True, height="stretch", key="paper-chart"):
            show_account_chart(state, key=f"account-{state['id']}")
        with st.container(border=True, height="stretch", key="order-entry"):
            _show_order_form(ledger, state, day, next_day, context)

    with st.container(border=True, key="account-positions"):
        st.subheader(tr("持仓与可卖数量", "Positions and sellable shares"))
        _show_positions(state)
    with st.container(border=True, key="account-orders"):
        st.subheader(tr("订单与成交", "Orders and fills"), anchor="paper-orders")
        _show_orders(ledger, state, pending)

    with st.expander(tr("费用规则与账本导出", "Fees and ledger export")):
        st.write("沪市普通主板，100 股起买。收盘后提交，下一交易日开盘按限价与滑点撮合。")
        st.write("佣金双边万三、最低 5 元。卖出印花税万五，过户费双边十万分之一，滑点 5 bp。")
        st.json(json.loads(state["rules"]))
        st.dataframe(state["cash_events"], hide_index=True)
        st.download_button(
            tr("导出账户与完整账本", "Export account and ledger"),
            json.dumps(state, ensure_ascii=False, indent=2),
            f"account-{state['id'][:8]}.json",
            "application/json",
        )


def _show_clock(ledger: Ledger, state: dict, next_day: date | None, pending: int):
    first = date.fromisoformat(state["equity_history"][0]["day"])
    total = len(ledger.snapshot.calendar) - ledger.snapshot.calendar.index(first)
    elapsed = len(state["equity_history"])
    with st.container(border=True, key="account-clock"):
        st.subheader(tr("交易日回放", "Trading day replay"), anchor="paper-replay")
        current, upcoming, action = st.columns([1, 1, 1.25], vertical_alignment="center")
        current.metric(tr("当前交易日", "Current session"), state["day"])
        upcoming.metric(tr("下一交易日", "Next session"), next_day.isoformat() if next_day else "—")
        with action:
            if pending:
                st.badge(tr(f"{pending} 笔将在开盘撮合", f"{pending} pending at the open"), color="orange")
            elif next_day:
                st.caption(tr("当前没有待成交委托", "No pending orders"))
            if st.button(
                tr(ADVANCE_LABEL, "Advance one session") if next_day else tr("回放已结束", "Replay complete"),
                key="advance-day",
                type="primary",
                icon=":material/arrow_forward:",
                width="stretch",
                disabled=next_day is None,
            ):
                try:
                    ledger.advance(state["id"], f"ui-advance-{state['day']}")
                    st.rerun()
                except TradingError as exc:
                    st.error(str(exc))
        st.html(
            f"""
            <div class="jev-progress">
              <div class="jev-progress-label">
                <span>{tr("回放进度", "Replay progress")}</span><span class="jev-progress-value">{elapsed} / {total} {tr("个交易日", "sessions")}</span>
              </div>
              <progress value="{elapsed}" max="{total}" aria-label="{tr("回放进度", "Replay progress")}"></progress>
              <div class="jev-progress-dates">
                <span>{first:%Y-%m-%d} {tr("起始", "Start")}</span><span>{ledger.snapshot.calendar[-1]:%Y-%m-%d} {tr("窗口末日", "End")}</span>
              </div>
            </div>
            """
        )


def _show_receipt(state: dict):
    # 刷新后也从账本恢复撮合回执，提示只显示当前交易日的那一份。
    receipt = state["last_advance"]
    if receipt is None or receipt["date"] != state["day"]:
        return
    orders = {order["id"]: order for order in state["orders"]}
    fills = receipt["orders"]
    for fill in fills[:3]:
        order = orders[fill["id"]]
        prefix = f"{receipt['date']} · {order['symbol']} · {order_side(order['side'])} {order['qty']} {tr('股', 'shares')}"
        if fill["state"] == "filled":
            price = money(fill["price_fen"])
            fees = money(sum(fill["fees_fen"].values()))
            st.success(
                tr(
                    f"{prefix}已成交 · 每股 {price} · 费用 {fees}",
                    f"{prefix} filled at {price} · fees {fees}",
                )
            )
        else:
            st.warning(f"{prefix}未成交 · {fill['reason']}")
    if len(fills) > 3:
        st.caption(f"另有 {len(fills) - 3} 笔撮合结果，见「订单与成交」。")


def _show_order_form(
    ledger: Ledger,
    state: dict,
    day: date,
    next_day: date | None,
    context: dict | None,
):
    st.subheader(tr("提交委托", "Place an order"))
    snapshot: Snapshot = ledger.snapshot
    account = state["id"]
    nonce = st.session_state.setdefault("order_nonce", uuid.uuid4().hex)
    market_symbols = {bar.symbol for bar in snapshot.bars}
    companies = {
        company.symbol: company.name for company in snapshot.companies if company.symbol in market_symbols
    }
    codes = list(companies)
    symbol_key, limit_key = f"order-symbol-{account}", f"order-limit-{account}"
    st.session_state.setdefault(symbol_key, context["symbol"] if context else codes[0])

    def default_limit() -> str:
        bar = snapshot.bar(st.session_state[symbol_key], day)
        return bar.close if bar and snapshot.kind == "source" else "11.00"

    def reset_limit():
        st.session_state[limit_key] = default_limit()

    st.session_state.setdefault(limit_key, default_limit())
    symbol = st.selectbox(
        tr("证券", "Ticker"),
        codes,
        format_func=lambda code: f"{companies[code]} · {code}",
        key=symbol_key,
        on_change=reset_limit,
    )
    # 研究证据只关联对应证券。账户尚未走到报告截止日时，这份证据还不可用。
    order_context = context if context and context["symbol"] == symbol else None
    future_context = bool(order_context and order_context["as_of"] > state["day"])
    if future_context:
        cutoff = order_context["as_of"]
        st.warning(
            tr(
                f"该研究截至 {cutoff}。请推进到该日，或解除关联。",
                f"This research runs through {cutoff}. Advance to that date or unlink it.",
            )
        )
    elif next_day is None:
        st.caption(tr("行情窗口已结束。", "End of the trading window."))
    quote = snapshot.bar(symbol, day)
    if quote:
        available = next((row["available"] for row in state["positions"] if row["symbol"] == symbol), 0)
        st.html(
            '<div class="jev-order-quote">'
            f"<span>{tr('当日收盘', 'Last close')} <strong>{money(fen(quote.close))}</strong></span>"
            f"<span>{tr('当前可卖', 'Sellable')} <strong>{available} {tr('股', 'shares')}</strong></span></div>"
        )
    else:
        st.caption(tr("当前交易日缺少这只证券的行情。", "No quote is available for this ticker and date."))
    with st.form("order", border=False):
        side = st.radio(
            tr("方向", "Side"),
            ["buy", "sell"],
            format_func=order_side,
            horizontal=True,
            key=f"order-side-{account}",
        )
        size, price = st.columns(2)
        quantity = size.number_input(
            tr("数量（股）", "Shares"),
            min_value=1,
            max_value=10000000,
            value=100,
            step=100,
            key=f"order-qty-{account}",
        )
        limit = price.text_input(tr("限价（元）", "Limit price (CNY)"), value=None, key=limit_key)
        st.caption(
            tr(
                "限价为买入上限或卖出下限。委托在下一交易日开盘撮合。",
                "A buy limit is a maximum and a sell limit a minimum. Orders match at the next open.",
            )
        )
        submit = st.form_submit_button(
            tr("提交模拟委托", "Submit paper order"),
            icon=":material/add:",
            type="primary",
            width="stretch",
            disabled=future_context or next_day is None or quote is None,
        )
    if submit:
        try:
            if not limit:
                raise TradingError("请填写限价。")
            # 同一笔请求重复提交时复用订单。明确准备另一笔才更换 nonce。
            signature = json.dumps(
                [account, state["day"], symbol, side, int(quantity), limit, order_context, nonce],
                sort_keys=True,
            )
            request_key = "ui-" + sha256(signature.encode()).hexdigest()
            order = ledger.submit(
                account, symbol, side, int(quantity), limit, request_key, research=order_context
            )
            st.session_state["last_order"] = order["id"]
            st.rerun()
        except TradingError as exc:
            st.error(str(exc))
    latest = next(
        (item for item in state["orders"] if item["id"] == st.session_state.get("last_order")), None
    )
    if latest:
        st.caption(f"{tr('最近提交', 'Last order')} {latest['id'][:8]} · {order_status(latest['state'])}")
    if state["orders"] and next_day is not None:
        with st.expander(tr("重复委托", "Repeat an order")):
            st.caption("相同订单重复提交会返回原单。确需再下同一笔时先点下方按钮。")
            st.button(tr("准备另一笔相同委托", "Prepare another identical order"), on_click=_prepare_order)


def _show_positions(state: dict):
    if not state["positions"]:
        st.info(
            tr(
                "买单成交后在这里查看持有与可卖数量。",
                "Positions and sellable shares appear after a buy fills.",
            )
        )
        return
    st.dataframe(
        [
            {
                "证券": row["symbol"],
                "持有（股）": row["qty"],
                "可卖（股）": row["available"],
                "冻结（股）": row["frozen_qty"],
                "待交收（股）": row["qty"] - row["available"] - row["frozen_qty"],
                "持仓市值（元）": row["market_value"] / 100,
                "持仓成本（元）": row["cost"] / 100,
                "浮动盈亏（元）": row["unrealized"] / 100,
            }
            for row in state["positions"]
        ],
        hide_index=True,
        width="stretch",
        column_config={
            "证券": tr("证券", "Ticker"),
            "持有（股）": tr("持有（股）", "Held"),
            "冻结（股）": tr("冻结（股）", "Reserved"),
            "待交收（股）": tr("待交收（股）", "Unsettled"),
            "可卖（股）": st.column_config.NumberColumn(
                tr("可卖（股）", "Sellable"), help=tr("已交收且未冻结的股份", "Settled and unreserved shares")
            ),
            **{
                zh: st.column_config.NumberColumn(tr(zh, en), format="%.2f")
                for zh, en in (
                    ("持仓市值（元）", "Market value (CNY)"),
                    ("持仓成本（元）", "Cost (CNY)"),
                    ("浮动盈亏（元）", "Unrealized P&L (CNY)"),
                )
            },
        },
    )
    if any(row["qty"] > row["available"] + row["frozen_qty"] for row in state["positions"]):
        st.caption(
            tr(
                "待交收股份到下一交易日可卖出（T+1）。",
                "Unsettled shares become sellable next session (T+1).",
            )
        )


def _show_orders(ledger: Ledger, state: dict, pending: list[dict]):
    if not state["orders"]:
        st.info(tr("提交委托后在这里跟踪撮合状态。", "Track orders here after submitting them."))
        return
    counts = {status: sum(order["state"] == status for order in state["orders"]) for status in ORDER_STATUS}
    filter_box, guide = st.columns([1, 2], vertical_alignment="center")
    status = filter_box.selectbox(
        tr("按订单状态筛选", "Order status"),
        ["all", *ORDER_STATUS],
        key=f"order-filter-{state['id']}",
        format_func=lambda item: (
            tr(f"全部订单（{len(state['orders'])}）", f"All orders ({len(state['orders'])})")
            if item == "all"
            else f"{order_status(item)} ({counts[item]})"
        ),
    )
    guide.caption(
        tr("查看成交价、手续费和状态说明。", "See the fill price, transaction fees and order notes.")
    )
    rows = [order for order in state["orders"] if status in ("all", order["state"])]
    if rows:
        show_order_table(rows, show_research=True)
    else:
        st.caption(tr("此状态下暂无订单。", "No orders with this status."))
    if pending:
        choices = {order["id"]: order for order in pending}

        def order_label(order_id: str) -> str:
            order = choices[order_id]
            return f"{order['symbol']} · {order_side(order['side'])} {order['qty']} {tr('股', 'shares')} · {order_id[:8]}"

        selection, action = st.columns([2.2, 1], vertical_alignment="bottom")
        cancel_id = selection.selectbox(
            tr("待撤销订单", "Order to cancel"), list(choices), format_func=order_label
        )
        if action.button(tr("撤销所选委托", "Cancel selected order"), width="stretch"):
            try:
                ledger.cancel(state["id"], cancel_id)
                st.rerun()
            except TradingError as exc:
                st.error(str(exc))
