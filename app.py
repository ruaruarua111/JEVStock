"""Local Streamlit UI: user task -> visible tool trace -> evidence -> manual paper orders."""

import json
from collections import Counter
from datetime import date

import altair as alt
import pandas as pd
import streamlit as st

from jevstock.account_page import show_independent_account
from jevstock.case_page import CASE_PAGE, show_cases
from jevstock.cases import DEFAULT_CASE, LEGACY_VIEWS
from jevstock.catalog import default_research_day, snapshot_catalog, visible_prices
from jevstock.config import settings
from jevstock.data import Snapshot, demo_snapshot, write_snapshot
from jevstock.evaluation_page import EVALUATION_PAGE, show_pair_evaluation
from jevstock.experiments import benchmark, latest_benchmark
from jevstock.i18n import app_url, event_label, localized_key, tr
from jevstock.paper_view import trading_day_axis
from jevstock.presentation import APP_STYLE, show_document_text, show_section_intro
from jevstock.research import ResearchEngine, compile_task, history, latest_workspace_report
from jevstock.trading import Ledger
from jevstock.workspace import show_service, show_snapshot_details, show_topbar

st.set_page_config(
    page_title=tr("JEVStock · 回购研究台", "JEVStock · Buyback Research"), page_icon="◈", layout="wide"
)
st.html(APP_STYLE)
config = settings()
HUB_PAGE = "事件决策"
BENCHMARK_METHODS = {
    "slow": tr("只用复核", "Review only"),
    "fast": tr("只用初判", "Initial judgment only"),
    "cascade": tr("初判后复核", "Initial judgment + review"),
    "full": tr("先筛选公告对，再判断", "Screen pairs before judgment"),
}
views = {
    CASE_PAGE: "cases",
    "研究工作台": "research",
    HUB_PAGE: "decisions",
    "模拟账户": "account",
    EVALUATION_PAGE: "evaluation",
    "运行记录": "history",
    "公告证据": "evidence",
    "JEVDB 诊断": "diagnostics",
}
workspaces = [CASE_PAGE, "研究工作台", HUB_PAGE, "模拟账户", EVALUATION_PAGE, "运行记录"]
research_pages = ("研究工作台", "公告证据", "JEVDB 诊断")
page_labels = {
    CASE_PAGE: tr(CASE_PAGE, "Case Demos"),
    "研究工作台": tr("研究工作台", "Research Workbench"),
    HUB_PAGE: tr(HUB_PAGE, "Event Decisions"),
    "模拟账户": tr("模拟账户", "Paper Accounts"),
    EVALUATION_PAGE: tr(EVALUATION_PAGE, "Pairing Audit"),
    "运行记录": tr("运行记录", "Run History"),
    "公告证据": tr("公告证据", "Filing Evidence"),
    "JEVDB 诊断": tr("配对对照", "Pairing Benchmark"),
}
requested_view = st.query_params.get("view")
legacy_cases = LEGACY_VIEWS


def open_page(name):
    st.session_state["page"] = name
    st.session_state["workspace"] = name if name in workspaces else "研究工作台"


def clear_query(*keys):
    for key in keys:
        if key in st.query_params:
            del st.query_params[key]


def switch_workspace(widget_key):
    target = st.session_state.get(widget_key)
    # 切换语言重建导航时可能短暂收到空值，不能用它覆盖当前页面。
    if target not in workspaces:
        return
    previous = st.session_state["page"]
    if target == "模拟账户" or previous == "模拟账户":
        clear_query("account", "run", "as_of", "order_symbol")
    open_page(target)


def switch_source(key):
    st.session_state[localized_key("source-selection")] = key


if st.session_state.get("workspace") not in workspaces or st.session_state.get("page") not in views:
    default_page = "研究工作台" if st.query_params.get("dataset") and not requested_view else CASE_PAGE
    target = next((name for name, route in views.items() if route == requested_view), default_page)
    open_page(target)
page = st.session_state["page"]
st.query_params["view"] = views[page]
with st.sidebar:
    with st.container(key="sidebar-brand"):
        st.html(
            '<div class="jev-brand" translate="no"><span class="jev-icon" aria-hidden="true">◈</span>JEVStock</div>'
        )
    with st.container(key="sidebar-controls"):
        with st.container(key="sidebar-navigation", gap="small"):
            nav_key = localized_key("workspace-control")
            current_workspace = st.session_state["workspace"]
            if st.session_state.get(nav_key) != current_workspace:
                st.session_state[nav_key] = current_workspace
            st.radio(
                tr("工作区", "Workspaces"),
                workspaces,
                index=None,
                key=nav_key,
                on_change=switch_workspace,
                args=(nav_key,),
                format_func=page_labels.__getitem__,
            )
        source_area = (
            st.container(border=True, key="sidebar-source")
            if page not in {CASE_PAGE, EVALUATION_PAGE, HUB_PAGE}
            else None
        )
    service_area = st.container(key="sidebar-footer")

with service_area:
    inference_ready = show_service(config)
show_topbar(page_labels["研究工作台" if page in research_pages else page], views[page])

if page == CASE_PAGE:
    clear_query("dataset", "account", "run", "as_of", "order_symbol", "study")
    default_case, default_step = legacy_cases.get(requested_view, (DEFAULT_CASE, "replay"))
    show_cases(config, default_case=default_case, default_step=default_step)
    st.stop()
clear_query("case", "on", "step", "demo")
if page == HUB_PAGE:
    st.title(tr("事件决策已迁移至新版网页", "Event decisions moved to the new web app"))
    st.link_button(
        tr("打开新版研究与决策", "Open the new research workspace"),
        "http://localhost:8501/?view=research",
    )
    st.caption(
        tr(
            "此页面是 Streamlit 兼容入口。新版网页由独立 HTML 前端通过业务 API 工作。",
            "This is the Streamlit compatibility entry. The new HTML frontend uses the business API.",
        )
    )
    st.code(".venv/bin/python -m jevstock.cli web --port 8501", language="bash")
    st.stop()
