"""Local Streamlit UI: user task -> visible tool trace -> evidence -> manual paper orders."""

import json
import subprocess
import sys
import uuid
from datetime import date, datetime
from hashlib import sha256

import httpx
import pandas as pd
import streamlit as st

from jevstock.catalog import default_research_day, snapshot_catalog, visible_prices
from jevstock.config import ROOT, settings
from jevstock.data import SHANGHAI, Snapshot, demo_snapshot
from jevstock.evaluation_page import EVALUATION_PAGE, show_pair_evaluation
from jevstock.experiments import benchmark, latest_benchmark
from jevstock.replay_page import REPLAY_PAGE, show_repurchase_replay
from jevstock.research import ResearchEngine, compile_task, history, latest_workspace_report
from jevstock.trading import Ledger, TradingError

SAIC_SNAPSHOT = "saic-repurchase-2024"
SAIC_SYMBOL = "600104"
SAIC_DAYS = (date(2024, 6, 7), date(2024, 6, 14))
CASE_PAGE = "上汽案例演示"
BENCHMARK_METHODS = {
    "slow": "只用复核",
    "fast": "只用初判",
    "cascade": "初判后复核",
    "full": "先筛选公告对，再判断",
}

st.set_page_config(page_title="JEVStock · 回购研究台", page_icon="◈", layout="wide")
st.markdown(
    """<style>
.block-container{padding-top:3.5rem;max-width:1400px}
h1{letter-spacing:-.04em;font-weight:750!important}
[data-testid="stMetric"]{background:white;border:1px solid #e0e8eb;border-radius:12px;padding:18px}
[data-testid="stMetricLabel"]{color:#57707d}
.eyebrow{font-size:12px;color:#007f73;font-weight:750;letter-spacing:2px;margin-bottom:10px}
.flow{background:#e7f3ef;border:1px solid #c9e4dc;border-radius:12px;padding:17px 22px;color:#276456;margin:18px 0 28px}
.subtle{color:#667d88;font-size:15px;margin-bottom:24px}
</style>""",
    unsafe_allow_html=True,
)
config = settings()
views = {CASE_PAGE: "saic", REPLAY_PAGE: "replay", EVALUATION_PAGE: "evaluation"}
requested_view = st.query_params.get("view")
if "page" not in st.session_state:
    for name, view in views.items():
        if view == requested_view:
            st.session_state["page"] = name
            break
with st.sidebar:
    st.markdown("### ◈ JEVStock")
    page = st.radio(
        "工作区",
        [
            "研究工作台",
            REPLAY_PAGE,
            CASE_PAGE,
            EVALUATION_PAGE,
            "公告证据",
            "JEVDB 诊断",
            "策略实验",
            "模拟账户",
            "运行记录",
        ],
        key="page",
    )
    if page in views:
        st.query_params["view"] = views[page]
    elif "view" in st.query_params:
        del st.query_params["view"]

if page == REPLAY_PAGE:
    show_repurchase_replay(config)
    st.stop()
if page == EVALUATION_PAGE:
    show_pair_evaluation(config)
    st.stop()

datasets, dataset_errors = snapshot_catalog(ROOT)
dataset_ids = [s.id for _, s in datasets]
requested_dataset = st.query_params.get("dataset")
dataset_index = dataset_ids.index(requested_dataset) if requested_dataset in dataset_ids else 0
if config.profile == "fixture" and not requested_dataset:
    dataset_index = next((i for i, (_, s) in enumerate(datasets) if s.kind == "synthetic"), 0)

inference_ready = False
with st.sidebar:
    st.caption("回购事件研究 · 历史模拟账户")
    selected = (
        st.selectbox(
            "数据快照",
            range(len(datasets)),
            index=dataset_index,
            format_func=lambda i: (
                ("真实历史 · " if datasets[i][1].kind == "source" else "合成测试 · ")
                + "、".join(c.name for c in datasets[i][1].companies)
            ),
        )
        if datasets
        else None
    )
    snapshot = datasets[selected][1] if selected is not None else demo_snapshot()
    st.query_params["dataset"] = snapshot.id
    for error in dataset_errors:
        st.warning("未载入无效快照：" + error)
    st.caption(f"{snapshot.id}\n\nSHA256 {snapshot.digest[:12]}")
    st.divider()
    st.markdown("**" + ("合成演示数据" if snapshot.kind == "synthetic" else "真实历史数据") + "**")
    st.caption(snapshot.description)
    if config.profile == "live":
        st.caption("公告判断 · 本地 Laya 初判 · Codex 联网复核")
    elif snapshot.kind == "source":
        st.caption("回放已保存的真实研究 · 重新核验需启动 live")
    else:
        st.caption("公告判断 · 合成测试规则")
    try:
        health = httpx.get(config.fast_url.removesuffix("v1/") + "health", timeout=2, trust_env=False).json()
        if health["profile"] == config.profile:
            inference_ready = True
            st.success("推理服务已连接")
        else:
            st.warning("服务模式不同，请检查启动配置")
        if health.get("slow_model") and health["profile"] == "live":
            st.caption(
                f"Codex 复核 · {health['slow_model']} · {health.get('slow_reasoning_effort', '未报告')}"
            )
    except (httpx.HTTPError, ValueError, KeyError):
        st.warning("推理服务未连接；请使用启动脚本")
    if config.profile == "live" and not inference_ready and st.button("重新检查服务"):
        st.rerun()

