"""Charts and tables shared by the independent account and guided practice."""

import json
from collections import Counter, defaultdict

import altair as alt
import pandas as pd
import streamlit as st

from .i18n import tr

ORDER_STATUS = {
    "open": ("待成交", "Pending"),
    "filled": ("已成交", "Filled"),
    "cancelled": ("已撤销", "Canceled"),
    "expired": ("已失效", "Expired"),
}
ORDER_COLORS = {"open": "#78501f", "filled": "#24604d", "cancelled": "#525d70", "expired": "#873b47"}
ADVANCE_LABEL = "推进到下一个交易日"


def money(fen: int) -> str:
    return f"¥{fen / 100:,.2f}"


def order_status(state: str) -> str:
    return tr(*ORDER_STATUS[state])


def order_side(side: str) -> str:
    return tr("买入", "Buy") if side == "buy" else tr("卖出", "Sell")


def show_order_table(orders: list[dict], *, show_research: bool = False):
    rows = []
    for order in orders:
        row = {
            "方向": order_side(order["side"]),
            "数量（股）": order["qty"],
            "委托日": order["submitted_on"],
            "限价（元）": order["limit_price"] / 100,
            "订单状态": order_status(order["state"]),
            "成交日": order["filled_on"] or "—",
            "成交价（元）": order["fill_price"] / 100 if order["fill_price"] else None,
            "费用（元）": sum(json.loads(order["fee_json"]).values()) / 100 if order["fee_json"] else None,
            "说明": order["reason"] or "—",
        }
        if show_research:
            context = json.loads(order["research_json"]) if order["research_json"] else {}
            row = {"证券": order["symbol"], **row, "关联研究": context.get("run_id", "—")[:8]}
        rows.append(row)
    colors = {order_status(state): color for state, color in ORDER_COLORS.items()}
    table = pd.DataFrame(rows).style.map(
        lambda status: f"background-color: {colors[status]}; color: #ffffff; font-weight: 600",
        subset=["订单状态"],
    )
    st.dataframe(
        table,
        hide_index=True,
        width="stretch",
        column_config={
            "方向": tr("方向", "Side"),
            "数量（股）": tr("数量（股）", "Shares"),
            "委托日": tr("委托日", "Placed"),
            "订单状态": tr("订单状态", "Status"),
            "成交日": tr("成交日", "Fill date"),
            "说明": tr("说明", "Note"),
            "证券": tr("证券", "Ticker"),
            "关联研究": tr("关联研究", "Research run"),
            **{
                zh: st.column_config.NumberColumn(tr(zh, en), format="%.2f")
                for zh, en in (
                    ("限价（元）", "Limit (CNY)"),
                    ("成交价（元）", "Fill (CNY)"),
                    ("费用（元）", "Fees (CNY)"),
                )
            },
        },
    )


def equity_series(state: dict) -> pd.DataFrame:
    # 图上的买卖标记按实际成交日汇总，与账本的开盘撮合日期一致。
    fills = defaultdict(Counter)
    for order in state["orders"]:
        if order["state"] == "filled":
            fills[order["filled_on"]][order["side"]] += 1
    rows = []
    peak = initial = state["initial_cash"]
    for row in state["equity_history"]:
        day = row["day"]
        if day > state["day"]:
            break
        total = row["total"]
        peak = max(peak, total)
        daily_fills = fills[day]
        rows.append(
            {
                "日期": day,
                "权益": total / 100,
                "初始资金": initial / 100,
                "净值": total / initial,
                "现金": row["cash"] / 100,
                "持仓市值": row["market_value"] / 100,
                "回撤": 100 * (peak - total) / peak,
                "成交": tr(
                    f"买入 {daily_fills['buy']} 笔、卖出 {daily_fills['sell']} 笔",
                    f"Buy: {daily_fills['buy']} · Sell: {daily_fills['sell']}",
                )
                if daily_fills
                else tr("无", "None"),
                "有成交": bool(daily_fills),
                "当前日": day == state["day"],
            }
        )
    return pd.DataFrame(rows)


def trading_day_axis(days: list[str], *, title: str | None, field: str = "日期") -> alt.X:
    return alt.X(
        f"{field}:O",
        title=title,
        sort=days,
        scale=alt.Scale(type="point"),
        axis=alt.Axis(
            labelAngle=0,
            labelOverlap="greedy",
            labelExpr="slice(datum.label, 5)",
            labelFontSize=12,
            labelPadding=10,
            ticks=False,
            domain=False,
            grid=False,
        ),
    )


