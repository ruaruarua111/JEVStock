"""Event-decision workspace. All business operations go through the HTTP API."""

from __future__ import annotations

import base64
import json
import uuid
from datetime import date, timedelta
from hashlib import sha256

import altair as alt
import pandas as pd
import streamlit as st

from .api_client import APIClient, APIError
from .i18n import tr
from .paper_view import show_account_chart, show_order_table, trading_day_axis

HUB_PAGE = "事件决策"


def _actions():
    return {
        "buy": tr("买入", "Buy"),
        "sell": tr("卖出", "Sell"),
        "hold": tr("持有", "Hold"),
        "skip": tr("跳过", "Skip"),
    }


def _remember_job(client, job):
    result = job.get("result", {})
    if job["kind"] == "research":
        st.session_state.setdefault("hub-research", {})[result["dataset_key"]] = result
    elif job["kind"] == "backtest":
        result = client.get(f"/backtests/{result['backtest_id']}")
        st.session_state.setdefault("hub-backtests", {})[result["dataset_key"]] = result
    elif job["kind"] == "collection":
        st.session_state["hub-next-dataset"] = result["key"]
    st.session_state["hub-last-job"] = job


@st.fragment(run_every="2s")
def _show_job(client):
    key = st.session_state.get("hub-active-job")
    if not key:
        return
    try:
        row = client.get(f"/jobs/{key}")
    except APIError as exc:
        st.warning(str(exc))
        return
    with st.container(border=True):
        st.caption(tr("后台任务", "Background job") + f" · {key[:10]} · {row['stage']}")
        if row["total"]:
            st.progress(min(row["processed"] / row["total"], 1))
        else:
            st.info(
                tr(
                    "任务排队或模型处理中，切换页面不会重跑。",
                    "Queued or processing. Switching views does not restart the job.",
                )
            )
        if row["status"] in {"succeeded", "failed", "interrupted"}:
            if row["status"] == "succeeded":
                _remember_job(client, row)
            else:
                st.session_state["hub-last-job"] = row
            st.session_state.pop("hub-active-job", None)
            st.session_state.pop("hub-job-intent", None)
            st.rerun()


def _submit(client, path, payload):
    signature = sha256(json.dumps([path, payload], sort_keys=True, default=str).encode()).hexdigest()
    intent = st.session_state.get("hub-job-intent")
    if not intent or intent["signature"] != signature:
        intent = {"signature": signature, "key": uuid.uuid4().hex}
        st.session_state["hub-job-intent"] = intent
    payload["request_key"] = intent["key"]
    row = client.post(path, payload)
    st.session_state["hub-active-job"] = row["id"]
    st.rerun()