ledger = Ledger(config.runtime / "ledger.sqlite", snapshot)
accounts = ledger.accounts()
account_ids = [a["id"] for a in accounts]
with st.sidebar:
    if "next_account" in st.session_state:
        st.session_state["selected_account"] = st.session_state.pop("next_account")
    if "selected_account" not in st.session_state:
        saved_account = st.query_params.get("account")
        st.session_state["selected_account"] = saved_account if saved_account in account_ids else None
    if st.session_state["selected_account"] not in [None, *account_ids]:
        st.session_state["selected_account"] = None
    account_id = (
        st.selectbox(
            "模拟账户",
            [None, *account_ids],
            key="selected_account",
            placeholder="不选择账户（独立研究）",
            format_func=lambda x: (
                "不选择账户（独立研究）" if x is None else next(a["name"] for a in accounts if a["id"] == x)
            ),
        )
        if accounts
        else None
    )
    if account_id:
        st.query_params["account"] = account_id
    elif "account" in st.query_params:
        del st.query_params["account"]
state = ledger.state(account_id) if account_id else None
current_result = st.session_state.get("result")
if current_result and (
    current_result["snapshot"]["sha256"] != snapshot.digest
    or (state and current_result["task"]["as_of"] > state["day"])
):
    current_result = None
    st.session_state.pop("result", None)
if current_result is None:
    current_result = latest_workspace_report(
        config.runtime / "runs",
        snapshot,
        config.profile,
        state["day"] if state else None,
        st.query_params.get("run"),
    )
    if current_result:
        st.session_state["result"] = current_result
        st.session_state["result_origin"] = "saved"


def money(value):
    return f"¥{value / 100:,.2f}"


def header(kicker, title, subtitle):
    st.markdown(f'<div class="eyebrow">{kicker}</div>', unsafe_allow_html=True)
    st.title(title)
    st.caption(subtitle)


def to_order(symbol, report_id, as_of):
    st.session_state["order_symbol"] = symbol
    st.session_state["research_context"] = {
        "run_id": report_id,
        "as_of": as_of,
        "snapshot_sha256": snapshot.digest,
    }
    st.session_state["page"] = "模拟账户"


def open_page(name):
    st.session_state["page"] = name


def open_case_report(report, page):
    st.session_state["next_account"] = None
    st.session_state["result"] = report
    st.session_state["result_origin"] = "saved"
    st.query_params["run"] = report["id"]
    if page == "公告证据" and report["events"]:
        st.session_state[f"evidence-selection-{report['id']}"] = next(
            (i for i, event in enumerate(report["events"]) if event["status"] == "已完成"),
            0,
        )
    open_page(page)


def start_case_order(report):
    open_case_report(report, "模拟账户")
    to_order(SAIC_SYMBOL, report["id"], report["task"]["as_of"])


def prepare_order():
    st.session_state["order_nonce"] = uuid.uuid4().hex
    st.session_state.pop("last_order", None)
    st.session_state.pop("order_confirmed_at", None)


def show_result(result):
    st.caption(
        "这份报告的公告判断 · "
        + ("合成测试规则" if result["profile"] == "fixture" else "本地 Laya 初判 · Codex 联网复核")
    )
    if result["status"] == "failed":
        st.error("本次研究未完成：" + result.get("error", "未知错误"))
        st.caption("模型或工具失败；不能解释为没有回购事件。错误和调用过程保留在可下载报告中。")
    elif result.get("conclusion") == "insufficient_evidence":
        st.warning("证据不足：公告缺失、提取待处理或状态不能确定。已找到的证据仍可逐条核验。")
    elif result.get("conclusion") == "no_match":
        st.info("否定结论：已核验当前输入范围，未发现符合本次条件的计划与进展对应。此结论仅限已导入公告。")
    elif result["status"] == "partial":
        st.warning(f"已返回可核验证据；另有 {len(result['pending'])} 项待处理，不能视为完整研究。")
    else:
        st.success(f"研究完成 · {len(result['events'])} 条计划与进展对应证据")
    if result["events"]:
        names = {company.symbol: company.name for company in snapshot.companies}
        columns = st.columns(3)
        columns[0].metric("公告对应证据", len(result["events"]))
        columns[1].metric("涉及公司", len({event["symbol"] for event in result["events"]}))
        columns[2].metric("待处理项目", len(result["pending"]))
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "证券": e["symbol"] + " · " + names.get(e["symbol"], ""),
                        "核验状态": e["status"],
                        "可见日期": e["available_at"][:10],
                        "回购计划": e["plan_title"],
                        "进展公告": e["update_title"],
                    }
                    for e in result["events"]
                ]
            ),
            hide_index=True,
            width="stretch",
        )
        for warning in result.get("warnings", []):
            if "不一致" in warning:
                st.warning(warning.replace("快系统初筛与 Boolean 核验", "初判与复核"))
        left, right = st.columns(2)
        left.button(
            "查看公告原文与核验差异 →",
            on_click=open_page,
            args=("公告证据",),
            key=f"evidence-{result['id']}",
            type="primary",
        )
        right.button(
            "查看 JEVDB 工具调用 →",
            on_click=open_page,
            args=("JEVDB 诊断",),
            key=f"diagnostics-{result['id']}",
        )
    elif result["status"] != "failed" and not result.get("conclusion"):
        st.info("该时间和证券池内没有返回匹配事件，可检查公告覆盖范围。")
    with st.expander("查看工具调用过程", expanded=False):
        st.dataframe(pd.DataFrame(result["steps"]))
    st.download_button(
        "下载本次研究报告 JSON",
        json.dumps(result, ensure_ascii=False, indent=2),
        f"research-{result['id'][:8]}.json",
        "application/json",
    )