def show_account_chart(state: dict, *, key: str):
    frame = equity_series(state)
    st.subheader(tr("账户曲线", "Account chart"))
    mode = st.segmented_control(
        tr("账户曲线", "Account chart"),
        ["权益走势", "回撤"],
        format_func=lambda value: tr(value, "Equity" if value == "权益走势" else "Drawdown"),
        default="权益走势",
        required=True,
        label_visibility="collapsed",
        key=f"{key}-mode",
    )
    drawdown = mode == "回撤"
    amount = "回撤" if drawdown else "权益"
    context = (
        tr(
            f"回撤 · %　｜　最大回撤 {state['max_drawdown']:.4%}",
            f"Drawdown · %　｜　Maximum {state['max_drawdown']:.4%}",
        )
        if drawdown
        else tr("账户权益 · 元　｜　按交易日收盘估值", "Equity · CNY　｜　Valued at market close")
    )
    st.html(f'<div class="jev-plot-context">{context}</div>')
    tooltip = [
        alt.Tooltip("日期:N", title=tr("交易日", "Trading date")),
        alt.Tooltip("权益:Q", title=tr("账户权益（元）", "Equity (CNY)"), format=",.2f"),
        alt.Tooltip("现金:Q", title=tr("现金（元）", "Cash (CNY)"), format=",.2f"),
        alt.Tooltip("持仓市值:Q", title=tr("持仓市值（元）", "Holdings (CNY)"), format=",.2f"),
        alt.Tooltip("净值:Q", title=tr("相对初始资金（倍）", "Equity / starting cash"), format=".6f"),
        alt.Tooltip("回撤:Q", title=tr("回撤（%）", "Drawdown (%)"), format=".4f"),
        alt.Tooltip("成交:N", title=tr("当日成交", "Fills")),
    ]
    base = alt.Chart(frame).encode(x=trading_day_axis(frame["日期"].tolist(), title=None))
    values = base.encode(
        y=alt.Y(
            f"{amount}:Q",
            title=None,
            scale=alt.Scale(zero=drawdown),
            axis=alt.Axis(
                format=".4~f" if drawdown else ",.2~f",
                labelFontSize=12,
                labelPadding=10,
                tickCount=4,
                domain=False,
                ticks=False,
                grid=True,
                gridOpacity=0.55,
            ),
        ),
    )
    nearest = alt.selection_point(
        name="accountDate",
        fields=["日期"],
        nearest=True,
        on="pointermove",
        clear="pointerout",
        toggle=False,
        empty=False,
    )
    layers = [
        base.transform_filter(alt.datum["当前日"]).mark_rule(
            color="#8190a5", opacity=0.65, strokeDash=[3, 4]
        ),
        values.mark_line(
            strokeWidth=2.6,
            strokeCap="round",
            strokeJoin="round",
            point=alt.OverlayMarkDef(filled=True, size=24) if len(frame) <= 32 else False,
        ),
        values.mark_point(size=112, strokeWidth=2).encode(
            opacity=alt.when(alt.datum["有成交"]).then(alt.value(1)).otherwise(alt.value(0))
        ),
        values.mark_point(filled=True, size=76).encode(
            opacity=alt.when(nearest).then(alt.value(1)).otherwise(alt.value(0))
        ),
        # No Y encoding: the hit area spans the plot height at each trading date.
        base.mark_rule(color="#8190a5")
        .encode(
            opacity=alt.when(nearest).then(alt.value(0.75)).otherwise(alt.value(0)),
            tooltip=tooltip,
        )
        .add_params(nearest),
    ]
    if not drawdown:
        layers.insert(
            0,
            alt.Chart(pd.DataFrame({"初始资金": [state["initial_cash"] / 100]}))
            .mark_rule(color="#8190a5", opacity=0.65, strokeDash=[5, 4])
            .encode(y=alt.Y("初始资金:Q", title=None, scale=alt.Scale(zero=False))),
        )
    chart = (
        alt.layer(*layers)
        .properties(background="transparent", padding={"top": 9, "right": 12, "bottom": 4, "left": 2})
        .configure_view(stroke=None)
    )
    st.altair_chart(chart, height=260, width="stretch", key=f"{key}-chart")
    legend = f'<span class="jev-plot-key" data-kind="trade">{tr("成交日", "Fill date")}</span>'
    legend += f'<span class="jev-plot-key" data-kind="today">{tr("当前交易日", "Current session")}</span>'
    if not drawdown:
        legend += f'<span class="jev-plot-key" data-kind="start">{tr("初始资金", "Starting cash")}</span>'
    st.html(f'<div class="jev-plot-legend" aria-label="{tr("图例", "Chart legend")}">{legend}</div>')
    st.caption(
        tr("悬停查看任一交易日的权益、现金和成交。", "Hover over a date to see equity, cash and fills.")
    )