if page == EVALUATION_PAGE:
    clear_query("dataset", "account", "run", "as_of", "order_symbol")
    show_pair_evaluation(config)
    st.stop()
clear_query("study")

datasets, dataset_errors = snapshot_catalog(config.root)
sources = {}
# ID 和内容都相同的快照合并成一个选项。同 ID 的不同版本用摘要区分。
for _, item in datasets:
    if item.id in sources:
        if sources[item.id].digest != item.digest:
            sources[f"{item.id}@{item.digest[:12]}"] = item
    else:
        sources[item.id] = item
if not sources:
    demo = demo_snapshot()
    sources[demo.id] = demo
if page == "模拟账户":
    sources = {key: item for key, item in sources.items() if item.bars}
if not sources:
    st.title(page_labels[page])
    st.info(
        tr(
            "本机尚无可用于模拟的行情。可按案例演示页准备历史行情。",
            "No market data is available for paper trading. See Case Demos for setup.",
        )
    )
    st.stop()

requested_dataset = st.query_params.get("dataset")
initial_source = requested_dataset or st.session_state.get("active_source")
source_keys = list(sources)
if initial_source not in sources:
    initial_source = next(
        (key for key, item in sources.items() if config.profile == "fixture" and item.kind == "synthetic"),
        source_keys[0],
    )


source_labels = {
    key: (tr("、", ", ").join(c.name for c in item.companies) + tr(" · 真实历史", " · Historical"))
    if item.kind == "source"
    else tr("合成测试样本", "Synthetic sample")
    for key, item in sources.items()
}
label_counts = Counter(source_labels.values())
source_label = {
    key: f"{label} · {key}" if label_counts[label] > 1 else label for key, label in source_labels.items()
}.__getitem__


with source_area:
    source_widget_key = localized_key("source-selection")
    if st.session_state.get(source_widget_key) not in sources:
        st.session_state[source_widget_key] = initial_source
    source_key = st.selectbox(
        tr("行情资料", "Market data") if page == "模拟账户" else tr("研究资料", "Research data"),
        source_keys,
        format_func=source_label,
        key=source_widget_key,
    )
    snapshot = sources[source_key]
    st.caption(
        tr("账户按行情绑定。", "Accounts are tied to this dataset.")
        if page == "模拟账户"
        else tr("选择后更新正文公司和记录。", "This sets the companies and reports shown.")
    )
    for error in dataset_errors:
        st.warning("未载入无效快照：" + error)
    if requested_dataset and requested_dataset not in sources:
        st.caption(tr("链接中的资料在此页不可用。", "The linked dataset is unavailable on this page."))
if requested_dataset and requested_dataset != source_key:
    # 报告、账户和委托参数都带着旧资料的上下文，切换后要一起清理。
    clear_query("run", "as_of", "account", "order_symbol")
st.session_state["active_source"] = source_key
st.query_params["dataset"] = source_key

ledger = Ledger(config.runtime / "ledger.sqlite", snapshot) if page != "运行记录" else None
accounts = {account["id"]: account for account in ledger.accounts()} if ledger else {}
account_ids = list(accounts)
# Streamlit uses the displayed option when restoring a selection. Keep it stable as the account advances.
account_labels = {key: f"{account['name']} · {key[:6]}" for key, account in accounts.items()}
saved_account = st.query_params.get("account")
account_id = None
if page == "模拟账户":
    st.title(page_labels[page], anchor="paper-accounts")
    st.caption(
        tr(
            "填写限价委托，逐日查看成交、持仓和权益。",
            "Set limits and step through fills, positions and equity.",
        )
    )
    with st.container(border=True, key="manual-account"):
        st.markdown(f"**{source_label(source_key)}**")
        st.caption(
            tr(
                f"行情窗口 {snapshot.calendar[0]} 至 {snapshot.calendar[-1]} · {len(snapshot.calendar)} 个交易日",
                f"Market window {snapshot.calendar[0]} to {snapshot.calendar[-1]} · {len(snapshot.calendar)} sessions",
            )
        )
    with st.bottom.container(horizontal=True, gap="small", vertical_alignment="center", key="account-dock"):
        with st.container(key="account-dock-picker"):
            if account_ids:
                # 创建账户或从关联研究进入时，优先使用这次操作指定的账户。
                next_account = st.session_state.pop("next_account", None)
                chosen = next_account or saved_account or st.session_state.get("selected_account")
                if chosen not in account_ids:
                    chosen = account_ids[-1]
                key = f"manual-account-{snapshot.digest}"
                if next_account or key not in st.session_state:
                    st.session_state[key] = chosen
                account_id = st.selectbox(
                    tr("当前账户", "Current account"),
                    account_ids,
                    format_func=account_labels.__getitem__,
                    key=key,
                )
            else:
                st.caption(tr("当前行情尚无账户", "No account for this dataset"))
        dock_status = st.container(key="account-dock-status")
    st.session_state["selected_account"] = account_id
elif page in research_pages and accounts:
    with (
        source_area,
        st.expander(tr("关联账户日期", "Use account date"), expanded=saved_account in account_ids),
    ):
        account_id = st.selectbox(
            tr("账户（可选）", "Account (optional)"),
            [None, *account_ids],
            index=account_ids.index(saved_account) + 1 if saved_account in account_ids else 0,
            format_func=lambda choice: account_labels[choice] if choice else tr("独立研究", "Independent"),
            key=localized_key(f"research-account-{snapshot.digest}"),
        )
        st.caption(
            f"{account_labels[account_id]} · {accounts[account_id]['day']}"
            if account_id
            else tr("独立研究可自行设置截止日。", "Independent research lets you set any available cutoff.")
        )
if account_id:
    st.query_params["account"] = account_id
else:
    clear_query("account")