def show_benchmark_results(report):
    comparisons = []
    differences = []
    for comparison in report["pruning_comparisons"]:
        repeat = comparison["repeat"] + 1
        only_cascade = comparison["only_cascade"]
        only_pruned = comparison["only_pruned"]
        before, after = comparison["cascade_input_pairs"], comparison["pruned_input_pairs"]
        if only_cascade is None:
            outcome = "待完整结果"
        elif only_cascade or only_pruned:
            outcome = "有差异"
        else:
            outcome = "一致"
        comparisons.append(
            {
                "轮次": repeat,
                "筛选前判定对数": before,
                "筛选后判定对数": after,
                "少判对数": before - after
                if only_cascade is not None and before is not None and after is not None
                else None,
                "配对结果": outcome,
            }
        )
        for side, pairs in (("仅筛选前返回", only_cascade), ("仅筛选后返回", only_pruned)):
            for plan_id, update_id in pairs or []:
                differences.append({"轮次": repeat, "差异": side, "方案公告": plan_id, "进展公告": update_id})
    st.caption("判定对数是实际判断的公告对数量。「一致」表示同一轮筛选前后返回的公告 ID 配对相同。")
    st.dataframe(pd.DataFrame(comparisons), hide_index=True, width="stretch")
    if differences:
        with st.expander("查看配对差异", expanded=True):
            st.dataframe(pd.DataFrame(differences), hide_index=True, width="stretch")

    statuses = {"completed": "完成", "partial": "部分完成", "failed": "失败"}
    with st.expander("查看四组运行明细"):
        st.caption("每行是一种配置在一轮中的运行。同样正文的判断可以复用，匹配对数按返回的公告来源配对计数。")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "轮次": row["repeat"] + 1,
                        "方法": BENCHMARK_METHODS[row["mode"]],
                        "状态": statuses[row["status"]],
                        "判定对数": row["native"].get("pairs"),
                        "匹配对数": len(row["pairs_returned"]),
                        "耗时（秒）": round(row["elapsed_ms"] / 1000, 2),
                        "交给复核的判断数": row["slow_decisions"],
                        "错误": row["error"],
                    }
                    for row in report["results"]
                ]
            ),
            hide_index=True,
            width="stretch",
        )
    st.download_button(
        "下载实验原始数据",
        json.dumps(report, ensure_ascii=False, indent=2),
        "benchmark.json",
        "application/json",
    )


def show_saved_benchmark(report):
    saved_at = report.get("created_at")
    st.caption("已载入本机保存的对照结果" + (f" · {saved_at[:19]}" if saved_at else ""))
    show_benchmark_results(report)


def run_benchmark_with_progress(day, symbols):
    repeats = 2
    total = repeats * len(BENCHMARK_METHODS)
    completed = 0
    bar = st.progress(0.0, text=f"0/{total} · 正在运行第一项")

    def advance(row):
        nonlocal completed
        completed += 1
        method = BENCHMARK_METHODS[row["mode"]]
        bar.progress(
            completed / total, text=f"{completed}/{total} · 第 {row['repeat'] + 1} 轮 · {method}已结束"
        )

    return benchmark(snapshot, config, day, repeats=repeats, symbols=symbols, progress=advance)


