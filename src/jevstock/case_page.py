"""Keep evidence, paper trading and rule comparison within the selected case."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

import altair as alt
import pandas as pd
import streamlit as st

from .cases import CASES, Case, TradeSetup, case_signal
from .config import Settings
from .data import SHANGHAI, Snapshot, load_snapshot
from .i18n import app_url, localized_key, tr
from .paper_view import ADVANCE_LABEL, show_account_chart, show_order_table, trading_day_axis
from .presentation import show_section_intro
from .replay_page import show_repurchase_replay
from .research import compile_task, latest_workspace_report
from .strategies import compare_rules, completion_signal
from .trading import Ledger, TradingError
from .workspace import show_snapshot_details

CASE_PAGE = "案例演示"
STEPS = {
    "replay": ("公告回放", "Filing replay"),
    "trade": ("模拟买卖", "Guided trades"),
    "rules": ("策略对照", "Strategy comparison"),
}
STEP_DESCRIPTIONS = {
    "replay": (
        "按观察日查看当时已披露的公告，核对本轮回购进度和原文。",
        "See which filings were available on the replay date and check the buyback status against the source text.",
    ),
    "trade": (
        "用案例的历史行情演练一买一卖，查看可卖数量、成交和费用。",
        "Use the case's historical prices to practice a buy and a sell and check settlement, fills and fees.",
    ),
    "rules": (
        "在同一段历史行情中比较五种规则的交易、扣费后盈亏和权益走势。",
        "Compare trades, net results and equity across five rules using the same historical prices.",
    ),
}
CASE_TITLES_EN = {
    "saic": "SAIC Motor · Third buyback",
    "wuxi-second": "WuXi AppTec · Second buyback in 2024",
    "wuxi-third": "WuXi AppTec · Third buyback in 2024",
    "haier": "Haier Smart Home · 2025–2026 buyback plans",
}
RULE_NAMES_EN = {
    "完成公告-持有2日": "Hold 2 sessions",
    "完成公告-持有3日": "Hold 3 sessions",
    "完成公告-持有4日": "Hold 4 sessions",
    "窗口买入持有": "Buy and hold",
    "持有现金": "Cash only",
}


def _request_case_scroll():
    st.session_state["reset-case-scroll"] = True


def show_cases(config: Settings, *, default_case: str = "saic", default_step: str = "replay"):
    st.title(tr(CASE_PAGE, "Case Demos"))
    requested = st.query_params.get("case", st.session_state.get("active-case", default_case))
    case_key = localized_key("case-selection")
    slug = st.session_state.get(case_key, requested)
    options = list(CASES)
    preferences = st.session_state.setdefault("case-preferences", {})
    with st.container(border=True, gap="small", key="case-controls"):
        with st.container(key="case-filters"):
            left, right = st.columns([3, 2])
            slug = left.selectbox(
                tr("回购案例", "Buyback case"),
                options,
                index=options.index(slug) if slug in CASES else 0,
                format_func=lambda key: tr(CASES[key].title, CASE_TITLES_EN[key]),
                key=case_key,
                on_change=_request_case_scroll,
            )
            st.session_state["active-case"] = slug
            case = CASES[slug]
            dates = [day.isoformat() for day in case.days]
            same_case = slug == requested
            # URL 里的日期和步骤属于链接中的案例。切换案例时恢复各自的选择。
            saved_day, saved_step = preferences.get(slug, (None, "replay"))
            requested_day = st.query_params.get("on", saved_day) if same_case else saved_day
            requested_step = (
                st.query_params.get("step", saved_step if saved_day else default_step)
                if same_case
                else saved_step
            )
            day_key, step_key = f"case-date-{slug}", localized_key(f"case-step-{slug}")
            if day_key not in st.session_state:
                st.session_state[day_key] = (
                    requested_day
                    if requested_day in dates
                    else dates[-1]
                    if requested_step in ("trade", "rules") or case.start_on_latest
                    else dates[0]
                )
            as_of = date.fromisoformat(
                right.selectbox(
                    tr("观察日（收盘 15:00）", "Replay date (15:00 close)"),
                    dates,
                    key=day_key,
                    on_change=_request_case_scroll,
                )
            )
        with st.container(key="case-actions"):
            if case.trade:
                if step_key not in st.session_state:
                    st.session_state[step_key] = requested_step if requested_step in STEPS else "replay"
                step = st.segmented_control(
                    tr("案例内容", "Case view"),
                    list(STEPS),
                    format_func=lambda key: tr(*STEPS[key]),
                    key=step_key,
                    required=True,
                    width="stretch",
                    wrap=False,
                    on_change=_request_case_scroll,
                )
            else:
                step = "replay"
                st.badge(tr("公告专题", "Filings only"), color="blue")
    if st.session_state.pop("reset-case-scroll", False):
        # Include the current selection so the client runs this after each change.
        st.html(
            f"""<script>
            requestAnimationFrame(() => document.querySelector('[data-testid="stMain"]')
                ?.scrollTo({{top: 0, behavior: 'instant'}}));
            </script><!-- {slug}/{as_of}/{step} -->""",
            unsafe_allow_javascript=True,
        )
    description = (
        tr(*STEP_DESCRIPTIONS[step]) if case.trade else tr(case.purpose, STEP_DESCRIPTIONS["replay"][1])
    )
    show_section_intro(tr(*STEPS[step]), f"{case.symbol} · {description}")
    preferences[slug] = (as_of.isoformat(), step)
    st.query_params.update(case=slug, on=as_of.isoformat(), step=step)
    if (not same_case or step != "trade") and "demo" in st.query_params:
        del st.query_params["demo"]
    if step == "replay":
        show_repurchase_replay(config, case, as_of)
        if case.trade:
            with st.expander(tr("本案例的模型研究记录", "Saved research for this case")):
                try:
                    data = _market_snapshot(config, case.trade)
                    report = _model_report(config, data, case.symbol, as_of)
                except (ValueError, OSError) as exc:
                    st.caption(f"行情或研究记录暂不可用。{exc}")
                else:
                    if report:
                        st.write(
                            tr(
                                f"已保存的真实核验 · {report['created_at'][:19]} · {report['id'][:8]}",
                                f"Verified live run · {report['created_at'][:19]} · {report['id'][:8]}",
                            )
                        )
                        _research_link(data, report)
                    elif as_of in data.calendar:
                        st.caption(
                            tr(
                                "本机暂无此观察日的真实模型报告。",
                                "No local live report for this replay date.",
                            )
                        )
                        _research_link(data, as_of=as_of)
                    else:
                        st.caption(
                            tr(
                                f"观察日 {as_of} 不在此行情资料的交易日历中"
                                f"（{data.calendar[0]} 至 {data.calendar[-1]}）。当日公告可在本页回放。",
                                f"{as_of} is outside the trading calendar for this dataset "
                                f"({data.calendar[0]} to {data.calendar[-1]}). You can replay its filings here.",
                            )
                        )
        return

    trade = case.trade
    assert trade is not None
    if as_of < trade.signal_day:
        st.info(
            tr(
                "完成公告从下方日期起可用于模拟和策略对照。",
                "Guided trading and strategies start on the first visible date below.",
            )
        )
        st.button(
            tr(f"切到 {trade.signal_day}", f"Go to {trade.signal_day}"),
            type="primary",
            on_click=st.session_state.update,
            args=({day_key: trade.signal_day.isoformat(), "reset-case-scroll": True},),
        )
        return
    try:
        snapshot = _market_snapshot(config, trade)
        signal = case_signal(case, snapshot)
    except FileNotFoundError:
        st.info(
            tr("准备该案例的历史行情后刷新。", "Prepare the historical prices for this case, then refresh.")
        )
        st.code(f".venv/bin/python scripts/prepare_real_demo.py --case {slug}", language="bash")
        return
    except (ValueError, OSError, RuntimeError) as exc:
        st.error(f"案例资料未通过核验。{exc}")
        return

    st.caption(
        tr(
            f"完成公告首次可见于 {signal['day']} · 信号来自公告原文",
            f"Source completion filing first visible {signal['day']}",
        )
    )
    with st.expander(tr("行情来源与完成公告", "Market sources and completion filing")):
        show_snapshot_details(snapshot)
        st.link_button(
            tr("打开完成公告", "Open completion filing"), signal["source_url"], icon=":material/open_in_new:"
        )
    folder = config.runtime / "cases" / slug
    if step == "trade":
        show_case_trading(case, trade, snapshot, signal, folder)
    else:
        result_area = st.container()
        model_based = False
        with st.expander(tr("使用已核验的模型报告", "Use a verified model report")):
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
                model_based = st.toggle(
                    tr("使用这份报告作为信号", "Use this report as the signal"), key=f"use-model-{slug}"
                )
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
    # 只取本案例、当前观察日已经完成的真实报告。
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
    st.link_button(tr("去研究工作台查看", "Open Research Workbench"), app_url(**query))


def show_case_trading(case: Case, trade: TradeSetup, snapshot: Snapshot, signal: dict, folder: Path):
    try:
        # 案例练习单独存账本，可以从信号日重开，独立账户的委托仍归原账户。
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
                st.subheader(tr("案例买卖", "Guided trade"))
                st.caption(
                    tr(
                        "从完成公告可见日开始，按预设限价练习买卖 100 股。",
                        "Buy and sell 100 shares using preset limits from the first visible date.",
                    )
                )
                st.write(
                    tr(
                        "起始现金 ¥100,000.00。自填委托请用「模拟账户」。",
                        "Starting cash ¥100,000.00. Use Paper Accounts to set your own orders.",
                    )
                )
                if st.button(tr("开始模拟买卖", "Start guided trade"), type="primary"):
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
            st.subheader(tr("案例买卖", "Guided trade"))
            st.caption(tr("用预设委托完成一买一卖。", "Follow the preset order to buy and sell once."))
            trading_day, next_session, holding, available = st.columns(4)
            trading_day.metric(tr("账户交易日", "Current session"), day.isoformat())
            next_session.metric(
                tr("下一交易日", "Next session"),
                "—" if completed or next_day is None else next_day.isoformat(),
            )
            holding.metric(tr("持有股数", "Shares held"), position.get("qty", 0))
            available.metric(tr("可卖股数", "Sellable shares"), position.get("available", 0))
        with st.container(horizontal=True, vertical_alignment="distribute", gap="small", key="paper-panels"):
            with st.container(border=True, height="stretch", key="paper-chart"):
                show_account_chart(state, key=f"case-paper-{account}")
            card_key = "case-settlement" if completed else "case-stage"
            with st.container(border=True, height="stretch", key=card_key):
                _show_trade_action(ledger, case, signal, state, next_day, orders, position)
        if orders:
            with st.container(border=True, key="case-orders"):
                st.subheader(tr("委托与成交", "Orders and fills"))
                show_order_table(orders)
            with st.expander(tr("账户明细与导出", "Account details and export")):
                st.write(
                    f"可用现金 ¥{state['available_cash'] / 100:,.2f}　·　冻结现金 ¥{state['frozen_cash'] / 100:,.2f}"
                )
                st.dataframe(state["cash_events"], hide_index=True)
                st.download_button(
                    tr("下载案例账本", "Download case ledger"),
                    json.dumps({"signal": signal, "account": state}, ensure_ascii=False, indent=2),
                    f"{snapshot.id}-practice.json",
                    "application/json",
                )
        if len(accounts) > 1:
            with st.expander(tr("恢复本案例的其他练习", "Restore another practice run")):
                choice = st.selectbox(
                    tr("已保存的练习", "Saved practice runs"),
                    ids,
                    index=ids.index(account),
                    key=f"restore-{account}",
                    format_func=lambda value: f"{value[:8]} · 交易日 {accounts[ids.index(value)]['day']}",
                )
                if st.button(tr("切换到所选练习", "Open selected practice"), disabled=choice == account):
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
        st.subheader(tr("成交结算", "Settlement"))
        st.badge(tr("买卖已完成", "Trade complete"), color="green")
        fees = sum(sum(json.loads(order["fee_json"]).values()) for order in filled)
        pnl = state["cash"] - state["initial_cash"]
        with st.container(key="settlement-result"):
            st.metric(tr("扣费后盈亏", "Net P&L"), f"¥{pnl / 100:,.2f}", border=True)
        total, cost = st.columns(2)
        total.metric(tr("价差盈亏", "Gross P&L"), f"¥{(pnl + fees) / 100:,.2f}", border=True)
        cost.metric(tr("买卖费用", "Fees"), f"¥{fees / 100:,.2f}", border=True)
        if st.button(tr("再做一次演示", "Start another practice run")):
            start_again()
        return
    st.subheader(tr("下一步", "Next step"))
    if next_day is None or (orders and orders[-1]["state"] in {"cancelled", "expired"}):
        if next_day is None:
            st.warning("可用行情已用完。")
        else:
            st.warning(orders[-1]["reason"] or "委托已撤销。")
        if st.button(tr("重新开始演示", "Restart practice"), type="primary"):
            start_again()
        return
    # 有委托就推进开盘撮合。已买入且不可卖时，也先推进一天满足 T+1。
    if pending or (position and not position["available"]):
        if pending:
            st.markdown(tr("**等待下一交易日开盘**", "**Waiting for the next open**"))
            st.write(
                tr(
                    "推进后查看成交价、费用或未成交原因。",
                    "Advance to see the fill price, fees or rejection reason.",
                )
            )
        else:
            st.markdown(tr("**已买入，等待 T+1**", "**Bought, awaiting T+1**"))
            st.write(tr("下一交易日起可卖出。", "Shares become sellable next session."))
        if st.button(
            tr(ADVANCE_LABEL, "Advance one session"),
            type="primary",
            key="case-advance",
            icon=":material/arrow_forward:",
            width="stretch",
        ):
            ledger.advance(account, f"case-advance-{state['day']}")
            st.rerun()
        if pending and st.button(tr("撤销这笔委托", "Cancel this order")):
            ledger.cancel(account, pending["id"])
            st.rerun()
        return
    side, label, limit = ("sell", "卖出", trade.sell_limit) if position else ("buy", "买入", trade.buy_limit)
    side_en = "Sell" if side == "sell" else "Buy"
    st.markdown(tr(f"**{label} 100 股**", f"**{side_en} 100 shares**"))
    st.write(
        tr(
            f"演示限价 ¥{limit} / 股。实际价格在下一交易日开盘撮合时计算。",
            f"Preset limit ¥{limit} per share. The order is matched at the next open.",
        )
    )
    if st.button(tr(f"提交{label}委托", f"Place {side_en.lower()} order"), type="primary", width="stretch"):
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
    st.subheader(tr("比较五种交易规则", "Compare five trading rules"))
    if model_based:
        st.badge(f"信号来自模型报告 {signal['research']['run_id'][:8]}", color="blue")
    st.caption(
        tr(
            "用同一段行情比较扣费后结果。每组起始资金相同，比较持有 2、3、4 日、买入持有与持有现金。",
            "Compare 2-, 3-, and 4-session holds, buy and hold, and cash over the same dates and starting cash.",
        )
    )
    # 原文和模型报告各有信号编号，策略账本与结果按编号分别保存。
    run_dir = folder / "strategies" / signal["research"]["run_id"]
    report = run_dir / "results.json"
    label = (
        tr("按模型报告运行规则对照", "Compare using the model report")
        if model_based
        else tr("运行五种规则对照", "Run five-rule comparison")
    )
    if st.button(label, key=f"rules-run-{signal['research']['run_id']}", type="primary"):
        try:
            with st.spinner(tr("在独立账本中逐日模拟、计算费用与净值…", "Simulating trades and fees…")):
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
        st.info(
            tr(
                "运行后可比较扣费后的盈亏，也可以查看每条规则的买入日、卖出日和净值。",
                "Run the comparison to see each rule's trade dates, net profit or loss, and equity.",
            )
        )
        return
    try:
        result = json.loads(report.read_text(encoding="utf-8"))
        if legacy:
            # 旧脚本的结果以研究编号关联。匹配后再补上当前页面要显示的字段。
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
    names = {row["name"]: tr(row["name"], RULE_NAMES_EN.get(row["name"], row["name"])) for row in rows}
    rule_title = tr("规则", "Rule")
    net_pnl = tr("扣费后盈亏（元）", "Net P&L (CNY)")
    trading_date = tr("交易日", "Trading date")
    equity_change = tr("相对初始资金（元）", "Change from starting cash (CNY)")
    run_id = result["signal"]["research"]["run_id"]
    saved_at = datetime.fromisoformat(result["run_at"]).astimezone(SHANGHAI)
    start, end = result["window"][0], result["window"][-1]
    st.caption(
        tr(
            f"行情区间 {start} 至 {end} · 保存于 {saved_at:%Y-%m-%d %H:%M}（上海时间）",
            f"Market window {start} to {end} · Saved {saved_at:%Y-%m-%d %H:%M} (Shanghai time)",
        )
    )
    st.dataframe(
        [
            {
                "规则": names[row["name"]],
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
            "规则": rule_title,
            "买入日": tr("买入日", "Buy date"),
            "卖出日": tr("卖出日", "Sell date"),
            "费用（元）": st.column_config.NumberColumn(tr("费用（元）", "Fees (CNY)"), format="%.2f"),
            "扣费后盈亏（元）": st.column_config.NumberColumn(net_pnl, format="%.2f"),
            "投入资金收益率": tr("投入资金收益率", "Return on deployed cash"),
            "账户最大回撤": tr("账户最大回撤", "Max drawdown"),
        },
    )
    st.caption(
        tr(
            "买入持有覆盖整个窗口，持有现金不交易。这里比较同一历史案例下的规则结果。",
            "Buy and hold covers the full window. Cash only places no orders.",
        )
    )
    chart = pd.DataFrame(
        {
            "日期": point["day"],
            "相对初始资金（元）": (point["total"] - row["initial_cash_fen"]) / 100,
            "规则": names[row["name"]],
        }
        for row in rows
        for point in row["equity_history"]
    )
    comparison, curves = st.tabs([tr("扣费后盈亏对照", "Net P&L"), tr("逐日权益走势", "Daily equity")])
    with comparison:
        profit, loss, flat = tr("盈利", "Profit"), tr("亏损", "Loss"), tr("持平", "Break-even")
        totals = pd.DataFrame(
            {
                "规则": names[row["name"]],
                "扣费后盈亏": row["pnl_fen"] / 100,
                "结果": profit if row["pnl_fen"] > 0 else loss if row["pnl_fen"] < 0 else flat,
            }
            for row in rows
        )
        bars = (
            alt.Chart(totals)
            .mark_bar(cornerRadiusEnd=5)
            .encode(
                x=alt.X("扣费后盈亏:Q", title=net_pnl, axis=alt.Axis(tickCount=8)),
                y=alt.Y(
                    "规则:N",
                    sort=totals["规则"].tolist(),
                    title=None,
                    axis=alt.Axis(labelOverlap=False, labelFontSize=12, labelLimit=185),
                ),
                color=alt.Color(
                    "结果:N",
                    scale=alt.Scale(domain=[profit, loss, flat], range=["#238264", "#b0574a", "#758097"]),
                    legend=alt.Legend(title=None, orient="bottom"),
                ),
                tooltip=[
                    alt.Tooltip("规则:N", title=rule_title),
                    alt.Tooltip("扣费后盈亏:Q", title=net_pnl, format=".2f"),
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
                x=trading_day_axis(sorted(chart["日期"].unique()), title=trading_date),
                y=alt.Y("相对初始资金（元）:Q", title=equity_change),
                color=alt.Color(
                    "规则:N", sort=list(names.values()), legend=alt.Legend(title=rule_title, orient="bottom")
                ),
                tooltip=[
                    alt.Tooltip("日期:N", title=trading_date),
                    alt.Tooltip("规则:N", title=rule_title),
                    alt.Tooltip("相对初始资金（元）:Q", title=equity_change, format=".2f"),
                ],
            )
        )
        st.altair_chart(lines, height=285, width="stretch", key=f"rule-curves-{run_id}")
    with st.expander(tr("逐笔成交与完整结果", "Fills and full results")):
        by_name = {row["name"]: row for row in rows}
        selected = st.selectbox(
            tr("查看哪条规则", "Trading rule"),
            list(by_name),
            format_func=names.__getitem__,
            key=f"rule-detail-{run_id}",
        )
        if by_name[selected]["orders"]:
            show_order_table(by_name[selected]["orders"])
        else:
            st.write(tr("持有现金基准没有委托。", "The cash-only rule places no orders."))
        st.download_button(
            tr("下载规则结果与独立账本", "Download rule results and ledgers"),
            json.dumps(result, ensure_ascii=False, indent=2),
            f"{snapshot_id}-strategies.json",
            "application/json",
            key=f"rules-download-{run_id}",
        )