state = ledger.state(account_id) if ledger and account_id else None
service_blocker = ""
if snapshot.kind == "source" and config.profile != "live":
    service_blocker = tr(
        "当前是 fixture 测试模式。查看已保存的真实报告，或用 live 模式运行真实资料。",
        "Fixture mode is active. Open saved reports here, or use live mode to run historical data.",
    )
elif not inference_ready:
    service_blocker = tr(
        "推理服务未就绪。启动匹配模式后，在左下刷新连接。",
        "Inference is unavailable. Start the matching service, then refresh its status.",
    )
sample_key = next((key for key, item in sources.items() if item.kind == "synthetic"), None)
requested_day = next(
    (day for day in snapshot.calendar if day.isoformat() == st.query_params.get("as_of")), None
)
# 预览也可以读已有的真实报告。运行新研究仍受上面的服务检查约束。
report_profile = "live" if snapshot.kind == "source" else config.profile
current_result = None
if page in research_pages:
    run_id = st.query_params.get("run")
    current_result = st.session_state.get("result")
    if current_result and (
        current_result["snapshot"]["sha256"] != snapshot.digest
        or (state and current_result["task"]["as_of"] > state["day"])
        or (run_id and current_result["id"] != run_id)
    ):
        current_result = None
        st.session_state.pop("result", None)
    if current_result is None:
        current_result = latest_workspace_report(
            config.runtime / "runs",
            snapshot,
            report_profile,
            state["day"] if state else None,
            run_id,
            task=compile_task(
                "整理回购", [company.symbol for company in snapshot.companies], requested_day, snapshot
            )
            if requested_day and not run_id
            else None,
        )
        if current_result:
            st.session_state["result"] = current_result
            st.session_state["result_origin"] = "saved"


def header(title, subtitle):
    st.title(title)
    st.caption(subtitle)


def select_research_section(key):
    open_page(st.session_state[key])


def show_research_nav():
    labels = {**page_labels, "研究工作台": tr("研究条件", "Research setup")}
    key = localized_key("research-section")
    if st.session_state.get(key) != page:
        st.session_state[key] = page
    with st.container(border=True, gap="small", key="research-navigation"):
        st.segmented_control(
            tr("工作台内容", "Workbench view"),
            research_pages,
            format_func=labels.__getitem__,
            key=key,
            width="stretch",
            wrap=False,
            required=True,
            on_change=select_research_section,
            args=(key,),
        )


def to_order(symbol, report_id, linked_account):
    clear_query("as_of")
    if linked_account:
        st.session_state["next_account"] = linked_account
    st.query_params.update(run=report_id, order_symbol=symbol)
    open_page("模拟账户")


def open_report(report, page):
    st.session_state["result"] = report
    st.session_state["result_origin"] = "saved"
    st.query_params["run"] = report["id"]
    open_page(page)


def show_result(result):
    if result["status"] == "failed":
        st.error(
            tr("研究未完成。展开运行详情查看出错环节。", "Research failed. Open run details for the error.")
        )
    elif result.get("conclusion") == "insufficient_evidence":
        st.warning(
            tr(
                "证据不足。可查看已找到的公告与待核验项目。",
                "Evidence is incomplete. Review matched filings and pending items.",
            )
        )
    elif result.get("conclusion") == "no_match":
        st.info(
            tr(
                "已导入的公告中没有符合研究条件的配对。",
                "No imported filings matched these research conditions.",
            )
        )
    elif result["status"] == "partial":
        pending = len(result["pending"])
        st.warning(
            tr(
                f"已找到部分证据，另有 {pending} 项待核验。",
                f"Partial results · {pending} items still need review.",
            )
        )
    else:
        found = len(result["events"])
        st.success(
            tr(
                f"研究完成 · {found} 条计划与进展对应证据",
                f"Research complete · {found} matched filing pairs",
            )
        )
    if result["events"]:
        names = {company.symbol: company.name for company in snapshot.companies}
        columns = st.columns(3)
        columns[0].metric(tr("公告对应证据", "Filing matches"), len(result["events"]))
        columns[1].metric(tr("涉及公司", "Companies"), len({event["symbol"] for event in result["events"]}))
        columns[2].metric(tr("待处理项目", "Needs review"), len(result["pending"]))
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "证券": e["symbol"] + " · " + names.get(e["symbol"], ""),
                        "核验状态": event_label(e["status"]),
                        "可见日期": e["available_at"][:10],
                        "回购计划": e["plan_title"],
                        "进展公告": e["update_title"],
                    }
                    for e in result["events"]
                ]
            ),
            hide_index=True,
            width="stretch",
            column_config={
                "证券": tr("证券", "Ticker"),
                "核验状态": tr("核验状态", "Status"),
                "可见日期": tr("可见日期", "First visible"),
                "回购计划": st.column_config.TextColumn(tr("回购计划", "Buyback plan"), width="medium"),
                "进展公告": st.column_config.TextColumn(tr("进展公告", "Update"), width="large"),
            },
        )
        can_open = not state or result["task"]["as_of"] <= state["day"]
        left, right = st.columns(2)
        left.button(
            tr("查看公告证据", "Open filing evidence"),
            on_click=open_report,
            args=(result, "公告证据"),
            key=f"evidence-{result['id']}",
            type="primary",
            disabled=not can_open,
        )
        right.button(
            tr("查看配对对照", "Open pairing benchmark"),
            on_click=open_report,
            args=(result, "JEVDB 诊断"),
            key=f"diagnostics-{result['id']}",
            disabled=not can_open,
        )
    elif result["status"] != "failed" and not result.get("conclusion"):
        st.info(tr("所选公司与时点没有返回匹配事件。", "No matching events for these companies and date."))
    with st.expander(tr("运行详情与报告下载", "Run details and report download")):
        st.caption(
            tr("合成测试规则", "Synthetic test rules")
            if result["profile"] == "fixture"
            else tr("真实模型核验", "Live model review")
        )
        if result.get("error"):
            st.code(result["error"], language="text")
        if result.get("steps"):
            st.dataframe(pd.DataFrame(result["steps"]), hide_index=True)
        st.download_button(
            tr("下载研究报告 JSON", "Download report JSON"),
            json.dumps(result, ensure_ascii=False, indent=2),
            f"research-{result['id'][:8]}.json",
            "application/json",
        )