def show_saic_demo():
    st.title("上汽集团回购案例")
    st.caption("600104 · 2024 年真实公告与历史行情")
    if config.profile != "live":
        st.info("本页可打开已保存的真实研究和模拟案例。启动 live 后可重新运行模型核验。")
    if snapshot.id != SAIC_SNAPSHOT or snapshot.kind != "source":
        if SAIC_SNAPSHOT in dataset_ids:
            st.info("从侧栏「数据快照」选择「真实历史 · 上汽集团」。")
        else:
            st.info("先运行 scripts/prepare_real_demo.py 导入上汽真实案例，再选择相应的数据快照。")
        return
    if not set(SAIC_DAYS).issubset(snapshot.calendar) or SAIC_SYMBOL not in {
        c.symbol for c in snapshot.companies
    }:
        st.warning("这份上汽快照缺少演示所需的证券或日期。请重新导入案例。")
        return
    st.subheader("比一比两个截至日")
    st.caption("6 月 13 日的完成公告只有发布日期，按本案例的规则从 6 月 14 日起可见。")
    can_run_models = config.profile == "live" and inference_ready
    if config.profile == "live" and not inference_ready:
        st.info("模型服务尚未就绪。已保存的研究、对照结果和模拟委托仍可打开。")
    reports = {}
    for day, col in zip(SAIC_DAYS, st.columns(2)):
        task = compile_task(
            "整理 600104 的回购计划、进展和完成情况，列出公告证据", [SAIC_SYMBOL], day, snapshot
        )
        saved = latest_workspace_report(
            config.runtime / "runs", snapshot, "live", task=task, completed_only=True
        )
        reports[day] = saved
        with col, st.container(border=True):
            st.subheader(f"截至 {day:%Y-%m-%d}")
            st.metric("当日可见公告", len(snapshot.visible_documents(day, task.symbols)))
            if saved:
                statuses = "、".join(dict.fromkeys(event["status"] for event in saved["events"]))
                st.success(statuses or "这份研究未找到对应公告")
                st.caption(f"已保存研究 · {saved['created_at'][:19]} · 编号 {saved['id'][:8]}")
                st.button(
                    "查看公告原文",
                    key=f"saic-evidence-{day}",
                    on_click=open_case_report,
                    args=(saved, "公告证据"),
                )
            else:
                st.info("还没有这个日期的完整研究记录。")
            if st.button(
                "重新核验" if saved else "运行研究",
                key=f"saic-run-{day}",
                disabled=not can_run_models,
            ):
                try:
                    with st.spinner("正在读取可见公告并核验，Codex 处理可能需要数分钟。"):
                        result = ResearchEngine(config).run(snapshot, task)
                    if result["status"] == "completed":
                        st.rerun()
                    if result["status"] == "partial":
                        st.warning("本次研究仍有证据待核验。可在运行记录查看详情。")
                    else:
                        st.error(f"本次研究未完成。{result.get('error', '')}")
                except (ValueError, RuntimeError, OSError) as exc:
                    st.error(f"本次研究未完成。{exc}")

    last_day = SAIC_DAYS[-1]
    final_report = reports[last_day]
    st.subheader("筛选公告前后，结果有没有变化")
    st.caption(f"对照范围 · {SAIC_SYMBOL} · 截至 {last_day} · 快照 {snapshot.digest[:12]}")
    saved_comparison = latest_benchmark(
        config.runtime / "experiments",
        snapshot=snapshot.digest,
        profile="live",
        as_of=last_day.isoformat(),
        symbols=[SAIC_SYMBOL],
    )
    if saved_comparison:
        show_saved_benchmark(saved_comparison)
    else:
        st.info("完成 6 月 14 日研究后，到诊断页运行四组对照。")
    if final_report:
        st.button("打开四组对照", on_click=open_case_report, args=(final_report, "JEVDB 诊断"))

    st.subheader("用历史行情回放一次模拟买卖")
    st.write("从 6 月 14 日提交买入。推进到 6 月 17 日后，在「订单与成交」查看成交价和费用。")
    with st.expander("查看模拟步骤"):
        st.markdown(
            "1. 创建 6 月 14 日的账户，买入 100 股，限价 15.00 元。\n"
            "2. 推进到 6 月 17 日，看成交及「持仓与可卖数量」。买入当天可卖股数为 0。\n"
            "3. 推进到 6 月 18 日，提交卖出 100 股、限价 14.00 元。推进到 6 月 19 日，看成交和期末现金。"
        )
    if final_report and any(event["status"] == "已完成" for event in final_report["events"]):
        trade, strategy = st.columns(2)
        trade.button("开始上汽模拟委托", type="primary", on_click=start_case_order, args=(final_report,))
        strategy.button("打开固定规则实验", on_click=open_case_report, args=(final_report, "策略实验"))
    else:
        st.info("6 月 14 日的研究核验出完成公告后，可从这里进入模拟委托和策略实验。")


if page == "研究工作台":
    header(
        "RESEARCH WORKSPACE",
        "把回购公告，整理成可核验的事件。",
        "为课程研究与个人复盘设计。选择历史时点，给出需求，再逐条核对公告证据。",
    )
    st.markdown(
        '<div class="flow">① 明确研究需求　 →　 ② 查询与核验公告　 →　 ③ 查看证据　 →　 ④ 手动模拟委托</div>',
        unsafe_allow_html=True,
    )
    st.button("直接看历史回放", on_click=open_page, args=(REPLAY_PAGE,))
    c1, c2, c3 = st.columns(3)
    c1.metric("证券池", f"{len(snapshot.companies)} 家")
    c2.metric("快照范围", f"{snapshot.calendar[0]:%Y.%m.%d} — {snapshot.calendar[-1]:%m.%d}")
    c3.metric("账户回放日", state["day"] if state else "未创建")
    if snapshot.kind == "source":
        st.info(snapshot.description)
        with st.expander("历史数据来源与适用范围"):
            st.write(snapshot.source_note)
    saved_task = current_result["task"] if current_result else {}
    if current_result:
        st.subheader("研究结果")
        if st.session_state.get("result_origin") == "saved":
            st.info("已载入本地保存的研究报告。可直接查看公告原文和工具调用，也可在下方调整条件重新研究。")
        st.caption(
            f"研究截止：{saved_task['as_of']} · 证券：{', '.join(saved_task['symbols'])} · "
            f"生成时间：{current_result['created_at'][:19]} · 运行 {current_result['id'][:8]}"
        )
        st.write("研究需求：" + saved_task["request"])
        show_result(current_result)
        st.divider()
    else:
        st.info("还没有符合当前快照与账户时间的研究报告。确认下面的条件后，点击“运行回购研究”生成结果。")
    with (
        st.expander(
            "调整条件并运行新研究" if current_result else "开始一次回购研究",
            expanded=not bool(current_result),
        ),
        st.form("research"),
    ):
        query = st.text_area(
            "研究需求",
            saved_task.get("request", "整理所选公司的回购计划及其进展、完成或终止情况，并列出对应公告证据。"),
            height=100,
        )
        left, right = st.columns([2, 1])
        symbols = left.multiselect(
            "研究证券池",
            [c.symbol for c in snapshot.companies],
            default=saved_task.get("symbols", [c.symbol for c in snapshot.companies]),
            format_func=lambda x: x + " · " + next(c.name for c in snapshot.companies if c.symbol == x),
        )
        default_day = (
            date.fromisoformat(state["day"])
            if state
            else date.fromisoformat(saved_task["as_of"])
            if saved_task
            else default_research_day(snapshot)
        )
        as_of = right.selectbox(
            "历史截止日（当日 15:00）",
            snapshot.calendar,
            index=snapshot.calendar.index(default_day),
            disabled=bool(state),
        )
        st.caption(
            "已选择账户时，研究时间与账户回放日保持一致。只包含当时可见的公告；仅有发布日期的公告延至下一交易日可见。"
        )
        if config.profile == "live":
            st.caption("真实模型研究需要数分钟，页面会显示执行状态；查看已有报告无需再次调用模型。")
        submitted = st.form_submit_button("运行回购研究 →", type="primary")
    if snapshot.kind == "source":
        with st.expander("截至研究日的真实行情（未复权）"):
            price_rows = visible_prices(snapshot, as_of)
            st.caption(f"仅展示 {as_of} 及之前的行情；撮合读取后续交易日的实际开盘价并应用模拟滑点。")
            if price_rows:
                frame = pd.DataFrame(price_rows)
                st.line_chart(frame, x="日期", y="收盘", color="证券")
                st.dataframe(frame, hide_index=True, width="stretch")
            else:
                st.info("该截止日没有已导入行情。")
    if submitted:
        try:
            task = compile_task(query, symbols, as_of, snapshot)
            with st.status("正在读取快照、执行 JEVDB 查询并核验状态…", expanded=True) as progress:
                st.write(f"任务：回购事件追踪 · {len(symbols)} 家公司 · 截止 {as_of}")
                result = ResearchEngine(config).run(snapshot, task)
                st.session_state["result"] = current_result = result
                st.query_params["run"] = result["id"]
                st.session_state["result_origin"] = "new"
                progress.update(
                    label="研究执行结束" if result["status"] != "failed" else "研究未完成",
                    state="complete" if result["status"] != "failed" else "error",
                )
            st.rerun()
        except (ValueError, RuntimeError, OSError) as exc:
            st.error(str(exc))