def _data_page(client, summaries, selected):
    if selected:
        st.write(tr("当前资料", "Current dataset"), selected["description"])
        for warning in selected["warnings"]:
            st.warning(warning)
        if selected["unreviewed_bars"]:
            st.warning(
                tr(
                    "部分行情的历史市场状态待核验；可研究公告，交易和回测暂受限制。",
                    "Some historical market flags need review. Research is available; trading is restricted.",
                )
            )
        with st.expander(tr("导出资料与核验后重新导入", "Export and reimport reviewed data")):
            st.caption(
                tr(
                    "核对来源后修改未知字段，并在 source_note 记录依据。重新导入会生成新版本，不覆盖旧资料和账户。",
                    "Verify unknown fields against sources and record evidence in source_note. Reimport creates a new version.",
                )
            )
            snapshot = client.get(f"/datasets/{selected['key']}/snapshot")
            st.download_button(
                tr("下载资料 JSON", "Download dataset JSON"),
                json.dumps(snapshot, ensure_ascii=False, indent=2),
                file_name=f"{selected['id']}.json",
            )
    method = st.radio(
        tr("资料来源", "Data source"),
        ["json", "csv", "pdf", "online", "merge"],
        format_func=lambda x: {
            "json": tr("快照 JSON", "Snapshot JSON"),
            "csv": tr("CSV 资料包", "CSV bundle"),
            "pdf": tr("公告 PDF", "Announcement PDFs"),
            "online": tr("联网获取", "Collect online"),
            "merge": tr("合并资料", "Merge datasets"),
        }[x],
        horizontal=True,
    )
    saved = None
    if method == "json":
        file = st.file_uploader(tr("上传完整快照", "Upload a complete snapshot"), type=["json"])
        if st.button(tr("校验并导入", "Validate and import"), disabled=file is None):
            saved = client.post("/dataset-imports", {"snapshot": json.loads(file.getvalue())})
    elif method == "csv":
        manifest = st.file_uploader("manifest.json", type=["json"], key="hub-csv-manifest")
        docs = st.file_uploader("announcements.csv", type=["csv"])
        bars = st.file_uploader("bars.csv", type=["csv"])
        if st.button(tr("校验并导入", "Validate and import"), disabled=not all([manifest, docs, bars])):
            saved = client.post(
                "/dataset-imports/csv",
                {
                    "manifest": json.loads(manifest.getvalue()),
                    "announcements": docs.getvalue().decode("utf-8-sig"),
                    "bars": bars.getvalue().decode("utf-8-sig"),
                },
            )
    elif method == "pdf":
        st.caption(
            tr(
                "清单提供公司、交易日历和行情，元数据以 PDF 文件名为键，包含 id、symbol、role、title、published_at、precision、source_url。",
                "The manifest supplies companies, calendar and prices. Metadata is keyed by PDF filename and contains the announcement fields.",
            )
        )
        manifest = st.file_uploader(
            tr("资料清单 JSON", "Dataset manifest JSON"), type=["json"], key="hub-pdf-manifest"
        )
        metadata = st.file_uploader(
            tr("公告元数据 JSON", "Announcement metadata JSON"), type=["json"], key="hub-pdf-metadata"
        )
        files = st.file_uploader(tr("公告原件", "Original PDFs"), type=["pdf"], accept_multiple_files=True)
        if st.button(tr("提取并导入", "Extract and import"), disabled=not all([manifest, metadata, files])):
            mapping = json.loads(metadata.getvalue())
            saved = client.post(
                "/dataset-imports/pdf",
                {
                    "manifest": json.loads(manifest.getvalue()),
                    "files": [
                        {
                            "metadata": mapping[file.name],
                            "data_base64": base64.b64encode(file.getvalue()).decode(),
                        }
                        for file in files
                    ],
                },
            )
    elif method == "merge":
        options = [s["key"] for s in summaries if not selected or s["key"] != selected["key"]]
        if selected and options:
            right = st.selectbox(
                tr("补充资料", "Additional dataset"),
                options,
                format_func=lambda k: next(s["id"] for s in summaries if s["key"] == k),
            )
            if st.button(tr("校验并生成合并版本", "Validate and create merged version")):
                saved = client.post("/datasets/merge", {"left": selected["key"], "right": right})
        else:
            st.info(
                tr(
                    "至少需要两份资料。冲突不会自动覆盖。",
                    "At least two datasets are needed. Conflicts are never overwritten.",
                )
            )
    else:
        st.caption(
            tr(
                "按选定公司池查询公告目录与原文，核对两家历史行情。未核验的历史状态保留为 null，阻断交易。",
                "Collect disclosures and reconcile two quote sources. Unknown historical market flags remain null and block trading.",
            )
        )
        symbols = st.text_input(
            tr("证券代码，用英文逗号分隔", "Symbols, comma separated"),
            ",".join(c["symbol"] for c in selected["companies"]) if selected else "",
        )
        left, right = st.columns(2)
        start = left.date_input(
            tr("查询开始日", "Start"),
            value=date.fromisoformat(selected["sessions"][0])
            if selected
            else date.today() - timedelta(days=60),
        )
        end = right.date_input(
            tr("查询结束日", "End"),
            value=date.fromisoformat(selected["sessions"][-1]) if selected else date.today(),
        )
        lookback = st.number_input(tr("方案回溯天数", "Plan lookback days"), 0, 730, 400)
        warmup = st.number_input(tr("预热交易日数", "Warm-up sessions"), 2, 250, 21)
        st.caption(
            tr(
                "AI 辅助搜索尚未配置，当前使用定向来源采集。",
                "AI search is not configured; collection uses source adapters.",
            )
        )
        if st.button(
            tr("联网获取", "Collect online"),
            type="primary",
            disabled=bool(st.session_state.get("hub-active-job")),
        ):
            _submit(
                client,
                "/collections",
                {
                    "symbols": [s.strip() for s in symbols.split(",") if s.strip()],
                    "start": str(start),
                    "end": str(end),
                    "lookback_days": lookback,
                    "warmup_sessions": warmup,
                },
            )
    if saved:
        st.session_state["hub-next-dataset"] = saved["key"]
        st.success(
            tr("资料已保存为独立版本。刷新后可选择。", "Saved as a separate version. Refresh to select it.")
        )
        st.button(tr("使用这份资料", "Use this dataset"), on_click=lambda: None)


def _parameters(defaults):
    values = dict(defaults)
    with st.expander(tr("策略参数", "Strategy parameters")):
        a, b = st.columns(2)
        values["trend_window"] = a.number_input(
            tr("均线窗口", "Trend window"), 2, 250, int(values["trend_window"])
        )
        values["volatility_window"] = b.number_input(
            tr("波动窗口", "Volatility window"), 2, 250, int(values["volatility_window"])
        )
        values["daily_risk_budget"] = (
            a.number_input(
                tr("日波动预算（%）", "Daily volatility budget (%)"),
                0.01,
                10.0,
                values["daily_risk_budget"] * 100,
            )
            / 100
        )
        values["max_position"] = (
            b.number_input(
                tr("单证券仓位上限（%）", "Per-symbol cap (%)"), 1.0, 100.0, values["max_position"] * 100
            )
            / 100
        )
        values["max_exposure"] = (
            a.number_input(
                tr("总仓位上限（%）", "Total exposure cap (%)"), 1.0, 100.0, values["max_exposure"] * 100
            )
            / 100
        )
        values["stop_loss"] = (
            b.number_input(tr("止损幅度（%）", "Stop loss (%)"), 1.0, 99.0, values["stop_loss"] * 100) / 100
        )
        values["max_event_age"] = a.number_input(
            tr("事件有效交易日", "Event age in sessions"), 1, 500, int(values["max_event_age"])
        )
    return values