def show_benchmark_results(report, *, details=True):
    comparisons = []
    differences = []
    for comparison in report["pruning_comparisons"]:
        repeat = comparison["repeat"] + 1
        only_cascade = comparison["only_cascade"]
        only_pruned = comparison["only_pruned"]
        before, after = comparison["cascade_input_pairs"], comparison["pruned_input_pairs"]
        if only_cascade is None:
            outcome = tr("待完整结果", "Incomplete")
        elif only_cascade or only_pruned:
            outcome = tr("有差异", "Different")
        else:
            outcome = tr("一致", "Identical")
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
        for side, pairs in (
            (tr("仅筛选前返回", "Only before screening"), only_cascade),
            (tr("仅筛选后返回", "Only after screening"), only_pruned),
        ):
            for plan_id, update_id in pairs or []:
                differences.append({"轮次": repeat, "差异": side, "方案公告": plan_id, "进展公告": update_id})
    st.dataframe(
        pd.DataFrame(comparisons),
        hide_index=True,
        width="stretch",
        column_config={
            "轮次": tr("轮次", "Repeat"),
            "筛选前判定对数": tr("筛选前判定对数", "Judged before screening"),
            "筛选后判定对数": tr("筛选后判定对数", "Judged after screening"),
            "少判对数": tr("少判对数", "Judgments saved"),
            "配对结果": tr("配对结果", "Returned pairs"),
        },
    )
    st.caption(
        tr(
            "「一致」表示同一轮筛选前后返回的公告 ID 配对相同。",
            "Identical means the same filing IDs were returned before and after screening.",
        )
    )
    if comparisons and all(row["配对结果"] == tr("一致", "Identical") for row in comparisons):
        if all(row["少判对数"] == 0 for row in comparisons):
            st.info(
                tr(
                    "这组结果的配对一致，筛选前后的实际判断量相同。",
                    "Both modes returned the same pairs and performed the same number of judgments.",
                )
            )
        elif all((row["少判对数"] or 0) >= 0 for row in comparisons):
            st.success(
                tr(
                    "先筛选减少了实际判断量，返回的公告配对保持一致。",
                    "Screening reduced judgments and returned the same pairs.",
                )
            )
    if differences:
        st.warning(tr("筛选前后的配对有差异。", "The two modes returned different pairs."))
        st.dataframe(
            pd.DataFrame(differences),
            hide_index=True,
            width="stretch",
            column_config={
                "轮次": tr("轮次", "Repeat"),
                "差异": tr("差异", "Difference"),
                "方案公告": tr("方案公告", "Plan filing"),
                "进展公告": tr("进展公告", "Update filing"),
            },
        )
    if not details:
        return

    statuses = {
        "completed": tr("完成", "Complete"),
        "partial": tr("部分完成", "Partial"),
        "failed": tr("失败", "Failed"),
    }
    with st.expander(tr("四组运行明细与下载", "Execution details and download")):
        st.caption(
            tr(
                "每行是一种配置在一轮中的运行。同样正文的判断可以复用，匹配对数按返回的公告来源配对计数。",
                "Each row is one method in one repeat. Judgments reuse identical text; matched pairs count filing IDs.",
            )
        )
        runs = []
        for row in report["results"]:
            notes = []
            for item in row.get("pending", []):
                count = item.get("count")
                if item.get("id") == "pair-invariants" and count is not None:
                    notes.append(
                        tr(
                            f"拦截 {count} 对违反公司或时间约束的匹配",
                            f"Blocked {count} matches that violated company or date checks",
                        )
                    )
                else:
                    notes.append(item["reason"])
            runs.append(
                {
                    "轮次": row["repeat"] + 1,
                    "方法": BENCHMARK_METHODS[row["mode"]],
                    "状态": statuses[row["status"]],
                    "判定对数": row["native"].get("pairs"),
                    "匹配对数": len(row["pairs_returned"]),
                    "耗时（秒）": round(row["elapsed_ms"] / 1000, 2),
                    "交给复核的判断数": row["slow_decisions"],
                    "说明": row["error"] or " · ".join(notes),
                }
            )
        st.dataframe(
            pd.DataFrame(runs),
            hide_index=True,
            width="stretch",
            column_config={
                "轮次": tr("轮次", "Repeat"),
                "方法": tr("方法", "Method"),
                "状态": tr("状态", "Status"),
                "判定对数": tr("判定对数", "Judged pairs"),
                "匹配对数": tr("匹配对数", "Matched pairs"),
                "耗时（秒）": tr("耗时（秒）", "Elapsed (s)"),
                "交给复核的判断数": tr("交给复核的判断数", "Judgments sent to review"),
                "说明": st.column_config.TextColumn(tr("说明", "Notes"), width="large"),
            },
        )
        st.download_button(
            tr("下载实验原始数据", "Download benchmark JSON"),
            json.dumps(report, ensure_ascii=False, indent=2),
            "benchmark.json",
            "application/json",
        )


def show_saved_benchmark(report, *, details=True):
    saved_at = report.get("created_at")
    st.caption(
        tr("已载入本机保存的对照结果", "Loaded a saved benchmark")
        + (f" · {saved_at[:19]}" if saved_at else "")
    )
    show_benchmark_results(report, details=details)


