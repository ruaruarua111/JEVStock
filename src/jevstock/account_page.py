"""Independent paper-account workbench."""

from __future__ import annotations

import json
import uuid
from datetime import date
from hashlib import sha256

import streamlit as st

from .catalog import default_research_day
from .data import Snapshot
from .paper_view import ADVANCE_LABEL, ORDER_STATUS, money, show_account_chart, show_order_table
from .trading import Ledger, TradingError, fen


def _prepare_order():
    st.session_state["order_nonce"] = uuid.uuid4().hex
    st.session_state.pop("last_order", None)


def show_independent_account(ledger: Ledger, state: dict | None, context: dict | None):
    snapshot = ledger.snapshot
    start_day = default_research_day(snapshot)
    if context:
        evidence_date = date.fromisoformat(context["as_of"])
        if evidence_date in snapshot.calendar:
            start_day = evidence_date
    with st.expander("创建独立模拟账户", expanded=state is None), st.form("new_account", border=False):
        st.caption("起始资金 ¥100,000.00 · 从所选交易日收盘开始回放")
        name_box, date_box = st.columns(2)
        name = name_box.text_input("账户名称", "回购研究练习")
        start = date_box.selectbox(
            "起始交易日",
            snapshot.calendar,
            index=snapshot.calendar.index(start_day),
            format_func=lambda day: f"{day} · 周{'一二三四五六日'[day.weekday()]}",
        )
        if st.form_submit_button("创建账户", type="primary"):
            try:
                st.session_state["next_account"] = ledger.create_account(name, start)
                st.rerun()
            except TradingError as exc:
                st.error(str(exc))
    if state is None:
        st.caption("创建后可提交限价委托、推进交易日并查看账户权益。")
        return

    day = date.fromisoformat(state["day"])
    next_day = next((day_in_snapshot for day_in_snapshot in snapshot.calendar if day_in_snapshot > day), None)
    pending = [order for order in state["orders"] if order["state"] == "open"]
    _show_clock(ledger, state, next_day, len(pending))
    _show_receipt(state)
    with st.container(key="account-metrics"):
        for column, (label, amount) in zip(
            st.columns(4),
            (
                ("账户权益", state["equity"]),
                ("可用现金", state["available_cash"]),
                ("冻结现金", state["frozen_cash"]),
                ("已实现盈亏", state["realized"]),
            ),
        ):
            column.metric(label, money(amount), border=True)

    with st.container(horizontal=True, vertical_alignment="distribute", gap="small", key="paper-panels"):
        with st.container(border=True, height="stretch", key="paper-chart"):
            show_account_chart(state, key=f"account-{state['id']}")
        with st.container(border=True, height="stretch", key="order-entry"):
            _show_order_form(ledger, state, day, next_day, context)

    with st.container(border=True, key="account-positions"):
        st.subheader("持仓与可卖数量")
        _show_positions(state)
    with st.container(border=True, key="account-orders"):
        st.subheader("订单与成交")
        _show_orders(ledger, state, pending)

    with st.expander("费用规则与账本导出"):
        st.write("沪市普通主板，100 股起买。收盘后提交，下一交易日开盘按限价与滑点撮合。")
        st.write("佣金双边万三、最低 5 元。卖出印花税万五，过户费双边十万分之一，滑点 5 bp。")
        st.json(json.loads(state["rules"]))
        st.dataframe(state["cash_events"], hide_index=True)
        st.download_button(
            "导出账户与完整账本",
            json.dumps(state, ensure_ascii=False, indent=2),
            f"account-{state['id'][:8]}.json",
            "application/json",
        )