def _decision_table(result):
    actions = _actions()
    action_col = tr("动作", "Action")
    rows = [
        {
            tr("证券", "Symbol"): r["symbol"],
            action_col: actions[r["action"]],
            tr("数量（股）", "Quantity"): r["quantity"],
            tr("限价（元）", "Limit (CNY)"): r["limit"],
            tr("依据／未通过条件", "Reasons"): "；".join(r["reasons"]),
        }
        for r in result["decisions"]
    ]
    frame = pd.DataFrame(rows)
    colors = {
        actions[k]: color
        for k, color in {"buy": "#e6f2e9", "sell": "#f7e9e7", "hold": "#e8effb", "skip": "#f8f0dc"}.items()
    }
    st.dataframe(
        frame.style.map(lambda x: f"background-color:{colors[x]};color:#203040", subset=[action_col]),
        hide_index=True,
        width="stretch",
    )
    for row in result["decisions"]:
        with st.expander(
            f"{row['symbol']} · {actions[row['action']]} · " + tr("计算依据", "Calculation details")
        ):
            feature = row["features"]
            if feature.get("ready"):
                st.write(
                    {
                        tr("收盘价（元）", "Close (CNY)"): feature["close"],
                        tr("均线（元）", "Moving average (CNY)"): round(feature["mean"], 4),
                        tr("历史日波动（%）", "Daily volatility (%)"): round(feature["volatility"] * 100, 4),
                        tr("行情输入区间", "Price input window"): [
                            feature["first_input_day"],
                            feature["last_input_day"],
                        ],
                    }
                )
            st.write("；".join(row["reasons"]))
            if "target_budget_fen" in row:
                st.write(
                    tr("目标预算／含费用预留（元）", "Target budget / reservation with fees (CNY)"),
                    row["target_budget_fen"] / 100,
                    row["reserved_fen"] / 100,
                )
            if row["event"]:
                st.caption(
                    f"{row['event']['plan_id']} · {row['event']['update_id']} · {row['event']['available_at']}"
                )


