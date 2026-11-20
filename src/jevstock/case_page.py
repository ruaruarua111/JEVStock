"""Keep evidence, paper trading and rule comparison within the selected case."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode

import altair as alt
import pandas as pd
import streamlit as st

from .cases import CASES, Case, TradeSetup, case_signal
from .config import Settings
from .data import SHANGHAI, Snapshot, load_snapshot
from .paper_view import ADVANCE_LABEL, show_account_chart, show_order_table, trading_day_axis
from .replay_page import show_repurchase_replay
from .research import compile_task, latest_workspace_report
from .strategies import compare_rules, completion_signal
from .trading import Ledger, TradingError
from .workspace import show_snapshot_details

CASE_PAGE = "案例演示"
STEPS = {"replay": "公告回放", "trade": "模拟买卖", "rules": "策略对照"}


def show_cases(config: Settings, *, default_case: str = "saic", default_step: str = "replay"):
    st.title(CASE_PAGE)
    st.caption("按历史日期查看回购证据与模拟结果。")
    requested = st.query_params.get("case", st.session_state.get("active-case", default_case))
    slug = st.session_state.get("case-selection", requested)
    options = list(CASES)
    preferences = st.session_state.setdefault("case-preferences", {})
    with st.container(border=True, key="case-controls"):
        left, right = st.columns([3, 2])
        slug = left.selectbox(
            "选择案例",
            options,
            index=options.index(slug) if slug in CASES else 0,
            format_func=lambda key: CASES[key].title,
            key="case-selection",
        )
        st.session_state["active-case"] = slug
        case = CASES[slug]
        dates = [day.isoformat() for day in case.days]
        same_case = slug == requested
        saved_day, saved_step = preferences.get(slug, (None, "replay"))
        requested_day = st.query_params.get("on", saved_day) if same_case else saved_day
        requested_step = (
            st.query_params.get("step", saved_step if saved_day else default_step)
            if same_case
            else saved_step
        )
        day_key, step_key = f"case-date-{slug}", f"case-step-{slug}"
        if day_key not in st.session_state:
            st.session_state[day_key] = (
                requested_day
                if requested_day in dates
                else dates[-1]
                if requested_step in ("trade", "rules") or case.start_on_latest
                else dates[0]
            )
        as_of = date.fromisoformat(right.selectbox("观察日（收盘 15:00）", dates, key=day_key))
        st.caption(f"{case.symbol}　·　{case.purpose}")
    if case.trade:
        if step_key not in st.session_state:
            st.session_state[step_key] = requested_step if requested_step in STEPS else "replay"
        step = st.segmented_control(
            "案例内操作",
            list(STEPS),
            format_func=STEPS.__getitem__,
            key=step_key,
            label_visibility="collapsed",
            required=True,
        )
    else:
        step = "replay"
        st.caption("公告专题 · 资料覆盖时间线与原文，当前未配套已核验的交易日线。")
    preferences[slug] = (as_of.isoformat(), step)
    st.query_params.update(case=slug, on=as_of.isoformat(), step=step)
    if (not same_case or step != "trade") and "demo" in st.query_params:
        del st.query_params["demo"]
    if step == "replay":
        show_repurchase_replay(config, case, as_of)
        if case.trade:
            with st.expander("本案例的模型研究记录"):
                try:
                    data = _market_snapshot(config, case.trade)
                    report = _model_report(config, data, case.symbol, as_of)
                except (ValueError, OSError) as exc:
                    st.caption(f"行情或研究记录暂不可用。{exc}")
                else:
                    if report:
                        st.write(f"已保存的真实核验 · {report['created_at'][:19]} · {report['id'][:8]}")
                        _research_link(data, report)
                    else:
                        st.caption("本机暂无此观察日的真实模型结果，可在研究工作台发起核验。")
                        _research_link(data, as_of=as_of if as_of in data.calendar else None)
        return

    trade = case.trade
    assert trade is not None
    if as_of < trade.signal_day:
        st.info("这个观察日还看不到完成公告。切换到首次可见日后，才能开始模拟或策略对照。")
        st.button(
            f"切到 {trade.signal_day}",
            type="primary",
            on_click=st.session_state.update,
            args=({day_key: trade.signal_day.isoformat()},),
        )
        return
    try:
        snapshot = _market_snapshot(config, trade)
        signal = case_signal(case, snapshot)
    except FileNotFoundError:
        st.info("本机还没有该案例的完整历史行情。准备后刷新页面。")
        st.code(f".venv/bin/python scripts/prepare_real_demo.py --case {slug}", language="bash")
        return
    except (ValueError, OSError, RuntimeError) as exc:
        st.error(f"案例资料未通过核验。{exc}")
        return

    st.caption(f"完成公告首次可见于 {signal['day']} · 信号来自公告原文")
    with st.expander("行情来源与完成公告"):
        show_snapshot_details(snapshot)
        st.link_button("打开完成公告 ↗", signal["source_url"])
    folder = config.runtime / "cases" / slug
    if step == "trade":
        show_case_trading(case, trade, snapshot, signal, folder)
    else:
        result_area = st.container()
        model_based = False
        with st.expander("使用已核验的模型报告"):
            report = _model_report(config, snapshot, case.symbol, as_of)
            if report:
                _research_link(snapshot, report)
            try:
                audited_signal = completion_signal(snapshot, report or {})
                if audited_signal["update_id"] != signal["update_id"]:
                    raise ValueError("报告与本案例引用的完成公告不同。")
            except ValueError as exc:
                st.caption(str(exc))
            else:
                model_based = st.toggle("使用这份报告作为信号", key=f"use-model-{slug}")
        previous = (
            config.runtime / "real-demo/strategies/results.json" if model_based and slug == "saic" else None
        )
        with result_area:
            show_case_rules(
                snapshot,
                audited_signal if model_based else signal,
                folder,
                previous=previous,
                model_based=model_based,
            )


def _market_snapshot(config: Settings, trade: TradeSetup) -> Snapshot:
    return load_snapshot(config.root / "data" / "local" / f"{trade.snapshot_id}.json")


def _model_report(config: Settings, snapshot: Snapshot, symbol: str, as_of: date):
    if as_of not in snapshot.calendar:
        return None
    task = compile_task("整理回购", [symbol], as_of, snapshot)
    return latest_workspace_report(
        config.runtime / "runs",
        snapshot,
        "live",
        task=task,
        completed_only=True,
    )


def _research_link(snapshot: Snapshot, report: dict | None = None, *, as_of: date | None = None):
    query = {"view": "research", "dataset": snapshot.id}
    if report:
        query["run"] = report["id"]
    elif as_of:
        query["as_of"] = as_of.isoformat()
    st.link_button("去研究工作台查看", "?" + urlencode(query))


def show_case_trading(case: Case, trade: TradeSetup, snapshot: Snapshot, signal: dict, folder: Path):
    try:
        ledger = Ledger(folder / "practice.sqlite", snapshot)
        accounts = ledger.accounts()
        account_key = f"practice-{snapshot.id}"
        account = st.session_state.get(account_key, st.query_params.get("demo"))
        ids = [row["id"] for row in accounts]
        if account not in ids:
            account = ids[-1] if ids else None
        if account is None:
            if "demo" in st.query_params:
                del st.query_params["demo"]
            with st.container(border=True, key="case-summary"):
                st.subheader("案例买卖")
                st.caption("从完成公告可见日开始，按预设委托练习买卖 100 股。")
                st.write("起始现金 ¥100,000.00。自填委托可在左侧打开「模拟账户」。")
                if st.button("开始模拟买卖", type="primary"):
                    st.session_state[account_key] = ledger.create_account(case.title, trade.signal_day)
                    st.rerun()
            return
        st.session_state[account_key] = account
        st.query_params["demo"] = account
        state = ledger.state(account)
        day = date.fromisoformat(state["day"])
        next_day = next((value for value in snapshot.calendar if value > day), None)
        orders = sorted(state["orders"], key=lambda order: order["submitted_on"])
        position = next((item for item in state["positions"] if item["symbol"] == case.symbol), {})
        completed = any(order["state"] == "filled" and order["side"] == "sell" for order in orders)
        with st.container(border=True, key="case-summary"):
            st.subheader("案例买卖")
            st.caption("使用预设委托完成一买一卖。自填委托可在左侧打开「模拟账户」。")
            trading_day, next_session, holding, available = st.columns(4)
            trading_day.metric("账户交易日", day.isoformat())
            next_session.metric(
                "下一交易日",
                "—" if completed or next_day is None else next_day.isoformat(),
            )
            holding.metric("持有股数", position.get("qty", 0))
            available.metric("可卖股数", position.get("available", 0))
        with st.container(horizontal=True, vertical_alignment="distribute", gap="small", key="paper-panels"):
            with st.container(border=True, height="stretch", key="paper-chart"):
                show_account_chart(state, key=f"case-paper-{account}")
            card_key = "case-settlement" if completed else "case-stage"
            with st.container(border=True, height="stretch", key=card_key):
                _show_trade_action(ledger, case, signal, state, next_day, orders, position)
        if orders:
            with st.container(border=True, key="case-orders"):
                st.subheader("委托与成交")
                show_order_table(orders)
            with st.expander("账户明细与导出"):
                st.write(
                    f"可用现金 ¥{state['available_cash'] / 100:,.2f}　·　冻结现金 ¥{state['frozen_cash'] / 100:,.2f}"
                )
                st.dataframe(state["cash_events"], hide_index=True)
                st.download_button(
                    "下载案例账本",
                    json.dumps({"signal": signal, "account": state}, ensure_ascii=False, indent=2),
                    f"{snapshot.id}-practice.json",
                    "application/json",
                )
        if len(accounts) > 1:
            with st.expander("恢复本案例的其他练习"):
                choice = st.selectbox(
                    "已保存的练习",
                    ids,
                    index=ids.index(account),
                    key=f"restore-{account}",
                    format_func=lambda value: f"{value[:8]} · 交易日 {accounts[ids.index(value)]['day']}",
                )
                if st.button("切换到所选练习", disabled=choice == account):
                    st.session_state[account_key] = choice
                    st.rerun()
    except (OSError, TradingError, sqlite3.Error) as exc:
        st.error(f"本次账户操作未完成。{exc}")


def _show_trade_action(ledger, case, signal, state, next_day, orders, position):
    trade = case.trade
    assert trade is not None
    account = state["id"]

    def start_again():
        st.session_state[f"practice-{ledger.snapshot.id}"] = ledger.create_account(
            case.title, trade.signal_day
        )
        st.rerun()

    pending = next((order for order in orders if order["state"] == "open"), None)
    filled = [order for order in orders if order["state"] == "filled"]
    if filled and any(order["side"] == "sell" for order in filled) and not position:
        st.subheader("成交结算")
        st.badge("买卖已完成", color="green")
        fees = sum(sum(json.loads(order["fee_json"]).values()) for order in filled)
        pnl = state["cash"] - state["initial_cash"]
        with st.container(key="settlement-result"):
            st.metric("扣费后盈亏", f"¥{pnl / 100:,.2f}", border=True)
        total, cost = st.columns(2)
        total.metric("价差盈亏", f"¥{(pnl + fees) / 100:,.2f}", border=True)
        cost.metric("买卖费用", f"¥{fees / 100:,.2f}", border=True)
        if st.button("再做一次演示"):
            start_again()
        return
    st.subheader("下一步")
    if next_day is None or (orders and orders[-1]["state"] in {"cancelled", "expired"}):
        if next_day is None:
            st.warning("可用行情已用完。")
        else:
            st.warning(orders[-1]["reason"] or "委托已撤销。")
        if st.button("重新开始演示", type="primary"):
            start_again()
        return
    if pending or (position and not position["available"]):
        if pending:
            st.markdown("**等待下一交易日开盘**")
            st.write("推进交易日后，结果表会显示成交价格和费用，或给出未成交原因。")
        else:
            st.markdown("**已买入，等待 T+1**")
            st.write("当天买入的股份要到下一交易日才能卖出。")
        if st.button(
            ADVANCE_LABEL,
            type="primary",
            key="case-advance",
            icon=":material/arrow_forward:",
            width="stretch",
        ):
            ledger.advance(account, f"case-advance-{state['day']}")
            st.rerun()
        if pending and st.button("撤销这笔委托"):
            ledger.cancel(account, pending["id"])
            st.rerun()
        return
    side, label, limit = ("sell", "卖出", trade.sell_limit) if position else ("buy", "买入", trade.buy_limit)
    st.markdown(f"**{label} 100 股**")
    st.write(f"演示限价 ¥{limit} / 股。实际价格在下一交易日开盘撮合时计算。")
    if st.button(f"提交{label}委托", type="primary", width="stretch"):
        ledger.submit(
            account, signal["symbol"], side, 100, limit, f"case-{side}", research=signal["research"]
        )
        st.rerun()


def show_case_rules(
    snapshot: Snapshot,
    signal: dict,
    folder: Path,
    *,
    previous: Path | None = None,
    model_based: bool = False,
):
    st.subheader("比较五种交易规则")
    if model_based:
        st.badge(f"信号来自模型报告 {signal['research']['run_id'][:8]}", color="blue")
    st.caption("用同一段行情比较扣费后结果。每组起始资金相同，比较持有 2、3、4 日、买入持有与持有现金。")
    run_dir = folder / "strategies" / signal["research"]["run_id"]
    report = run_dir / "results.json"
    label = "按模型报告运行规则对照" if model_based else "运行五种规则对照"
    if st.button(label, key=f"rules-run-{signal['research']['run_id']}", type="primary"):
        try:
            with st.spinner("在独立账本中逐日模拟、计算费用与净值…"):
                rows = compare_rules(snapshot, run_dir / "ledger.sqlite", signal)
                result = {
                    "run_at": datetime.now(UTC).isoformat(),
                    "snapshot_sha256": snapshot.digest,
                    "signal": signal,
                    "window": [snapshot.calendar[0].isoformat(), snapshot.calendar[-1].isoformat()],
                    "rows": rows,
                }
                with NamedTemporaryFile(
                    mode="w", encoding="utf-8", dir=run_dir, suffix=".tmp", delete=False
                ) as file:
                    temporary = Path(file.name)
                    try:
                        json.dump(result, file, ensure_ascii=False)
                    except BaseException:
                        file.close()
                        temporary.unlink(missing_ok=True)
                        raise
                try:
                    temporary.replace(report)
                finally:
                    temporary.unlink(missing_ok=True)
        except (OSError, ValueError, sqlite3.Error) as exc:
            st.error(f"本次规则对照未完成。{exc}")
            return
    legacy = False
    if not report.is_file() and previous and previous.is_file():
        report, legacy = previous, True
    if not report.is_file():
        st.info("运行后可比较扣费后的盈亏，也可以查看每条规则的买入日、卖出日和净值。")
        return
    try:
        result = json.loads(report.read_text(encoding="utf-8"))
        if legacy:
            if result["research_id"] != signal["research"]["run_id"]:
                st.caption("先按当前报告运行规则对照，历史账本对应另一份研究报告。")
                return
            result.update(
                signal=signal,
                run_at=result["executed_at"],
                window=[snapshot.calendar[0].isoformat(), snapshot.calendar[-1].isoformat()],
            )
        if (
            result["snapshot_sha256"] != snapshot.digest
            or result["signal"] != signal
            or len(result["rows"]) != 5
        ):
            raise ValueError("已保存记录与当前案例不一致，请重新运行")
        _show_rule_results(result, snapshot.id)
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        st.error(f"无法恢复规则结果。{exc}")


def _show_rule_results(result: dict, snapshot_id: str):
    rows = result["rows"]
    run_id = result["signal"]["research"]["run_id"]
    saved_at = datetime.fromisoformat(result["run_at"]).astimezone(SHANGHAI)
    st.caption(
        f"行情区间 {result['window'][0]} 至 {result['window'][-1]} · 保存于 {saved_at:%Y-%m-%d %H:%M}（上海时间）"
    )
    st.dataframe(
        [
            {
                "规则": row["name"],
                "买入日": next(
                    (order["filled_on"] for order in row["orders"] if order["side"] == "buy"), "—"
                ),
                "卖出日": next(
                    (order["filled_on"] for order in row["orders"] if order["side"] == "sell"), "—"
                ),
                "费用（元）": row["fees_fen"] / 100,
                "扣费后盈亏（元）": row["pnl_fen"] / 100,
                "投入资金收益率": f"{row['deployed_return']:.3%}" if row["deployed_capital_fen"] else "—",
                "账户最大回撤": f"{row['max_drawdown']:.3%}",
            }
            for row in rows
        ],
        hide_index=True,
        width="stretch",
        column_config={
            key: st.column_config.NumberColumn(format="%.2f") for key in ("费用（元）", "扣费后盈亏（元）")
        },
    )
    st.caption("买入持有覆盖整个窗口，持有现金不交易。这里比较同一历史案例下的规则结果。")
    chart = pd.DataFrame(
        {
            "日期": point["day"],
            "相对初始资金（元）": (point["total"] - row["initial_cash_fen"]) / 100,
            "规则": row["name"],
        }
        for row in rows
        for point in row["equity_history"]
    )
    comparison, curves = st.tabs(["扣费后盈亏对照", "逐日权益走势"])
    with comparison:
        totals = pd.DataFrame(
            {
                "规则": row["name"],
                "扣费后盈亏": row["pnl_fen"] / 100,
                "结果": "盈利" if row["pnl_fen"] > 0 else "亏损" if row["pnl_fen"] < 0 else "持平",
            }
            for row in rows
        )
        bars = (
            alt.Chart(totals)
            .mark_bar(cornerRadiusEnd=5)
            .encode(
                x=alt.X("扣费后盈亏:Q", title="扣费后盈亏（元）", axis=alt.Axis(tickCount=8)),
                y=alt.Y(
                    "规则:N",
                    sort=totals["规则"].tolist(),
                    title=None,
                    axis=alt.Axis(labelOverlap=False, labelFontSize=12, labelLimit=185),
                ),
                color=alt.Color(
                    "结果:N",
                    scale=alt.Scale(domain=["盈利", "亏损", "持平"], range=["#238264", "#b0574a", "#758097"]),
                    legend=alt.Legend(title=None, orient="bottom"),
                ),
                tooltip=[
                    alt.Tooltip("规则:N"),
                    alt.Tooltip("扣费后盈亏:Q", title="净盈亏（元）", format=".2f"),
                ],
            )
        )
        zero = alt.Chart(pd.DataFrame({"零": [0]})).mark_rule(opacity=0.55).encode(x="零:Q")
        st.altair_chart(bars + zero, height=250, width="stretch", key=f"rule-bars-{run_id}")
    with curves:
        lines = (
            alt.Chart(chart)
            .mark_line(point=True)
            .encode(
                x=trading_day_axis(sorted(chart["日期"].unique().tolist())),
                y=alt.Y("相对初始资金（元）:Q"),
                color=alt.Color("规则:N", legend=alt.Legend(orient="bottom")),
                tooltip=[
                    alt.Tooltip("日期:N", title="交易日"),
                    alt.Tooltip("规则:N"),
                    alt.Tooltip("相对初始资金（元）:Q", format=".2f"),
                ],
            )
        )
        st.altair_chart(lines, height=285, width="stretch", key=f"rule-curves-{run_id}")
    with st.expander("逐笔成交与完整结果"):
        by_name = {row["name"]: row for row in rows}
        selected = st.selectbox("查看哪条规则", list(by_name), key=f"rule-detail-{run_id}")
        if by_name[selected]["orders"]:
            show_order_table(by_name[selected]["orders"])
        else:
            st.write("持有现金基准没有委托。")
        st.download_button(
            "下载规则结果与独立账本",
            json.dumps(result, ensure_ascii=False, indent=2),
            f"{snapshot_id}-strategies.json",
            "application/json",
            key=f"rules-download-{run_id}",
        )