def _show_clock(ledger: Ledger, state: dict, next_day: date | None, pending: int):
    first = date.fromisoformat(state["equity_history"][0]["day"])
    total = len(ledger.snapshot.calendar) - ledger.snapshot.calendar.index(first)
    elapsed = len(state["equity_history"])
    with st.container(border=True, key="account-clock"):
        st.subheader("交易日回放")
        current, upcoming, action = st.columns([1, 1, 1.25], vertical_alignment="center")
        current.metric("当前交易日", state["day"])
        upcoming.metric("下一交易日", next_day.isoformat() if next_day else "已到末日")
        with action:
            if pending:
                st.badge(f"{pending} 笔将在开盘撮合", color="orange")
            elif next_day:
                st.caption("当前没有待成交委托")
            else:
                st.badge("回放已结束", color="gray")
            if st.button(
                ADVANCE_LABEL if next_day else "回放已结束",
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
                <span>回放进度</span><span class="jev-progress-value">{elapsed} / {total} 个交易日</span>
              </div>
              <progress value="{elapsed}" max="{total}" aria-label="回放进度"></progress>
              <div class="jev-progress-dates">
                <span>{first:%Y-%m-%d} 起始</span><span>{ledger.snapshot.calendar[-1]:%Y-%m-%d} 窗口末日</span>
              </div>
            </div>
            """
        )


def _show_receipt(state: dict):
    receipt = state["last_advance"]
    if receipt is None or receipt["date"] != state["day"]:
        return
    orders = {order["id"]: order for order in state["orders"]}
    fills = receipt["orders"]
    for fill in fills[:3]:
        order = orders[fill["id"]]
        side = "买入" if order["side"] == "buy" else "卖出"
        prefix = f"{receipt['date']} · {order['symbol']} · {side} {order['qty']} 股"
        if fill["state"] == "filled":
            st.success(
                f"{prefix}已成交 · 每股 {money(fill['price_fen'])} · 费用 {money(sum(fill['fees_fen'].values()))}"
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
    st.subheader("提交委托")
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
        "证券",
        codes,
        format_func=lambda code: f"{companies[code]} · {code}",
        key=symbol_key,
        on_change=reset_limit,
    )
    order_context = context if context and context["symbol"] == symbol else None
    future_context = bool(order_context and order_context["as_of"] > state["day"])
    if future_context:
        st.warning(f"该研究截至 {order_context['as_of']}。先推进到这一天，或解除关联后再委托。")
    elif next_day is None:
        st.caption("行情窗口已结束。")
    quote = snapshot.bar(symbol, day)
    if quote:
        available = next((row["available"] for row in state["positions"] if row["symbol"] == symbol), 0)
        st.html(
            '<div class="jev-order-quote">'
            f"<span>当日收盘 <strong>{money(fen(quote.close))}</strong></span>"
            f"<span>当前可卖 <strong>{available} 股</strong></span></div>"
        )
    else:
        st.caption("当前交易日缺少这只证券的行情。")
    with st.form("order", border=False):
        side = st.radio(
            "方向",
            ["buy", "sell"],
            format_func=lambda value: "买入" if value == "buy" else "卖出",
            horizontal=True,
            key=f"order-side-{account}",
        )
        size, price = st.columns(2)
        quantity = size.number_input(
            "数量（股）",
            min_value=1,
            max_value=10000000,
            value=100,
            step=100,
            key=f"order-qty-{account}",
        )
        limit = price.text_input("限价（元）", value=None, key=limit_key, help="买入上限或卖出下限。")
        st.caption("限价是买入上限或卖出下限。提交后，在下一个交易日开盘撮合。")
        submit = st.form_submit_button(
            "提交模拟委托",
            icon=":material/add:",
            type="primary",
            width="stretch",
            disabled=future_context or next_day is None or quote is None,
        )
    if submit:
        try:
            if not limit:
                raise TradingError("请填写限价。")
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
        st.caption(f"最近提交 {latest['id'][:8]} · {ORDER_STATUS[latest['state']]}")
    if state["orders"] and next_day is not None:
        with st.expander("重复委托"):
            st.caption("相同订单重复提交会返回原单。确需再下同一笔时先点下方按钮。")
            st.button("准备另一笔相同委托", on_click=_prepare_order)


def _show_positions(state: dict):
    if not state["positions"]:
        st.info("暂无持仓。买单成交后，这里显示持有与可卖数量。")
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
            "可卖（股）": st.column_config.NumberColumn(help="已交收且未被卖单冻结的股份"),
            **{
                key: st.column_config.NumberColumn(format="%.2f")
                for key in ("持仓市值（元）", "持仓成本（元）", "浮动盈亏（元）")
            },
        },
    )
    if any(row["qty"] > row["available"] + row["frozen_qty"] for row in state["positions"]):
        st.caption("待交收股份到下一交易日可卖出（T+1）。")


def _show_orders(ledger: Ledger, state: dict, pending: list[dict]):
    if not state["orders"]:
        st.info("暂无订单。提交后可在这里看到等待撮合状态。")
        return
    counts = {status: sum(order["state"] == status for order in state["orders"]) for status in ORDER_STATUS}
    filter_box, guide = st.columns([1, 2], vertical_alignment="center")
    status = filter_box.selectbox(
        "按订单状态筛选",
        ["all", *ORDER_STATUS],
        key=f"order-filter-{state['id']}",
        format_func=lambda item: (
            f"全部订单（{len(state['orders'])}）"
            if item == "all"
            else f"{ORDER_STATUS[item]}（{counts[item]}）"
        ),
    )
    guide.caption("成交价和费用在开盘撮合后写入。撤单或失效原因见表格最后一列。")
    rows = [order for order in state["orders"] if status in ("all", order["state"])]
    if rows:
        show_order_table(rows, show_research=True)
    else:
        st.caption("此状态下暂无订单。")
    if pending:
        choices = {order["id"]: order for order in pending}

        def order_label(order_id: str) -> str:
            order = choices[order_id]
            side = "买入" if order["side"] == "buy" else "卖出"
            return f"{order['symbol']} · {side} {order['qty']} 股 · {order_id[:8]}"

        selection, action = st.columns([2.2, 1], vertical_alignment="bottom")
        cancel_id = selection.selectbox("待撤销订单", list(choices), format_func=order_label)
        if action.button("撤销所选委托", width="stretch"):
            try:
                ledger.cancel(state["id"], cancel_id)
                st.rerun()
            except TradingError as exc:
                st.error(str(exc))