def _backtest_result(result):
    names = {
        "events": tr("公告＋行情", "Events + prices"),
        "price": tr("仅价格规则", "Price rules"),
        "buy_hold": tr("买入持有", "Buy and hold"),
        "cash": tr("现金", "Cash"),
    }
    rows = []
    curve = []
    fills = []
    for group in result["groups"]:
        rows.append(
            {
                tr("策略", "Strategy"): names[group["group"]],
                tr("收益（元）", "PnL (CNY)"): group["pnl_fen"] / 100,
                tr("收益率（%）", "Return (%)"): round(group["return"] * 100, 3),
                tr("最大回撤（%）", "Max drawdown (%)"): round(group["max_drawdown"] * 100, 3),
                tr("费用（元）", "Fees (CNY)"): group["fees_fen"] / 100,
                tr("成交笔数", "Fills"): group["filled_orders"],
            }
        )
        peak = group["initial_cash_fen"]
        for point in group["equity_history"]:
            peak = max(peak, point["total"])
            curve.append(
                {
                    "day": point["day"],
                    "group": names[group["group"]],
                    "equity": point["total"] / 100,
                    "drawdown": (point["total"] / peak - 1) * 100,
                }
            )
        for order in group["orders"]:
            if order["state"] == "filled":
                point = next(
                    p for p in curve if p["group"] == names[group["group"]] and p["day"] == order["filled_on"]
                )
                fills.append(
                    dict(
                        point, action=_actions()[order["side"]], symbol=order["symbol"], quantity=order["qty"]
                    )
                )
    st.caption(f"{result['start']} → {result['end']} · {result['id'][:10]}")
    with st.expander(tr("本次实验参数与研究来源", "Saved experiment parameters and research sources")):
        st.json(
            {
                key: result.get(key)
                for key in ("params", "event_research", "research_from", "research_ids", "new_model_calls")
            }
        )
    if result.get("event_research") == "frozen_reports":
        st.caption(
            tr(
                "沿用明确选定的历史研究；本次新增模型调用 0 次。",
                "Explicit frozen research replay; 0 new model calls.",
            )
        )
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    colors = alt.Color("group:N", title=tr("策略", "Strategy"), legend=alt.Legend(orient="bottom"))
    x_axis = trading_day_axis(sorted({p["day"] for p in curve}), title=tr("交易日", "Session"), field="day")
    base = alt.Chart(pd.DataFrame(curve)).encode(x=x_axis, color=colors)
    equity = base.mark_line().encode(
        y=alt.Y("equity:Q", title=tr("权益（元）", "Equity (CNY)"), scale=alt.Scale(zero=False)),
        tooltip=[
            alt.Tooltip("day:N", title=tr("日期", "Date")),
            alt.Tooltip("group:N", title=tr("策略", "Strategy")),
            alt.Tooltip("equity:Q", title=tr("权益（元）", "Equity (CNY)"), format=",.2f"),
        ],
    )
    if fills:
        points = (
            alt.Chart(pd.DataFrame(fills))
            .mark_point(filled=True, size=80)
            .encode(
                x=x_axis,
                y="equity:Q",
                color=colors,
                shape=alt.Shape(
                    "action:N",
                    title=tr("成交", "Fills"),
                    legend=alt.Legend(symbolFillColor="#8C96A8", symbolStrokeColor="#8C96A8"),
                ),
                tooltip=[
                    alt.Tooltip("day:N", title=tr("日期", "Date")),
                    alt.Tooltip("group:N", title=tr("策略", "Strategy")),
                    alt.Tooltip("symbol:N", title=tr("证券", "Symbol")),
                    alt.Tooltip("action:N", title=tr("成交", "Fill")),
                    alt.Tooltip("quantity:Q", title=tr("股数", "Shares")),
                ],
            )
        )
        equity = equity + points
    st.altair_chart(equity.properties(height=290).interactive(bind_x=False), width="stretch")
    drawdown = base.mark_line().encode(
        y=alt.Y("drawdown:Q", title=tr("回撤（%）", "Drawdown (%)")),
        tooltip=[
            alt.Tooltip("day:N", title=tr("日期", "Date")),
            alt.Tooltip("group:N", title=tr("策略", "Strategy")),
            alt.Tooltip("drawdown:Q", title=tr("回撤（%）", "Drawdown (%)"), format=".3f"),
        ],
    )
    # Streamlit 的图高包含坐标和底部图例，过矮会把实际绘图区挤到零高度。
    st.altair_chart(drawdown.properties(height=260).interactive(bind_x=False), width="stretch")
    st.caption(
        tr(
            "期末按持仓收盘价估值，未强制平仓；不把短样本年化。",
            "Open positions are marked at the final close; no forced liquidation or short-window annualization.",
        )
    )
    with st.expander(
        tr("哪些交易被公告信息改变", "Which decisions changed because of events"), expanded=True
    ):
        differences = [
            {
                tr("日期", "Day"): r["day"],
                tr("证券", "Symbol"): r["symbol"],
                tr("公告策略", "Event strategy"): _actions()[r["event_action"]],
                tr("价格策略", "Price strategy"): _actions()[r["price_action"]],
                tr("公告组股数", "Event shares"): r["event_quantity"],
                tr("价格组股数", "Price shares"): r["price_quantity"],
                tr("原因", "Reason"): "；".join(r["reasons"]),
            }
            for r in result["differences"]
        ]
        if differences:
            st.dataframe(pd.DataFrame(differences), hide_index=True, width="stretch")
        else:
            st.info(
                tr(
                    "这次实验没有动作或数量差异，不能据此声称公告提高了收益。",
                    "No action or size differences occurred in this experiment.",
                )
            )
    with st.expander(tr("逐笔记录与导出", "Decisions, fills and export")):
        group = st.selectbox(
            tr("查看策略", "Inspect strategy"), result["groups"], format_func=lambda g: names[g["group"]]
        )
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "day": d["as_of"],
                        "symbol": d["symbol"],
                        "action": _actions()[d["action"]],
                        "quantity": d["quantity"],
                        "reason": "；".join(d["reasons"]),
                        "execution": d.get("execution_error", d.get("order_id", "")),
                    }
                    for d in group["decisions"]
                ]
            ),
            hide_index=True,
        )
        st.write(tr("期末持仓", "Open positions"), group["open_positions"])
        st.dataframe(pd.DataFrame(group["orders"]), hide_index=True)
        st.download_button(
            tr("导出本次实验 JSON", "Export experiment JSON"),
            json.dumps(result, ensure_ascii=False, indent=2),
            file_name=f"backtest-{result['id']}.json",
        )