elif page == CASE_PAGE:
    show_saic_demo()
elif page == "公告证据":
    header(
        "EVIDENCE EXPLORER",
        "每条判断，都能回到原文。",
        "先核验对应计划、披露时间与正文，再决定是否进入模拟账户。",
    )
    if not current_result or not current_result["events"]:
        st.info("先在研究工作台运行一次回购研究。")
    else:
        events = current_result["events"]
        index = st.selectbox(
            "选择计划进展",
            range(len(events)),
            format_func=lambda i: (
                f"{events[i]['symbol']} · {events[i]['plan_id']} → {events[i]['update_id']} · {events[i]['status']}"
            ),
            key=f"evidence-selection-{current_result['id']}",
        )
        event = events[index]
        st.caption(
            "报告模式：" + current_result["profile"] + " · 研究截止日：" + current_result["task"]["as_of"]
        )
        a, b, c = st.columns(3)
        a.metric("核验状态", event["status"])
        b.metric(
            "证据完整度（0–2）",
            f"{event['evidence_score']:.2f}" if event["evidence_score"] is not None else "未评分",
        )
        c.metric("可见时间", event["available_at"][:10])
        st.caption(f"初判结果：{event['display_label']}。分数衡量文本证据完整度。")
        if (
            event["status"] != "待核验"
            and event["display_label"]
            and event["display_label"] != event["status"]
        ):
            st.warning(f"初判与复核的状态不同。当前核验状态为“{event['status']}”，下方可查看原文。")
        for column, evidence in zip(st.columns(2), event["evidence"]):
            with column, st.container(border=True):
                st.subheader("回购计划" if evidence == event["evidence"][0] else "进展公告")
                st.write(evidence["title"])
                st.caption(f"发布时间：{evidence['published_at']} · 文本 SHA256 {evidence['sha256'][:16]}")
                if evidence["url"].startswith("https://"):
                    st.link_button("打开公告来源", evidence["url"])
                else:
                    st.caption("自编演示正文，无真实上市公司来源")
                for paragraph in evidence["paragraphs"]:
                    st.text(f"[{paragraph['number']}] {paragraph['text']}")
        st.button(
            "带入模拟委托 →",
            on_click=to_order,
            args=(event["symbol"], current_result["id"], current_result["task"]["as_of"]),
            type="primary",
        )
    if current_result and current_result["pending"]:
        with st.expander("待核验项目", expanded=True):
            st.dataframe(pd.DataFrame(current_result["pending"]))