def run_benchmark_with_progress(day, symbols):
    repeats = 2
    total = repeats * len(BENCHMARK_METHODS)
    completed = 0
    bar = st.progress(0.0, text=tr(f"0/{total} · 正在运行第一项", f"0/{total} · Starting the first query…"))

    def advance(row):
        nonlocal completed
        completed += 1
        method = BENCHMARK_METHODS[row["mode"]]
        bar.progress(
            completed / total,
            text=tr(
                f"{completed}/{total} · 第 {row['repeat'] + 1} 轮 · {method}已结束",
                f"{completed}/{total} · Repeat {row['repeat'] + 1} · {method} finished",
            ),
        )

    return benchmark(snapshot, config, day, repeats=repeats, symbols=symbols, progress=advance)


if page in research_pages:
    st.title(page_labels["研究工作台"])
    show_research_nav()

if page == "研究工作台":
    show_section_intro(
        tr("研究条件", "Research setup"),
        tr("按历史日期查询回购进展与对应公告。", "Link buyback filings as of a historical date."),
    )
    saved_task = current_result["task"] if current_result else {}
    companies = {company.symbol: company.name for company in snapshot.companies}
    form_key = f"{snapshot.digest[:12]}-{current_result['id'] if current_result else requested_day}"
    with st.container(border=True, key="research-controls"):
        title, source = st.columns([1, 2], vertical_alignment="center")
        title.subheader(tr("本次研究", "Research inputs"))
        source.badge(source_label(source_key), color="blue" if snapshot.kind == "source" else "gray")
        left, right = st.columns([2, 1])
        symbols = left.multiselect(
            tr("研究公司", "Companies"),
            list(companies),
            default=saved_task.get("symbols", list(companies)),
            format_func=lambda symbol: f"{companies[symbol]} · {symbol}",
            key=f"research-companies-{form_key}",
        )
        default_day = (
            date.fromisoformat(state["day"])
            if state
            else date.fromisoformat(saved_task["as_of"])
            if saved_task
            else requested_day or default_research_day(snapshot)
        )
        as_of = right.selectbox(
            tr("研究截止日（收盘）", "Cutoff date (market close)"),
            snapshot.calendar,
            index=snapshot.calendar.index(default_day),
            disabled=bool(state),
            key=f"research-day-{form_key}-{state['day'] if state else 'independent'}",
        )
        query = st.text_area(
            tr("研究问题", "Research question"),
            saved_task.get(
                "request",
                tr(
                    "整理所选公司的回购计划、进展与结果，列出公告证据。",
                    "Trace the selected companies' buyback plans, progress and outcomes. Cite the filings.",
                ),
            ),
            height=84,
            key=f"research-query-{form_key}",
            help=tr(
                "支持回购追踪，也可用「只看已完成」等状态条件。", "Enter a buyback or repurchase question."
            ),
        )
        if state:
            st.caption(tr("截止日跟随已关联账户。", "The cutoff follows the linked account date."))
        with st.container(gap="small"):
            submitted = st.button(
                tr("运行回购研究", "Run research"),
                type="primary",
                disabled=bool(service_blocker) or not symbols,
                key="run-research",
            )
            if not service_blocker and not symbols:
                st.caption(tr("至少选择一家公司。", "Select at least one company."))
        if service_blocker:
            st.info(service_blocker)
            if snapshot.kind == "source" and config.profile == "fixture":
                if sample_key:
                    st.button(
                        tr("切换到合成样本试跑", "Try the synthetic sample"),
                        key="research-try-fixture",
                        on_click=switch_source,
                        args=(sample_key,),
                    )
                with st.expander(tr("启动真实研究", "Start live research")):
                    st.caption(
                        tr(
                            "在项目根目录执行。若测试模式正在运行，先在启动终端按 Ctrl+C。",
                            "Run from the project root. If fixture mode is running, stop it with Ctrl+C first.",
                        )
                    )
                    st.code(r".\run-wsl.ps1 live", language="powershell")
                    st.code("bash scripts/start.sh live", language="bash")
    if submitted:
        try:
            task = compile_task(query, symbols, as_of, snapshot)
            with st.status(
                tr("正在查询并核验公告…", "Querying and verifying filings…"), expanded=True
            ) as progress:
                st.write(
                    tr(
                        f"回购事件追踪 · {len(symbols)} 家公司 · 截止 {as_of}",
                        f"Buyback research · {len(symbols)} companies · through {as_of}",
                    )
                )
                result = ResearchEngine(config).run(snapshot, task)
                st.session_state["result"] = current_result = result
                st.query_params["run"] = result["id"]
                st.session_state["result_origin"] = "new"
                progress.update(
                    label=tr("研究已结束", "Research finished")
                    if result["status"] != "failed"
                    else tr("研究未完成", "Research failed"),
                    state="complete" if result["status"] != "failed" else "error",
                )
            st.rerun()
        except (ValueError, RuntimeError, OSError) as exc:
            st.error(str(exc))
    with st.container(border=True, key="research-result"):
        st.subheader(tr("研究结果", "Results"))
        if current_result:
            saved = (
                tr("已载入本地保存的研究报告 · ", "Saved report · ")
                if st.session_state.get("result_origin") == "saved"
                else ""
            )
            report_names = "、".join(companies[symbol] for symbol in saved_task["symbols"])
            st.caption(
                f"{saved}{report_names} · "
                + tr(
                    f"截止 {saved_task['as_of']} 15:00 · 运行 {current_result['id'][:8]} · 生成于 {current_result['created_at'][:19]}",
                    f"Through {saved_task['as_of']} 15:00 · run {current_result['id'][:8]} · saved {current_result['created_at'][:19]}",
                )
            )
            if (as_of.isoformat(), set(symbols), query.strip()) != (
                saved_task["as_of"],
                set(saved_task["symbols"]),
                saved_task["request"],
            ):
                st.caption(
                    tr(
                        "条件已调整。下方仍显示最近打开的报告。",
                        "Filters changed. The last opened report is shown below.",
                    )
                )
            show_result(current_result)
        elif st.query_params.get("run"):
            st.info(
                tr(
                    "这份报告与当前资料或账户日期不匹配。可到运行记录选择报告。",
                    "This report does not match the dataset or account date. Choose a report in Run History.",
                )
            )
        else:
            st.caption(
                tr(
                    "这份资料暂无已载入的报告。运行研究或打开历史报告后，可查看公告证据。",
                    "No report is open for this dataset. Run research or open a saved report to see evidence.",
                )
            )
            st.button(tr("查看运行记录", "Browse run history"), on_click=open_page, args=("运行记录",))
    if snapshot.kind == "source" and snapshot.bars:
        with st.expander(tr("研究条件下的历史日线（未复权）", "Historical daily prices (unadjusted)")):
            price_rows = visible_prices(snapshot, as_of, symbols=symbols)
            st.caption(
                tr(f"所选公司截至 {as_of} 收盘的已导入行情。", f"Prices through market close on {as_of}.")
            )
            if price_rows:
                frame = pd.DataFrame(price_rows)
                prices = frame.assign(日期=frame["日期"].map(date.isoformat))
                trading_date = tr("交易日", "Trading date")
                ticker = tr("证券", "Ticker")
                close = tr("收盘价（元）", "Close (CNY)")
                chart = (
                    alt.Chart(prices)
                    .mark_line(point=True)
                    .encode(
                        x=trading_day_axis(sorted(prices["日期"].unique()), title=trading_date),
                        y=alt.Y("收盘:Q", title=close, scale=alt.Scale(zero=False)),
                        color=alt.Color("证券:N", title=ticker),
                        tooltip=[
                            alt.Tooltip("日期:N", title=trading_date),
                            alt.Tooltip("证券:N", title=ticker),
                            alt.Tooltip("收盘:Q", title=close, format=".2f"),
                        ],
                    )
                )
                st.altair_chart(chart, width="stretch", key="historical-prices")
                st.dataframe(
                    frame,
                    hide_index=True,
                    width="stretch",
                    column_config={
                        "证券": ticker,
                        "日期": trading_date,
                        "开盘": tr("开盘", "Open"),
                        "最高": tr("最高", "High"),
                        "最低": tr("最低", "Low"),
                        "收盘": tr("收盘", "Close"),
                        "前收盘": tr("前收盘", "Previous close"),
                        "成交量（股）": tr("成交量（股）", "Volume (shares)"),
                    },
                )
            else:
                st.info(tr("截止日前暂无已导入日线。", "No prices were imported for this cutoff."))
    with st.expander(
        tr("公告和行情来源", "Filing and market sources")
        if snapshot.bars
        else tr("公告来源", "Filing sources")
    ):
        show_snapshot_details(snapshot)