def _research_page(client, selected, health):
    codes = [c["symbol"] for c in selected["companies"]]
    symbols = st.multiselect(
        tr("研究公司", "Companies"), codes, default=codes, key=f"hub-symbols-{selected['key']}"
    )
    accounts = client.get("/accounts", dataset_key=selected["key"])["accounts"]
    account_ids = [a["id"] for a in accounts]
    account_key = f"hub-linked-account-{selected['key']}"
    if st.session_state.get(account_key) not in ["independent", *account_ids]:
        st.session_state[account_key] = "independent"
    chosen_account = st.selectbox(
        tr("关联账户（可选）", "Link an account (optional)"),
        ["independent", *account_ids],
        format_func=lambda key: (
            tr("独立资金计算", "Independent cash")
            if key in {None, "independent"}
            else next(a["name"] for a in accounts if a["id"] == key)
        ),
        key=account_key,
    )
    account_id = None if chosen_account in {None, "independent"} else chosen_account
    account = client.get(f"/accounts/{account_id}", dataset_key=selected["key"]) if account_id else None
    options = [account["day"]] if account else selected["sessions"]
    day = st.selectbox(
        tr("历史截至日", "Historical cutoff"),
        options,
        index=len(options) - 1,
        disabled=account is not None,
        key=f"hub-day-{selected['key']}-{account_id}",
    )
    models = health.get("models")
    ready = bool(
        models
        and models.get("profile") == health["profile"]
        and not (selected["kind"] == "source" and health["profile"] != "live")
    )
    busy = bool(st.session_state.get("hub-active-job"))
    if not ready:
        st.info(
            tr(
                "新模型研究需要匹配模式的推理服务；可恢复已有报告，或明确选择仅价格规则。",
                "New research needs matching inference. Restore a report or explicitly use price rules.",
            )
        )
    if st.button(
        tr("运行事件研究", "Run event research"),
        type="primary",
        disabled=not (ready and symbols and selected["research_available"]) or busy,
    ):
        _submit(client, "/research-runs", {"dataset_key": selected["key"], "symbols": symbols, "as_of": day})
    report = st.session_state.get("hub-research", {}).get(selected["key"])
    if report:
        st.caption(
            tr("已载入研究", "Loaded research")
            + f" · {report['as_of']} · {report['research_id'][:10]} · {report['profile']}"
        )
        states = {
            "active": tr("实施中", "In progress"),
            "completed": tr("已完成", "Completed"),
            "terminated": tr("已终止", "Terminated"),
            "review": tr("待核验", "Review"),
        }
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        tr("证券", "Symbol"): f["symbol"],
                        tr("方案", "Plan"): f["plan_id"],
                        tr("状态", "State"): states[f["state"]],
                        tr("首次可见", "Available"): f["available_at"],
                        tr("已执行金额（元）", "Executed amount (CNY)"): f["amount_fen"] / 100
                        if f["amount_fen"] is not None
                        else None,
                        tr("已执行股数", "Executed shares"): f["shares"],
                        tr("披露变化", "Disclosure changes"): "；".join(f.get("changes", [])),
                    }
                    for f in report["facts"]
                ]
            ),
            hide_index=True,
            width="stretch",
        )
        with st.expander(tr("查看原文与待核验项", "Evidence and review items")):
            for fact in report["facts"]:
                with st.expander(f"{fact['symbol']} · {fact['state']} · {fact['update_id']}"):
                    st.text(fact["evidence_quote"])
                    if fact["evidence_url"].startswith("https://"):
                        st.link_button(tr("打开来源原文", "Open source"), fact["evidence_url"])
            st.write(report["pending"])
    st.divider()
    st.subheader(tr("生成决策", "Generate decisions"))
    cash = st.number_input(
        tr("模拟初始资金（元）", "Virtual cash (CNY)"),
        min_value=100.0,
        value=100000.0,
        step=1000.0,
        key="hub-decision-cash",
        disabled=account is not None,
    )
    if account:
        st.caption(
            tr(
                "决策采用所选账户的真实模拟资金与持仓。",
                "Decisions use the selected paper account's cash and positions.",
            )
        )
    use_events = st.checkbox(
        tr("使用公告事件条件", "Use announcement conditions"), value=True, key="hub-use-events"
    )
    params = _parameters(health["strategy"])
    if st.button(tr("生成买卖建议", "Generate actions"), disabled=not symbols or (use_events and not report)):
        result = client.post(
            "/decision-runs",
            {
                "dataset_key": selected["key"],
                "symbols": symbols,
                "as_of": day,
                "params": params,
                "cash": f"{cash:.2f}",
                "use_events": use_events,
                "account_id": account_id,
                "research_id": report["research_id"] if use_events else None,
            },
        )
        st.session_state.setdefault("hub-decisions", {})[selected["key"]] = result
    result = st.session_state.get("hub-decisions", {}).get(selected["key"])
    if result:
        st.caption(f"{result['as_of']} · {result['id'][:10]}")
        _decision_table(result)