elif page == "JEVDB 诊断":
    st.title("公告配对对照")
    st.caption("比较同一份数据上，各种方法判断了多少对公告、找到了哪些配对、各用了多久。")
    if current_result and current_result["queries"] and current_result["queries"][0]["stats"]:
        stats = current_result["queries"][0]["stats"][0]
        cols = st.columns(4)
        for column, (label, key) in zip(
            cols,
            [
                ("实际判断的公告对", "pairs"),
                ("初判请求批次", "requests"),
                ("交给复核的判断数", "cascade_items"),
                ("查询内复用", "cache_hits"),
            ],
        ):
            column.metric(label, stats.get(key, 0))
        for item in current_result["queries"]:
            with st.expander(f"{item['tool']} · {item['elapsed_ms']:.1f} ms"):
                st.code(item["sql"], language="sql")
                st.code(item["explain"], language="text")
                st.json(item["stats"])
    else:
        st.info("完成研究后，这里会显示实际查询计划与计数。")
    st.divider()
    st.subheader("四种方法找同一组公告")
    st.caption("对照只判断「进展公告对应哪份方案」。公告目前处于什么状态，可到公告证据页核对。")
    with st.expander("四种方法怎么判断"):
        if config.profile == "live":
            st.write("本地 Laya 做初判，Codex 联网复核。默认配置把级联中的每项布尔初判交给 Codex。")
        else:
            st.write("初判和复核都使用合成测试规则，便于演练操作。")
        for mode, meaning in [
            ("slow", "每对公告直接交给复核。"),
            ("fast", "每对公告由初判给出答案。"),
            ("cascade", "根据项目阈值决定哪些初判需要复核。"),
            ("full", "先用证券和已知方案编号筛选候选公告对，再初判和复核。"),
        ]:
            st.write(f"**{BENCHMARK_METHODS[mode]}** · {meaning}")
    if current_result and st.checkbox("使用本次研究条件", value=True):
        benchmark_symbols = current_result["task"]["symbols"]
        benchmark_day = date.fromisoformat(current_result["task"]["as_of"])
    else:
        benchmark_symbols = [company.symbol for company in snapshot.companies]
        benchmark_day = (
            date.fromisoformat(state["day"])
            if state
            else snapshot.calendar[min(3, len(snapshot.calendar) - 1)]
        )
    benchmark_scope = {
        "snapshot": snapshot.digest,
        "profile": config.profile,
        "as_of": benchmark_day.isoformat(),
        "symbols": benchmark_symbols,
    }
    st.caption(
        f"对照范围 · 证券池 {', '.join(benchmark_symbols)} · 截止 {benchmark_day} · 快照 "
        f"{benchmark_scope['snapshot'][:12]} · 模式 {config.profile}"
    )
    if config.profile == "live":
        st.caption("运行会消耗 Codex 账户额度。每种方法结束后更新进度。")
    if st.button("运行四组对照（各重复 2 次）", disabled=not inference_ready):
        try:
            report = run_benchmark_with_progress(benchmark_day, benchmark_symbols)
        except (ValueError, RuntimeError, OSError) as exc:
            st.error(f"对照实验无法运行：{exc}")
        else:
            show_benchmark_results(report)
    else:
        saved = latest_benchmark(config.runtime / "experiments", **benchmark_scope)
        if saved:
            show_saved_benchmark(saved)