elif page == "公告证据":
    show_section_intro(
        page_labels[page],
        tr("并排核对一份回购方案及对应公告。", "Read a buyback plan and its matched update side by side."),
    )
    if not current_result or not current_result["events"]:
        if current_result:
            st.info(tr("当前报告没有返回可查看的公告配对。", "The selected report returned no filing pairs."))
        else:
            st.info(
                tr(
                    "当前资料还未载入研究报告。可在研究条件发起查询，或打开运行记录。",
                    "No report is open for this dataset. Run research or open a saved report.",
                )
            )
        st.button(tr("查看运行记录", "Browse run history"), on_click=open_page, args=("运行记录",))
        st.link_button(tr("浏览案例公告", "Replay case filings"), app_url(view="cases"))
    else:
        events = current_result["events"]
        with st.container(border=True, key="evidence-scope"):
            report_id = current_result["id"]
            last_run, last_index = st.session_state.get("last_filing", (None, 0))
            index = st.selectbox(
                tr("进展或结果公告", "Filing to inspect"),
                range(len(events)),
                index=last_index if last_run == report_id else 0,
                format_func=lambda i: (
                    f"{event_label(events[i]['status'])} · {events[i]['evidence'][-1]['title']}"
                ),
                key=localized_key(f"evidence-selection-{report_id}"),
            )
            st.session_state["last_filing"] = (report_id, index)
            event = events[index]
            first_day = event["available_at"][:10]
            cutoff = current_result["task"]["as_of"]
            status, dates = st.columns([1, 5], vertical_alignment="center")
            status.badge(
                event_label(event["status"]), color="green" if event["status"] == "已完成" else "blue"
            )
            dates.caption(
                tr(
                    f"首次可见 {first_day} · 研究截止 {cutoff}",
                    f"First visible {first_day} · cutoff {cutoff}",
                )
            )
        if (
            event["status"] != "待核验"
            and event["display_label"]
            and event["display_label"] != event["status"]
        ):
            initial = event_label(event["display_label"])
            reviewed = event_label(event["status"])
            st.warning(
                tr(
                    f"初判为「{initial}」，复核为「{reviewed}」。",
                    f"Initial judgment: {initial}. Reviewed: {reviewed}.",
                )
            )
        evidence_labels = [tr("回购计划", "Buyback plan"), tr("进展或结果公告", "Update or result")]
        with st.container(horizontal=True, vertical_alignment="distribute", key="evidence-pair", gap="small"):
            for i, (label, evidence) in enumerate(zip(evidence_labels, event["evidence"])):
                with st.container(border=True, height="stretch", key=f"paired-filing-{i}"):
                    st.caption(label)
                    st.subheader(evidence["title"])
                    with st.container(gap="small", key=f"filing-footer-{i}"):
                        st.caption(
                            tr(f"披露于 {evidence['published_at']}", f"Disclosed {evidence['published_at']}")
                        )
                        if evidence["url"].startswith("https://"):
                            st.link_button(
                                tr("打开公告来源", "Open source PDF"),
                                evidence["url"],
                                icon=":material/open_in_new:",
                            )
                        else:
                            st.caption(
                                tr("自编演示正文，无真实上市公司来源", "Synthetic filing for demonstration")
                            )
        with st.expander(tr("阅读全文", "Read full filing text")):
            for tab, evidence in zip(st.tabs(evidence_labels), event["evidence"]):
                with tab:
                    original = evidence.get("text") or "\n".join(
                        item["text"] for item in evidence["paragraphs"]
                    )
                    show_document_text(original)
        if any(bar.symbol == event["symbol"] for bar in snapshot.bars):
            st.button(
                tr("用这份证据开始模拟", "Start a paper trade from this evidence"),
                on_click=to_order,
                args=(event["symbol"], current_result["id"], account_id),
                type="primary",
            )
        with st.expander(tr("模型判断详情", "Model judgment details")):
            score = event.get("evidence_score")
            st.write(
                f"初判 {event['display_label'] or '未提供'} · 证据完整度 {score:.2f}/2"
                if score is not None
                else f"初判 {event['display_label'] or '未提供'} · 证据完整度未评分"
            )
    if current_result and current_result["pending"]:
        with st.expander(tr("待核验项目", "Items needing review"), expanded=True):
            st.dataframe(pd.DataFrame(current_result["pending"]))