def _backtest_page(client, selected, health):
    symbols = [c["symbol"] for c in selected["companies"]]
    days = selected["sessions"]
    a, b = st.columns(2)
    start = a.selectbox(
        tr("开始交易日", "Start session"),
        days,
        index=min(
            max(health["strategy"]["trend_window"] - 1, health["strategy"]["volatility_window"]),
            len(days) - 2,
        ),
    )
    end = b.selectbox(tr("结束交易日", "End session"), days, index=len(days) - 1)
    cash = st.number_input(
        tr("初始资金（元）", "Initial cash (CNY)"),
        min_value=100.0,
        value=100000.0,
        step=1000.0,
        key="hub-backtest-cash",
    )
    with_events = st.checkbox(
        tr("加入公告事件策略对照", "Include event strategy"),
        value=True,
    )
    research_from = None
    frozen_requested = with_events and st.checkbox(
        tr("沿用已保存的研究做回放（不重新调用模型）", "Replay saved research without new model calls"),
        key=f"hub-frozen-{selected['key']}",
    )
    if frozen_requested:
        runs = [
            r
            for r in client.get("/records", dataset_key=selected["key"])["records"]
            if r["kind"] == "backtest" and r.get("has_event_research")
        ]
        if runs:
            research_from = st.selectbox(
                tr("研究来自哪次历史对照", "Research source experiment"),
                [r["id"] for r in runs],
                format_func=lambda key: next(
                    f"{r['as_of']} · {r['id'][:10]}" for r in runs if r["id"] == key
                ),
                key=f"hub-research-source-{selected['key']}",
            )
            st.caption(
                tr(
                    "只沿用当时可见且截至日不晚于决策日的研究，覆盖不足会拒绝。",
                    "Only contemporaneously visible reports are used; missing coverage is rejected.",
                )
            )
        else:
            st.info(
                tr(
                    "先完成一次实时事件对照，再使用其研究反复验证参数。",
                    "Complete a live event experiment before replaying its reports.",
                )
            )
    params = _parameters(health["strategy"])
    if selected["unreviewed_bars"]:
        st.warning(
            tr(
                "部分历史市场状态未核验，回测会明确拒绝。请补充核验后的资料。",
                "Some historical market flags are unknown; backtesting will reject this dataset.",
            )
        )
    if not selected["market_available"]:
        st.warning(
            tr(
                "当前资料缺少所选公司的行情，请先在资料页补全。",
                "Price data is missing. Complete the dataset first.",
            )
        )
    model_ready = (
        health.get("models")
        and health["models"].get("profile") == health["profile"]
        and not (selected["kind"] == "source" and health["profile"] != "live")
    )
    if with_events and not model_ready and not research_from:
        st.info(
            tr(
                "加入事件对照需要对应模式的模型服务。",
                "The event comparison needs matching inference services.",
            )
        )
    blocked = (
        bool(st.session_state.get("hub-active-job"))
        or not selected["market_available"]
        or (with_events and not model_ready and not research_from)
        or (frozen_requested and not research_from)
    )
    if st.button(tr("运行历史对照", "Run historical comparison"), type="primary", disabled=blocked):
        _submit(
            client,
            "/backtests",
            {
                "dataset_key": selected["key"],
                "symbols": symbols,
                "start": start,
                "end": end,
                "cash": f"{cash:.2f}",
                "params": params,
                "with_events": with_events,
                "research_from": research_from,
            },
        )
    result = st.session_state.get("hub-backtests", {}).get(selected["key"])
    if result:
        _backtest_result(result)


