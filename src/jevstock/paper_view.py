"""Charts and tables shared by the independent account and guided practice."""

import json
from collections import Counter, defaultdict

import altair as alt
import pandas as pd
import streamlit as st

ORDER_STATUS = {"open": "待成交", "filled": "已成交", "cancelled": "已撤销", "expired": "已失效"}
ORDER_COLORS = {"待成交": "#865019", "已成交": "#25634d", "已撤销": "#535e72", "已失效": "#913d44"}
ADVANCE_LABEL = "推进到下一个交易日"


def money(fen: int) -> str:
    return f"¥{fen / 100:,.2f}"


def show_order_table(orders: list[dict], *, show_research: bool = False):
    rows = []
    for order in orders:
        row = {
            "方向": "买入" if order["side"] == "buy" else "卖出",
            "数量（股）": order["qty"],
            "委托日": order["submitted_on"],
            "限价（元）": order["limit_price"] / 100,
            "订单状态": ORDER_STATUS[order["state"]],
            "成交日": order["filled_on"] or "—",
            "成交价（元）": order["fill_price"] / 100 if order["fill_price"] else None,
            "费用（元）": sum(json.loads(order["fee_json"]).values()) / 100 if order["fee_json"] else None,
            "说明": order["reason"] or "—",
        }
        if show_research:
            context = json.loads(order["research_json"]) if order["research_json"] else {}
            row = {"证券": order["symbol"], **row, "关联研究": context.get("run_id", "—")[:8]}
        rows.append(row)
    table = pd.DataFrame(rows).style.map(
        lambda status: f"background-color: {ORDER_COLORS[status]}; color: #ffffff; font-weight: 600",
        subset=["订单状态"],
    )
    st.dataframe(
        table,
        hide_index=True,
        width="stretch",
        column_config={
            key: st.column_config.NumberColumn(format="%.2f")
            for key in ("限价（元）", "成交价（元）", "费用（元）")
        },
    )


def equity_series(state: dict) -> pd.DataFrame:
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
                "成交": f"买入 {daily_fills['buy']} 笔、卖出 {daily_fills['sell']} 笔"
                if daily_fills
                else "无",
                "有成交": bool(daily_fills),
                "当前日": day == state["day"],
            }
        )
    return pd.DataFrame(rows)


def trading_day_axis(days: list[str], *, title: str | None = "交易日") -> alt.X:
    return alt.X(
        "日期:O",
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
    st.subheader("账户曲线")
    mode = st.segmented_control(
        "账户曲线",
        ["权益走势", "回撤"],
        default="权益走势",
        required=True,
        label_visibility="collapsed",
        key=f"{key}-mode",
    )
    drawdown = mode == "回撤"
    amount = "回撤" if drawdown else "权益"
    context = (
        f"回撤 · %　｜　最大回撤 {state['max_drawdown']:.4%}"
        if drawdown
        else "账户权益 · 元　｜　按交易日收盘估值"
    )
    st.html(f'<div class="jev-plot-context">{context}</div>')
    tooltip = [
        alt.Tooltip("日期:N", title="交易日"),
        alt.Tooltip("权益:Q", title="账户权益（元）", format=",.2f"),
        alt.Tooltip("现金:Q", title="现金（元）", format=",.2f"),
        alt.Tooltip("持仓市值:Q", title="持仓市值（元）", format=",.2f"),
        alt.Tooltip("净值:Q", title="相对初始资金（倍）", format=".6f"),
        alt.Tooltip("回撤:Q", title="回撤（%）", format=".4f"),
        alt.Tooltip("成交:N", title="当日成交"),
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
        values.transform_filter(alt.datum["有成交"]).mark_point(size=112, strokeWidth=2, opacity=1),
        values.transform_filter(nearest).mark_point(filled=True, size=76, opacity=1),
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
    legend = '<span class="jev-plot-key" data-kind="trade">成交日</span>'
    legend += '<span class="jev-plot-key" data-kind="today">当前交易日</span>'
    if not drawdown:
        legend += '<span class="jev-plot-key" data-kind="start">初始资金</span>'
    st.html('<div class="jev-plot-legend" aria-label="图例">' + legend + "</div>")
    st.caption("把鼠标移到图内任意交易日，查看权益、现金和成交明细。")