elif page == "JEVDB 诊断":
    show_section_intro(
        page_labels[page],
        tr("在同一份资料上比较四种 JEVDB 判断路径。", "Compare four JEVDB execution modes on the same data."),
    )
    with st.container(border=True, key="contrast-controls"):
        st.badge(source_label(source_key), color="blue" if snapshot.kind == "source" else "gray")
        use_report = current_result and st.checkbox(
            tr("沿用当前研究的公司和日期", "Use the current report's companies and date"),
            value=True,
            key="contrast-use-report",
        )
        company_names = {company.symbol: company.name for company in snapshot.companies}
        cutoff_default = (
            default_research_day(snapshot)
            if snapshot.kind == "source"
            else snapshot.calendar[min(3, len(snapshot.calendar) - 1)]
        )
        last_day = date.fromisoformat(state["day"]) if state else snapshot.calendar[-1]
        days = [day for day in snapshot.calendar if day <= last_day]
        scope_key = f"{snapshot.digest}-{last_day}"
        if use_report:
            # 沿用报告时锁定证券池和截止日，让对照沿用原来的公告范围。
            cutoff_default = date.fromisoformat(current_result["task"]["as_of"])
            initial_symbols = current_result["task"]["symbols"]
            scope_key += f"-{current_result['id']}"
        else:
            cutoff_default = min(requested_day or cutoff_default, last_day)
            initial_symbols = list(company_names)
        left, right = st.columns([2, 1])
        benchmark_symbols = left.multiselect(
            tr("对照公司", "Companies to compare"),
            list(company_names),
            default=initial_symbols,
            format_func=company_names.__getitem__,
            disabled=bool(use_report),
            key=f"contrast-companies-{scope_key}",
        )
        benchmark_day = right.selectbox(
            tr("对照截止日", "Benchmark cutoff"),
            days,
            index=days.index(cutoff_default),
            disabled=bool(use_report),
            key=f"contrast-day-{scope_key}",
        )
        st.caption(
            tr(
                f"资料包含 {snapshot.calendar[0]} 至 {last_day} 的 {len(days)} 个可选交易日。",
                f"This selection covers {len(days)} trading sessions from {snapshot.calendar[0]} to {last_day}.",
            )
        )
        with st.container(gap="small"):
            compare = st.button(
                tr("运行四组对照（各重复 2 次）", "Run 4 methods × 2 repeats"),
                type="primary",
                disabled=bool(service_blocker) or not benchmark_symbols,
                key="run-benchmark",
            )
            if service_blocker:
                st.caption(service_blocker)
            elif not benchmark_symbols:
                st.caption(tr("至少选择一家公司。", "Select at least one company."))
            elif config.profile == "live":
                st.caption(
                    tr(
                        "本次运行包含 8 次对照执行，会使用 Codex 额度。",
                        "This runs 8 benchmark iterations and uses Codex quota.",
                    )
                )
        if service_blocker and config.profile == "fixture" and sample_key != source_key and sample_key:
            st.button(
                tr("切换到合成样本试跑", "Try the synthetic sample"),
                on_click=switch_source,
                args=(sample_key,),
            )
    benchmark_scope = {
        "snapshot": snapshot.digest,
        "profile": report_profile,
        "as_of": benchmark_day.isoformat(),
        "symbols": benchmark_symbols,
    }
    if benchmark_symbols:
        codes = ", ".join(benchmark_symbols)
        st.caption(
            tr(
                f"对照范围 · 证券池 {codes} · 截止 {benchmark_day}",
                f"Benchmark scope · {codes} · through {benchmark_day}",
            )
        )
    saved = latest_benchmark(config.runtime / "experiments", **benchmark_scope) if benchmark_symbols else None
    result_area = st.container()
    if compare:
        try:
            with result_area:
                report = run_benchmark_with_progress(benchmark_day, benchmark_symbols)
                show_benchmark_results(report)
        except (ValueError, RuntimeError, OSError) as exc:
            st.error(tr(f"对照实验无法运行 · {exc}", f"Benchmark failed · {exc}"))
    else:
        with result_area:
            if saved:
                show_saved_benchmark(saved)
            else:
                st.info(
                    tr(
                        "当前公司和日期没有保存的对照结果。",
                        "No benchmark is saved for these companies and date.",
                    )
                )
                st.link_button(tr("看真实公告筛选评测", "Open the filing audit"), app_url(view="evaluation"))
    with st.expander(tr("方法、查询与复核记录", "Methods, queries and review log")):
        st.write(
            tr(
                "四种方法依次比较直接复核、只做初判、初判后复核，以及先筛选候选再初判与复核。"
                "每轮的汇总比较最后两种方法。",
                "The four methods are review only, initial judgment only, initial judgment plus review, and candidate screening before judgment. The summary compares the last two.",
            )
        )
        if config.profile == "live":
            st.caption(
                tr(
                    "Laya 做本地初判，Codex 做复核。默认复核全部级联布尔判断。",
                    "Laya makes the local judgment. Codex reviews every Boolean result in the default cascade.",
                )
            )
        queries = current_result.get("queries", []) if current_result else []
        if queries:
            item_index = st.selectbox(
                tr("选择查询", "Select a query"),
                range(len(queries)),
                format_func=lambda i: queries[i]["tool"],
            )
            item = queries[item_index]
            st.code(item["sql"], language="sql")
            st.code(item["explain"], language="text")
            st.json(item["stats"])
        else:
            st.caption(tr("这份研究没有可显示的查询记录。", "No query log is available for this report."))