def _account_page(client, selected):
    key = selected["key"]
    accounts = client.get("/accounts", dataset_key=key)["accounts"]
    with st.expander(tr("创建账户", "Create account"), expanded=not accounts):
        name = st.text_input(tr("账户名称", "Account name"), tr("事件决策练习", "Event strategy practice"))
        day = st.selectbox(tr("起始日", "Start session"), selected["sessions"])
        cash = st.number_input(
            tr("初始资金（元）", "Initial cash (CNY)"), 100.0, value=100000.0, key="hub-account-cash"
        )
        if st.button(tr("创建模拟账户", "Create paper account")):
            result = client.post(
                "/accounts", {"dataset_key": key, "name": name, "on": day, "cash": f"{cash:.2f}"}
            )
            st.session_state["hub-account"] = result["id"]
            st.rerun()
    if not accounts:
        return
    ids = [a["id"] for a in accounts]
    account = st.selectbox(
        tr("当前账户", "Account"),
        ids,
        index=ids.index(st.session_state.get("hub-account"))
        if st.session_state.get("hub-account") in ids
        else len(ids) - 1,
        format_func=lambda i: next(a["name"] for a in accounts if a["id"] == i) + " · " + i[:6],
    )
    st.session_state["hub-account"] = account
    state = client.get(f"/accounts/{account}", dataset_key=key)
    a, b, c = st.columns(3)
    a.metric(tr("账户权益（元）", "Equity (CNY)"), f"{state['equity'] / 100:,.2f}")
    b.metric(tr("可用现金（元）", "Available cash (CNY)"), f"{state['available_cash'] / 100:,.2f}")
    c.metric(tr("回放日期", "Session"), state["day"])
    show_account_chart(state, key=f"hub-account-chart-{account}")
    next_day = next((d for d in selected["sessions"] if d > state["day"]), None)
    st.caption(tr("下一个交易日", "Next session") + f" · {next_day or '—'}")
    operation = {"dataset_key": key, "expected_day": state["day"], "expected_version": state["version"]}
    if st.button(tr("推进到下一个交易日", "Advance one session"), disabled=next_day is None):
        client.post(
            f"/accounts/{account}/advance", dict(operation, request_key=f"advance:{account}:{state['day']}")
        )
        st.rerun()
    st.subheader(tr("提交模拟委托", "Place a paper order"))
    suggestion = st.session_state.get("hub-decisions", {}).get(key)
    if suggestion and (
        suggestion["as_of"] != state["day"]
        or (suggestion.get("account_version") and suggestion["account_version"] != state["version"])
    ):
        st.info(
            tr(
                "账户已变化，回到研究与决策重新生成建议。仍可填写人工委托。",
                "The account changed. Regenerate suggestions or enter a manual order.",
            )
        )
        suggestion = None
    candidates = [r for r in (suggestion or {}).get("decisions", []) if r["action"] in {"buy", "sell"}]
    source = candidates[0] if candidates else None
    if suggestion:
        st.caption(
            tr("参考决策", "Decision reference") + f" · {suggestion['as_of']} · {suggestion['id'][:10]}"
        )
    with st.form(f"hub-order-{account}-{state['day']}"):
        symbols = [c["symbol"] for c in selected["companies"]]
        symbol = st.selectbox(
            tr("证券", "Symbol"), symbols, index=symbols.index(source["symbol"]) if source else 0
        )
        side = st.selectbox(
            tr("方向", "Side"),
            ["buy", "sell"],
            index=1 if source and source["action"] == "sell" else 0,
            format_func=lambda k: _actions()[k],
        )
        qty = st.number_input(
            tr("数量（股）", "Quantity (shares)"), 1, 10000000, source["quantity"] if source else 100
        )
        limit = st.text_input(tr("限价（元）", "Limit (CNY)"), source["limit"] if source else "")
        submitted = st.form_submit_button(tr("确认并提交", "Confirm order"), type="primary")
    if submitted:
        signature = (account, state["day"], symbol, side, qty, limit)
        draft = st.session_state.get("hub-order-draft")
        if not draft or tuple(draft["signature"]) != signature:
            payload = dict(
                operation, symbol=symbol, side=side, quantity=qty, limit=limit, request_key=uuid.uuid4().hex
            )
            if suggestion and any(r["symbol"] == symbol for r in suggestion["decisions"]):
                payload["decision_id"] = suggestion["id"]
            draft = {"signature": signature, "payload": payload}
            st.session_state["hub-order-draft"] = draft
        client.post(f"/accounts/{account}/orders", draft["payload"])
        st.success(
            tr("委托已接收，重复提交返回同一订单。", "Accepted. A repeated submit returns the same order.")
        )
        st.rerun()
    if st.button(tr("准备另一笔委托", "Prepare another order")):
        st.session_state.pop("hub-order-draft", None)
    st.subheader(tr("持仓与订单", "Positions and orders"))
    st.dataframe(
        pd.DataFrame(
            [
                {
                    tr("证券", "Symbol"): p["symbol"],
                    tr("持仓股数", "Shares"): p["qty"],
                    tr("可卖股数", "Sellable"): p["available"],
                    tr("市值（元）", "Value (CNY)"): p["market_value"] / 100,
                    tr("浮动盈亏（元）", "Unrealized PnL (CNY)"): p["unrealized"] / 100,
                }
                for p in state["positions"]
            ]
        ),
        hide_index=True,
    )
    show_order_table(state["orders"], show_research=True)
    open_orders = [o for o in state["orders"] if o["state"] == "open"]
    if open_orders:
        oid = st.selectbox(tr("撤销待撮合委托", "Cancel an open order"), [o["id"] for o in open_orders])
        if st.button(tr("撤单", "Cancel order")):
            client.post(
                f"/accounts/{account}/orders/{oid}/cancel", dict(operation, request_key=f"cancel:{oid}")
            )
            st.rerun()


def _restore_record(client, selection_key):
    try:
        kind, key = st.session_state[selection_key].split(":", 1)
        if kind == "research":
            result = client.get(f"/research-runs/{key}/facts")
            store_key, target = "hub-research", "research"
        elif kind == "decision":
            result = client.get(f"/decision-runs/{key}")
            store_key, target = "hub-decisions", "research"
        else:
            result = client.get(f"/backtests/{key}")
            store_key, target = "hub-backtests", "backtest"
        st.session_state.setdefault(store_key, {})[result["dataset_key"]] = result
        # 回调先恢复数据再切换内容，避免用户迅速点导航时取消尚未完成的恢复。
        st.session_state["hub-view"] = target
    except (APIError, KeyError, ValueError) as exc:
        st.session_state["hub-restore-error"] = str(exc)