elif page == "模拟账户":
    header(
        "PAPER EXCHANGE",
        "让每笔模拟委托，都有清楚的去向。",
        "日频回放：收盘后提交限价委托，下一交易日按开盘价与滑点撮合。模型不会自动下单。",
    )
    context = st.session_state.get("research_context")
    if context and context["snapshot_sha256"] != snapshot.digest:
        context = None
    default_start = min(2, len(snapshot.calendar) - 1)
    if context:
        evidence_date = date.fromisoformat(context["as_of"])
        if evidence_date in snapshot.calendar:
            default_start = snapshot.calendar.index(evidence_date)
    with st.expander("创建独立模拟账户", expanded=not bool(state)), st.form("new_account"):
        name = st.text_input("账户名称", "回购研究练习")
        start = st.selectbox("开始日期", snapshot.calendar, index=default_start)
        if st.form_submit_button("创建账户 · 初始 100,000 元"):
            try:
                st.session_state["next_account"] = ledger.create_account(name, start)
                st.rerun()
            except TradingError as exc:
                st.error(str(exc))
    if state:
        cols = st.columns(4)
        for column, label, value in zip(
            cols,
            ["账户净值", "可用现金", "冻结现金", "历史最大回撤"],
            [
                money(state["equity"]),
                money(state["available_cash"]),
                money(state["frozen_cash"]),
                f"{state['max_drawdown']:.2%}",
            ],
        ):
            column.metric(label, value)
        st.caption(f"当前回放日：{state['day']} · 已实现盈亏 {money(state['realized'])}")
        left, right = st.columns([1, 1.2])
        with left:
            nonce = st.session_state.setdefault("order_nonce", uuid.uuid4().hex)
            st.caption("当前委托草稿：" + nonce[:12])
            if context:
                st.info(f"来自研究 {context['run_id'][:8]}，研究时点 {context['as_of']}")
            future_context = bool(context and context["as_of"] > state["day"])
            if future_context:
                st.warning("这份研究晚于账户当前时间，请先在当前账户日重新研究。")
            with st.form("order"):
                codes = [c.symbol for c in snapshot.companies]
                selected = st.session_state.get("order_symbol", codes[0])
                symbol = st.selectbox("证券", codes, index=codes.index(selected) if selected in codes else 0)
                side = st.radio(
                    "方向",
                    ["buy", "sell"],
                    format_func=lambda x: "买入" if x == "buy" else "卖出",
                    horizontal=True,
                )
                qty = st.number_input("数量（股）", min_value=1, max_value=10000000, value=100, step=100)
                limit = st.text_input("限价（元）", "11.00")
                submit = st.form_submit_button("提交模拟委托", type="primary", disabled=future_context)
            if submit:
                try:
                    signature = json.dumps(
                        [account_id, state["day"], symbol, side, int(qty), limit, context, nonce],
                        sort_keys=True,
                    )
                    request_key = "ui-" + sha256(signature.encode()).hexdigest()
                    order = ledger.submit(
                        account_id, symbol, side, int(qty), limit, request_key, research=context
                    )
                    st.session_state["last_order"] = order["id"]
                    st.session_state["order_confirmed_at"] = datetime.now(SHANGHAI).isoformat(
                        timespec="milliseconds"
                    )
                    st.rerun()
                except TradingError as exc:
                    st.error(str(exc))
            if st.session_state.get("last_order"):
                last = next((o for o in state["orders"] if o["id"] == st.session_state["last_order"]), None)
                if last:
                    label = {
                        "open": "待成交",
                        "filled": "已成交",
                        "cancelled": "已撤销",
                        "expired": "已失效",
                    }[last["state"]]
                    st.success("委托记录：" + last["id"][:12] + " · " + label)
                    st.caption("上次提交确认：" + st.session_state["order_confirmed_at"])
            st.caption(
                "同一页面、同一交易日重复提交相同内容会返回原订单。若确需另一笔相同委托，请先点击下方按钮。"
            )
            st.button("准备另一笔相同委托", on_click=prepare_order)
            if st.button("推进到下一交易日 →", disabled=state["day"] == snapshot.calendar[-1].isoformat()):
                try:
                    ledger.advance(account_id, f"ui-advance-{state['day']}")
                    st.rerun()
                except TradingError as exc:
                    st.error(str(exc))
        with right:
            st.subheader("持仓与可卖数量")
            if state["positions"]:
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "证券": p["symbol"],
                                "持仓": p["qty"],
                                "可卖": p["available"],
                                "冻结股数": p["frozen_qty"],
                                "成本（元）": p["cost"] / 100,
                                "市值（元）": p["market_value"] / 100,
                                "浮动盈亏（元）": p["unrealized"] / 100,
                            }
                            for p in state["positions"]
                        ]
                    )
                )
            else:
                st.info("暂无持仓。委托成交后会在这里显示。")
            curve = pd.DataFrame(state["equity_history"])
            curve["净值"] = curve["total"] / state["initial_cash"]
            st.line_chart(curve.set_index("day")[["净值"]], color="#007f73")
        st.subheader("订单与成交")
        counts = {
            key: sum(o["state"] == key for o in state["orders"])
            for key in ("open", "filled", "cancelled", "expired")
        }
        st.caption(
            f"订单记录：{len(state['orders'])} · 待成交 {counts['open']} · 已成交 {counts['filled']} · 已撤销 {counts['cancelled']} · 已失效 {counts['expired']}"
        )
        if state["orders"]:
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "订单": o["id"][:12],
                            "证券": o["symbol"],
                            "方向": "买入" if o["side"] == "buy" else "卖出",
                            "数量": o["qty"],
                            "限价（元）": o["limit_price"] / 100,
                            "状态": {
                                "open": "待成交",
                                "filled": "已成交",
                                "cancelled": "已撤销",
                                "expired": "已失效",
                            }[o["state"]],
                            "成交日期": o["filled_on"] or "—",
                            "成交价（元）": o["fill_price"] / 100 if o["fill_price"] else None,
                            "手续费（元）": sum(json.loads(o["fee_json"]).values()) / 100
                            if o["fee_json"]
                            else None,
                            "关联研究": json.loads(o["research_json"])["run_id"][:8]
                            if o["research_json"]
                            else "手工委托",
                            "说明": o["reason"],
                        }
                        for o in state["orders"]
                    ]
                ),
                hide_index=True,
            )
            st.caption("页面金额单位为元；导出的完整账本使用整数分，并逐项记录费用与研究出处。")
            open_orders = [o for o in state["orders"] if o["state"] == "open"]
            if open_orders:
                cancel_id = st.selectbox("待撤销订单", [o["id"] for o in open_orders])
                if st.button("撤销所选委托"):
                    try:
                        ledger.cancel(account_id, cancel_id)
                        st.rerun()
                    except TradingError as exc:
                        st.error(str(exc))
        with st.expander("市场规则、费用与现金流水"):
            st.write(
                "沪市普通主板、100 股买入、T+1；不支持 ST、新股涨跌幅例外、除权除息等公司行动。开盘不满足限价即失效，涨停不开买、跌停不开卖。"
            )
            st.write(
                "佣金双边万三、最低 5 元；卖出印花税万五；过户费双边十万分之一；滑点 5 bp。佣金是模拟假设。所有费用按分四舍五入。"
            )
            st.json(json.loads(state["rules"]))
            st.dataframe(pd.DataFrame(state["cash_events"]))
        st.download_button(
            "导出账户与完整账本",
            json.dumps(state, ensure_ascii=False, indent=2),
            f"account-{account_id[:8]}.json",
            "application/json",
        )