elif page == "模拟账户":
    context = None
    if run_id := st.query_params.get("run"):
        report = latest_workspace_report(config.runtime / "runs", snapshot, report_profile, run_id=run_id)
        market_symbols = {bar.symbol for bar in snapshot.bars}
        symbols = (
            list(
                dict.fromkeys(
                    event["symbol"] for event in report["events"] if event["symbol"] in market_symbols
                )
            )
            if report
            else []
        )
        symbol = st.query_params.get("order_symbol", symbols[0] if symbols else None)
        if symbol in symbols:
            context = {
                "run_id": report["id"],
                "as_of": report["task"]["as_of"],
                "snapshot_sha256": snapshot.digest,
                "symbol": symbol,
            }
            label, action = st.columns([3, 1], vertical_alignment="center")
            label.caption(
                tr(
                    f"关联研究 · {symbol} · 截至 {context['as_of']} · 报告 {run_id[:8]}",
                    f"Linked research · {symbol} · through {context['as_of']} · run {run_id[:8]}",
                )
            )
            action.button(
                tr("解除研究关联", "Unlink research"), on_click=clear_query, args=("run", "order_symbol")
            )
        else:
            st.info(
                tr(
                    "链接中的研究证据不适用于当前行情。可以独立委托。",
                    "The linked evidence does not match this dataset. You can place an independent order.",
                )
            )
            clear_query("run", "order_symbol")
    show_independent_account(ledger, state, context, dock_status=dock_status)

elif page == "运行记录":
    header(
        page_labels[page], tr("按资料查找先前的研究报告。", "Find a saved research report for this dataset.")
    )
    runs = [
        r
        for r in history(config.runtime / "runs")
        if r["snapshot"]["sha256"] == snapshot.digest
        and r["profile"] == report_profile
        and r["mode"] == "full"
        and r.get("enriched") is not False
    ]
    report_labels = {
        run["id"]: f"{run['task']['as_of']} · {', '.join(run['task']['symbols'])}"
        f" · {run['created_at'][:19]} · {run['id'][:8]}"
        for run in runs
    }
    chosen = None
    with st.container(border=True, key="history-controls"):
        st.badge(source_label(source_key), color="blue" if snapshot.kind == "source" else "gray")
        if runs:
            term = (
                st.text_input(
                    tr("搜索运行记录", "Search run history"),
                    placeholder=tr("日期、证券代码或运行编号…", "Date, ticker or run ID…"),
                    key=f"history-search-{snapshot.digest}",
                )
                .strip()
                .casefold()
            )
            options = [key for key, label in report_labels.items() if term in f"{label} {key}".casefold()]
            if options:
                current = st.query_params.get("run")
                chosen = st.selectbox(
                    tr("选择历史报告", "Saved report"),
                    options,
                    index=options.index(current) if current in options else 0,
                    format_func=report_labels.__getitem__,
                    key=f"history-{snapshot.digest}",
                )
            else:
                st.info(
                    tr(
                        "没有匹配的报告。可清空搜索查看全部。",
                        "No matching reports. Clear the search to see all runs.",
                    )
                )
        else:
            st.info(
                tr(
                    "这份资料暂无本机记录。可先运行研究，或到案例演示查看原公告。",
                    "No local reports for this dataset. Run research or replay the source filings in Case Demos.",
                )
            )
            st.button(tr("去研究工作台", "Go to research"), on_click=open_page, args=("研究工作台",))
    if chosen:
        selected_report = next(run for run in runs if run["id"] == chosen)
        st.query_params["run"] = selected_report["id"]
        with st.container(border=True, key="saved-research"):
            st.button(
                tr("载入并返回研究工作台", "Open in research"),
                on_click=open_report,
                args=(selected_report, "研究工作台"),
            )
            show_result(selected_report)
    if st.session_state.pop("snapshot-imported", False):
        st.success(
            tr("快照已通过结构与哈希校验，可从左栏选择。", "Snapshot validated and added to the sidebar.")
        )
    with st.expander(tr("导入已核验的 JSON 快照", "Import a verified JSON snapshot")):
        st.caption(
            tr(
                "快照格式见数据契约。导入后可在左栏选择。真实资料的新研究需要 live 服务。",
                "See the data contract for the format. Select the imported dataset from the sidebar. Historical research needs live mode.",
            )
        )
        uploaded = st.file_uploader(tr("选择快照", "Choose snapshot"), type=["json"], key="snapshot-upload")
        if uploaded and st.button(tr("校验并保存快照", "Validate and save")):
            try:
                imported = Snapshot.model_validate_json(uploaded.getvalue())
                target = config.root / "data" / "local" / f"snapshot-{imported.digest[:16]}.json"
                write_snapshot(imported, target)
                st.session_state["snapshot-imported"] = True
                # 资料列表在页首扫描。重新运行后刚保存的快照就能出现在左栏。
                st.rerun()
            except (OSError, ValueError) as exc:
                st.error(f"导入失败：{exc}")
st.caption(
    tr(
        "JEVStock · 历史回放软件原型 · 上海时区",
        "JEVStock · Historical research and paper trading · Shanghai time",
    )
)