def show_decision_workspace(config):
    st.title(tr("事件决策工作台", "Event Decision Workbench"))
    st.caption(
        tr(
            "资料 → 事件证据 → 买卖建议 → 历史验证。模型理解公告，策略计算动作与数量。",
            "Data → event evidence → actions → historical validation.",
        )
    )
    client = APIClient(config)
    try:
        if error := st.session_state.pop("hub-restore-error", None):
            st.error(error)
        health = client.get("/health")
        catalog = client.get("/datasets")
        summaries = catalog["datasets"]
        if catalog.get("errors"):
            with st.expander(tr("未载入的资料及原因", "Datasets that failed validation")):
                for error in catalog["errors"]:
                    st.warning(error)
        if health["profile"] != config.profile:
            st.warning(
                tr(
                    "页面与业务服务模式不同，请统一 fixture／live 后重启。",
                    "UI and business profiles differ; align them before research.",
                )
            )
        labels = {
            s["key"]: "、".join(c["name"] for c in s["companies"]) + f" · {s['id']} · {s['key'][:7]}"
            for s in summaries
        }
        next_key = st.session_state.pop("hub-next-dataset", None)
        if next_key in labels:
            st.session_state["hub-dataset"] = next_key
        selected = None
        if summaries:
            if st.session_state.get("hub-dataset") not in labels:
                kind = "synthetic" if health["profile"] == "fixture" else "source"
                hint = st.query_params.get("dataset")
                linked = [s["key"] for s in summaries if hint in {s["key"], s["id"]}]
                st.session_state["hub-dataset"] = next(
                    iter(linked) if len(linked) == 1 else (s["key"] for s in summaries if s["kind"] == kind),
                    summaries[0]["key"],
                )
            key = st.selectbox(
                tr("研究资料", "Research dataset"), list(labels), format_func=labels.get, key="hub-dataset"
            )
            selected = next(s for s in summaries if s["key"] == key)
            st.query_params["dataset"] = key
            st.caption(
                tr("公告数／行情记录", "Announcements / price rows")
                + f" · {selected['announcement_count']} / {sum(selected['bar_counts'].values())}"
            )
        views = {
            "data": tr("资料", "Data"),
            "research": tr("研究与决策", "Research and decisions"),
            "backtest": tr("历史对照", "Backtests"),
            "account": tr("模拟账户", "Paper account"),
            "history": tr("运行记录", "Run history"),
        }
        view = st.segmented_control(
            tr("当前内容", "Content"),
            list(views),
            default="research" if selected else "data",
            format_func=views.get,
            required=True,
            key="hub-view",
        )
        _show_job(client)
        last = st.session_state.get("hub-last-job")
        if last and last["status"] in {"failed", "interrupted"}:
            st.error(last.get("error", ""))
        if view == "data":
            _data_page(client, summaries, selected)
        elif view == "history":
            records = client.get("/records", **({"dataset_key": selected["key"]} if selected else {}))[
                "records"
            ]
            if records:
                names = {
                    "research": tr("研究", "Research"),
                    "decision": tr("决策", "Decision"),
                    "backtest": tr("回测", "Backtest"),
                }
                keys = [f"{r['kind']}:{r['id']}" for r in records]
                labels = {
                    k: f"{names[r['kind']]} · {r['as_of']} · {r['status']} · {r['id'][:8]}"
                    for k, r in zip(keys, records)
                }
                selection_key = f"hub-record-{selected['key'] if selected else 'all'}"
                st.selectbox(
                    tr("保存的结果", "Saved results"), keys, format_func=labels.get, key=selection_key
                )
                st.button(
                    tr("载入运行结果", "Restore result"),
                    on_click=_restore_record,
                    args=(client, selection_key),
                )

            else:
                st.info(tr("当前资料暂无保存结果。", "No saved results for this dataset yet."))
            with st.expander(tr("后台任务与失败原因", "Background jobs and failures")):
                jobs = client.get("/jobs")["jobs"]
                if jobs:
                    st.dataframe(pd.DataFrame(jobs), hide_index=True)
        elif not selected:
            st.info(tr("先在资料页导入或联网获取。", "Import or collect a dataset first."))
        elif view == "research":
            _research_page(client, selected, health)
        elif view == "backtest" and len(selected["sessions"]) >= 2:
            _backtest_page(client, selected, health)
        elif view == "account":
            _account_page(client, selected)
    except (APIError, ValueError, KeyError) as exc:
        st.error(str(exc))
        st.caption(
            tr("业务服务启动命令（另开 WSL 项目终端）", "Business service command (another project terminal)")
        )
        st.code(
            f".venv/bin/python -m jevstock.cli api --profile {config.profile} --port 8000", language="bash"
        )