elif page == "策略实验":
    header(
        "STRATEGY EXPERIMENT",
        "用真实行情，检验一条明确规则。",
        "回购完成信号来自实际研究；成交和费用由同一模拟交易模块逐日计算。",
    )
    if snapshot.id != SAIC_SNAPSHOT or snapshot.kind != "source":
        st.info("当前固定实验使用上汽集团 2024 年历史案例，请先在侧栏选择真实历史快照。")
    else:
        st.write(
            "主方案：完成公告核验后收盘提交买入，次日开盘买 100 股；持有 3 个交易日后提交卖出，再于下一交易日开盘成交。另完整报告持有 2、4 日的敏感性结果，以及窗口买入持有和持有现金两种基准。"
        )
        st.caption(
            "固定初始资金 100,000 元，投入约 1.4%；主方案及对照事先固定，不根据表现选最优参数。回放至 2024-06-21，使用该期间的历史成交价格，不把这些价格作为此前的研究证据。"
        )
        output = config.runtime / "real-demo/strategies"
        ready = (
            current_result
            and current_result["profile"] == "live"
            and current_result["status"] == "completed"
            and any(e["status"] == "已完成" for e in current_result["events"])
        )
        if not ready:
            st.info("先在研究工作台用真实模型研究 2024-06-14，取得带原文的“已完成”证据，才能运行事件策略。")
        if st.button("运行固定规则与基准对照", disabled=not ready, type="primary"):
            try:
                with st.spinner("正在按交易日回放，并核对成交、费用与账本…"):
                    command = [
                        sys.executable,
                        str(ROOT / "scripts/backtest_real_demo.py"),
                        "--research",
                        str(config.runtime / "runs" / f"{current_result['id']}.json"),
                        "--output",
                        str(output),
                    ]
                    process = subprocess.run(
                        command, cwd=ROOT, capture_output=True, text=True, timeout=180, check=False
                    )
                    if process.returncode:
                        raise ValueError(process.stderr[-3000:] or process.stdout[-3000:])
                st.success("策略实验完成；结果和独立模拟账本已保存。")
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                st.error(f"策略实验失败：{exc}。以下已有结果（若存在）不代表这次运行成功。")
        result_path = output / "results.json"
        if result_path.exists():
            try:
                experiment = json.loads(result_path.read_text(encoding="utf-8"))
                if experiment["snapshot_sha256"] != snapshot.digest:
                    raise ValueError("实验绑定了其他数据版本，请重新运行")
                st.caption(
                    f"已保存实验 · 执行时间 {experiment['executed_at']} · 研究编号 {experiment['research_id'][:8]}"
                )
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "方案": r["name"],
                                "净盈亏（元）": r["pnl_fen"] / 100,
                                "投入资金收益率（%）": round(r["deployed_return"] * 100, 3),
                                "账户收益率（%）": round(r["account_return"] * 100, 4),
                                "账户最大回撤（%）": round(r["max_drawdown"] * 100, 4),
                                "手续费（元）": r["fees_fen"] / 100,
                            }
                            for r in experiment["rows"]
                        ]
                    ),
                    hide_index=True,
                    width="stretch",
                )
                curve = [
                    {
                        "日期": date.fromisoformat(e["day"]),
                        "方案": r["name"],
                        "累计盈亏（元）": (e["total"] - r["initial_cash_fen"]) / 100,
                    }
                    for r in experiment["rows"]
                    for e in r["equity_history"]
                ]
                st.line_chart(pd.DataFrame(curve), x="日期", y="累计盈亏（元）", color="方案")
                st.warning(
                    "只有一个事后选取的回购事件和 19 个交易日，不能据此证明策略有效。账户回撤较小与仓位仅约 1.4% 有关；窗口买入持有的暴露时长不同，也不能当作因果检验。"
                )
                with st.expander("逐笔决策、成交和费用"):
                    for row in experiment["rows"]:
                        st.write(row["name"])
                        st.json({"signal": row["signal"], "decisions": row["trace"], "orders": row["orders"]})
                st.download_button(
                    "下载策略实验与完整账本",
                    result_path.read_text(encoding="utf-8"),
                    "strategy-experiment.json",
                    "application/json",
                )
            except (OSError, ValueError, KeyError) as exc:
                st.error(f"无法恢复策略实验：{exc}")

elif page == "运行记录":
    header(
        "RUNS & DATA",
        "保留快照，也保留每次查询的证据。",
        "报告绑定数据 SHA256、研究时点、服务模式和原生计数器，可导出复核。",
    )
    runs = [r for r in history(config.runtime / "runs") if r["snapshot"]["sha256"] == snapshot.digest]
    if runs:
        chosen = st.selectbox(
            "历史研究",
            range(len(runs)),
            format_func=lambda i: (
                f"{runs[i]['created_at'][:19]} · {runs[i]['profile']} · {runs[i]['mode']} · {runs[i]['status']} · {runs[i]['id'][:8]}"
            ),
        )
        if st.button("载入此研究报告"):
            st.session_state["result"] = runs[chosen]
            st.query_params["run"] = runs[chosen]["id"]
            st.session_state["result_origin"] = "saved"
            st.success("已载入，可进入公告证据页核验")
        show_result(runs[chosen])
    else:
        st.info("暂无研究记录。")
    with st.expander("导入已核验的数据快照 JSON"):
        st.caption(
            "格式见 README。真实数据必须带公告来源、可见时间和完整行情规则标记；演示服务拒绝真实快照。"
        )
        uploaded = st.file_uploader("选择快照", type=["json"])
        if uploaded and st.button("校验并保存快照"):
            try:
                imported = Snapshot.model_validate_json(uploaded.getvalue())
                target = ROOT / "data" / "local" / f"snapshot-{imported.digest[:16]}.json"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(imported.model_dump_json(indent=2), encoding="utf-8")
                st.success("快照已通过结构与哈希校验；可从侧栏选择")
            except (OSError, ValueError) as exc:
                st.error(f"导入失败：{exc}")
st.caption("JEVStock · 历史回放软件原型 · 上海时区 · 公告研究结果不直接触发交易")
