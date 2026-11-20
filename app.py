"""Local Streamlit UI: user task -> visible tool trace -> evidence -> manual paper orders."""

import json
from datetime import date

import pandas as pd
import streamlit as st

from jevstock.account_page import show_independent_account
from jevstock.case_page import CASE_PAGE, show_cases
from jevstock.catalog import default_research_day, snapshot_catalog, visible_prices
from jevstock.config import settings
from jevstock.data import Snapshot, demo_snapshot, write_snapshot
from jevstock.evaluation_page import EVALUATION_PAGE, show_pair_evaluation
from jevstock.experiments import benchmark, latest_benchmark
from jevstock.research import ResearchEngine, compile_task, history, latest_workspace_report
from jevstock.trading import Ledger
from jevstock.workspace import show_service, show_topbar

BENCHMARK_METHODS = {
    "slow": "只用复核",
    "fast": "只用初判",
    "cascade": "初判后复核",
    "full": "先筛选公告对，再判断",
}
st.set_page_config(page_title="JEVStock · 回购研究台", page_icon="◈", layout="wide")
st.markdown(
    """<style>
.block-container{padding-top:2.9rem;max-width:1320px}
[data-testid="stMain"] h1{letter-spacing:-.035em}
[data-testid="stApp"] button[kind="primary"]:not(:disabled){
    color:light-dark(#ffffff,#101115);
}
.st-key-workspace [role="radiogroup"] label{
    min-height:2.5rem;padding:.4rem .6rem;border-radius:.75rem;width:100%;
}
.st-key-workspace [role="radiogroup"] label:hover{
    background:color-mix(in srgb,currentColor 5%,transparent);
}
.st-key-workspace [role="radiogroup"] label:has(input:checked){
    background:color-mix(in srgb,currentColor 9%,transparent);
}
.st-key-case-controls,.st-key-case-stage,.st-key-replay-overview,.st-key-manual-account,
.st-key-service-status,.st-key-account-clock,.st-key-paper-chart{
    background:color-mix(in srgb,currentColor 4%,transparent);
    border-radius:1rem;
}
</style>""",
    unsafe_allow_html=True,
)
config = settings()
views = {
    CASE_PAGE: "cases",
    "研究工作台": "research",
    "模拟账户": "account",
    EVALUATION_PAGE: "evaluation",
    "运行记录": "history",
    "公告证据": "evidence",
    "JEVDB 诊断": "diagnostics",
}
workspaces = [CASE_PAGE, "研究工作台", "模拟账户", EVALUATION_PAGE, "运行记录"]
workspace_help = {
    CASE_PAGE: "按历史日期看公告，做示例买卖和策略对照。",
    "研究工作台": "自己选公司和日期，查公告关系与模型依据。",
    "模拟账户": "自填限价委托，逐日查看成交、持仓与权益。",
    EVALUATION_PAGE: "用人工核对的公告配对检查筛选规则。",
    "运行记录": "恢复保存的研究报告与公告证据。",
}
requested_view = st.query_params.get("view")
legacy_cases = {
    "saic": ("saic", "replay"),
    "replay": ("wuxi-third", "replay"),
    "strategies": ("saic", "rules"),
}


def open_page(name):
    st.session_state["page"] = name
    st.session_state["workspace"] = name if name in workspaces else "研究工作台"


def switch_workspace():
    open_page(st.session_state["workspace"])


if "workspace" not in st.session_state:
    default_page = "研究工作台" if st.query_params.get("dataset") and not requested_view else CASE_PAGE
    target = next((name for name, route in views.items() if route == requested_view), default_page)
    open_page(target)
with st.sidebar:
    st.markdown("### JEVStock")
    workspace = st.radio("工作区", workspaces, key="workspace", on_change=switch_workspace)
    st.caption(workspace_help[workspace])
    if workspace == "研究工作台":
        evidence_nav, diagnostics_nav = st.columns(2)
        evidence_nav.button("公告证据", on_click=open_page, args=("公告证据",), width="stretch")
        diagnostics_nav.button("配对对照", on_click=open_page, args=("JEVDB 诊断",), width="stretch")
    inference_ready = show_service(config)
page = st.session_state["page"]
show_topbar(page)

if page == CASE_PAGE:
    default_case, default_step = legacy_cases.get(requested_view, ("saic", "replay"))
    show_cases(config, default_case=default_case, default_step=default_step)
    st.query_params["view"] = views[page]
    st.stop()
st.query_params["view"] = views[page]
if page == EVALUATION_PAGE:
    show_pair_evaluation(config)
    st.stop()

datasets, dataset_errors = snapshot_catalog(config.root)
dataset_ids = [s.id for _, s in datasets]
requested_dataset = st.query_params.get("dataset")
dataset_index = dataset_ids.index(requested_dataset) if requested_dataset in dataset_ids else 0
if config.profile == "fixture" and not requested_dataset:
    dataset_index = next((i for i, (_, s) in enumerate(datasets) if s.kind == "synthetic"), 0)

with st.sidebar:
    st.markdown("**数据范围**")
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
    with st.expander("数据来源"):
        st.caption(f"{snapshot.id} · SHA256 {snapshot.digest[:12]}")
        st.caption(snapshot.description)
        st.write(snapshot.source_note)

ledger = Ledger(config.runtime / "ledger.sqlite", snapshot)
accounts = ledger.accounts()
account_ids = [a["id"] for a in accounts]
if page == "模拟账户":
    st.title("模拟账户")
    st.caption("用所选行情自主练习限价委托。案例演示使用各自的练习账户。")
    account_controls = st.container(border=True, key="manual-account")
else:
    account_controls = st.sidebar.expander("关联模拟账户") if accounts else st.sidebar
with account_controls:
    if "next_account" in st.session_state:
        st.session_state["selected_account"] = st.session_state.pop("next_account")
    if "selected_account" not in st.session_state:
        saved_account = st.query_params.get("account")
        st.session_state["selected_account"] = saved_account if saved_account in account_ids else None
    if st.session_state["selected_account"] not in [None, *account_ids]:
        st.session_state["selected_account"] = None
    if page == "模拟账户" and account_ids and not st.session_state["selected_account"]:
        st.session_state["selected_account"] = account_ids[-1]
    account_id = (
        st.selectbox(
            "当前账户" if page == "模拟账户" else "关联账户（可选）",
            account_ids if page == "模拟账户" else [None, *account_ids],
            key="selected_account",
            placeholder="不选择账户（独立研究）",
            format_func=lambda x: (
                "不选择账户（独立研究）" if x is None else next(a["name"] for a in accounts if a["id"] == x)
            ),
        )
        if accounts
        else None
    )
    if page == "模拟账户":
        st.caption(snapshot.description)
    if account_id:
        st.query_params["account"] = account_id
    elif "account" in st.query_params:
        del st.query_params["account"]
state = ledger.state(account_id) if account_id else None
can_run_research = inference_ready and (config.profile == "live" or snapshot.kind == "synthetic")
requested_day = next(
    (day for day in snapshot.calendar if day.isoformat() == st.query_params.get("as_of")), None
)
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
        "live" if snapshot.kind == "source" else config.profile,
        state["day"] if state else None,
        st.query_params.get("run"),
        task=compile_task(
            "整理回购", [company.symbol for company in snapshot.companies], requested_day, snapshot
        )
        if requested_day and not st.query_params.get("run")
        else None,
    )
    if current_result:
        st.session_state["result"] = current_result
        st.session_state["result_origin"] = "saved"


def header(title, subtitle):
    st.title(title)
    st.caption(subtitle)


def to_order(symbol, report_id, as_of):
    st.session_state["order_symbol"] = symbol
    st.session_state["research_context"] = {
        "run_id": report_id,
        "as_of": as_of,
        "snapshot_sha256": snapshot.digest,
    }
    open_page("模拟账户")


def open_report(report, page):
    st.session_state["result"] = report
    st.session_state["result_origin"] = "saved"
    st.query_params["run"] = report["id"]
    open_page(page)


def show_result(result):
    if result["status"] == "failed":
        st.error("研究未完成。展开运行详情查看出错环节。")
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
        can_open = not state or result["task"]["as_of"] <= state["day"]
        left, right = st.columns(2)
        left.button(
            "查看公告证据",
            on_click=open_report,
            args=(result, "公告证据"),
            key=f"evidence-{result['id']}",
            type="primary",
            disabled=not can_open,
        )
        right.button(
            "查看配对对照",
            on_click=open_report,
            args=(result, "JEVDB 诊断"),
            key=f"diagnostics-{result['id']}",
            disabled=not can_open,
        )
    elif result["status"] != "failed" and not result.get("conclusion"):
        st.info("该时间和证券池内没有返回匹配事件，可检查公告覆盖范围。")
    with st.expander("运行详情与报告下载"):
        st.caption("判断方式 · " + ("合成测试规则" if result["profile"] == "fixture" else "真实模型核验"))
        if result.get("error"):
            st.code(result["error"], language="text")
        if result.get("steps"):
            st.dataframe(pd.DataFrame(result["steps"]), hide_index=True)
        st.download_button(
            "下载研究报告 JSON",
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
    st.dataframe(pd.DataFrame(comparisons), hide_index=True, width="stretch")
    st.caption("「一致」表示同一轮筛选前后返回的公告 ID 配对相同。")
    if comparisons and all(row["配对结果"] == "一致" for row in comparisons):
        if all(row["少判对数"] == 0 for row in comparisons):
            st.info("这组结果的配对一致，筛选前后的实际判断量相同。")
        elif all((row["少判对数"] or 0) >= 0 for row in comparisons):
            st.success("先筛选减少了实际判断量，返回的公告配对保持一致。")
    if differences:
        st.warning("筛选前后的配对有差异。")
        st.dataframe(pd.DataFrame(differences), hide_index=True, width="stretch")
    if not details:
        return

    statuses = {"completed": "完成", "partial": "部分完成", "failed": "失败"}
    with st.expander("四组运行明细与下载"):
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


def show_saved_benchmark(report, *, details=True):
    saved_at = report.get("created_at")
    st.caption("已载入本机保存的对照结果" + (f" · {saved_at[:19]}" if saved_at else ""))
    show_benchmark_results(report, details=details)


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


if page == "研究工作台":
    header("研究工作台", "查询选定日期前能看到的回购方案、进展和完成证据。")
    if snapshot.kind == "source":
        with st.expander("历史数据来源与适用范围"):
            st.write(snapshot.description)
            st.write(snapshot.source_note)
    saved_task = current_result["task"] if current_result else {}
    if current_result:
        st.subheader("研究结果")
        if st.session_state.get("result_origin") == "saved":
            st.info("已载入本地保存的研究报告。")
        st.caption(
            f"研究截止：{saved_task['as_of']} · 证券：{', '.join(saved_task['symbols'])} · "
            f"生成时间：{current_result['created_at'][:19]} · 运行 {current_result['id'][:8]}"
        )
        st.write("研究需求：" + saved_task["request"])
        show_result(current_result)
        st.divider()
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
            else requested_day or default_research_day(snapshot)
        )
        as_of = right.selectbox(
            "历史截止日（当日 15:00）",
            snapshot.calendar,
            index=snapshot.calendar.index(default_day),
            disabled=bool(state),
        )
        if state:
            st.caption("已关联模拟账户，研究截止日与账户日期一致。")
        if not can_run_research:
            st.caption(
                "启动真实模型服务后可重新核验。"
                if snapshot.kind == "source"
                else "启动推理服务后可运行研究。"
            )
        submitted = st.form_submit_button("运行回购研究", type="primary", disabled=not can_run_research)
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
elif page == "公告证据":
    st.button("← 研究工作台", on_click=open_page, args=("研究工作台",))
    header("公告证据", "把每条进展与回购方案并排核对。")
    if not current_result or not current_result["events"]:
        st.info("当前报告没有可查看的公告配对。")
        st.button("返回研究工作台", on_click=open_page, args=("研究工作台",), type="primary")
    else:
        events = current_result["events"]
        index = st.selectbox(
            "查看哪条进展或结果公告",
            range(len(events)),
            format_func=lambda i: f"{events[i]['evidence'][-1]['title']} · {events[i]['status']}",
            key=f"evidence-selection-{current_result['id']}",
        )
        event = events[index]
        st.caption(f"研究截止日 {current_result['task']['as_of']}")
        a, b = st.columns(2)
        with a.container(border=True):
            st.caption("核验状态")
            st.badge(event["status"], color="green" if event["status"] == "已完成" else "blue")
        with b.container(border=True):
            st.caption("首次可见日")
            st.write(event["available_at"][:10])
        if (
            event["status"] != "待核验"
            and event["display_label"]
            and event["display_label"] != event["status"]
        ):
            st.warning(f"初判为「{event['display_label']}」，复核为「{event['status']}」。")
        for column, evidence in zip(st.columns(2), event["evidence"]):
            with column, st.container(border=True):
                st.subheader("回购计划" if evidence == event["evidence"][0] else "进展公告")
                st.write(evidence["title"])
                st.caption(f"披露于 {evidence['published_at']}")
                if evidence["url"].startswith("https://"):
                    st.link_button("打开公告来源", evidence["url"])
                else:
                    st.caption("自编演示正文，无真实上市公司来源")
                with st.expander("查看提取正文"):
                    for paragraph in evidence["paragraphs"]:
                        st.text(f"[{paragraph['number']}] {paragraph['text']}")
        if snapshot.bars:
            st.button(
                "用这份证据开始模拟",
                on_click=to_order,
                args=(event["symbol"], current_result["id"], current_result["task"]["as_of"]),
                type="primary",
            )
        with st.expander("模型判断详情"):
            score = event.get("evidence_score")
            st.write(
                f"初判 {event['display_label'] or '未提供'} · 证据完整度 {score:.2f}/2"
                if score is not None
                else f"初判 {event['display_label'] or '未提供'} · 证据完整度未评分"
            )
    if current_result and current_result["pending"]:
        with st.expander("待核验项目", expanded=True):
            st.dataframe(pd.DataFrame(current_result["pending"]))

elif page == "JEVDB 诊断":
    st.button("← 研究工作台", on_click=open_page, args=("研究工作台",))
    header("公告配对对照", "查看先筛选再判断后，处理的公告对有没有减少，找到的配对有没有变。")
    if current_result and st.checkbox("沿用当前研究的公司和日期", value=True):
        benchmark_symbols = current_result["task"]["symbols"]
        benchmark_day = date.fromisoformat(current_result["task"]["as_of"])
    else:
        benchmark_symbols = [company.symbol for company in snapshot.companies]
        benchmark_day = (
            date.fromisoformat(state["day"])
            if state
            else snapshot.calendar[min(3, len(snapshot.calendar) - 1)]
        )
    benchmark_profile = "live" if snapshot.kind == "source" else config.profile
    benchmark_scope = {
        "snapshot": snapshot.digest,
        "profile": benchmark_profile,
        "as_of": benchmark_day.isoformat(),
        "symbols": benchmark_symbols,
    }
    st.caption(f"对照范围 · 证券池 {', '.join(benchmark_symbols)} · 截止 {benchmark_day}")
    saved = latest_benchmark(config.runtime / "experiments", **benchmark_scope)
    result_area = st.container()
    if st.button(
        "运行四组对照（各重复 2 次）", type="secondary" if saved else "primary", disabled=not can_run_research
    ):
        try:
            with result_area:
                report = run_benchmark_with_progress(benchmark_day, benchmark_symbols)
                show_benchmark_results(report)
        except (ValueError, RuntimeError, OSError) as exc:
            st.error(f"对照实验无法运行：{exc}")
    else:
        with result_area:
            if saved:
                show_saved_benchmark(saved)
            else:
                st.info("这个日期和公司范围内暂无已保存的四组对照。")
    if not can_run_research:
        st.caption("运行新对照需要与当前资料匹配的推理服务。")
    elif config.profile == "live":
        st.caption("新对照会调用真实模型，也会消耗 Codex 额度。")
    with st.expander("方法、查询与复核记录"):
        st.link_button("看真实公告筛选评测", "?view=evaluation")
        st.write(
            "四种方法依次比较直接复核、只做初判、初判后复核，以及先筛选候选再初判与复核。"
            "每轮的汇总比较最后两种方法。"
        )
        if config.profile == "live":
            st.caption("Laya 做本地初判，Codex 做联网复核。默认复核全部级联布尔初判。")
        queries = current_result.get("queries", []) if current_result else []
        if queries:
            item_index = st.selectbox(
                "选择查询",
                range(len(queries)),
                format_func=lambda i: queries[i]["tool"],
            )
            item = queries[item_index]
            st.code(item["sql"], language="sql")
            st.code(item["explain"], language="text")
            st.json(item["stats"])
        else:
            st.caption("这份研究没有可显示的查询记录。")

elif page == "模拟账户":
    context = st.session_state.get("research_context")
    if context and context["snapshot_sha256"] != snapshot.digest:
        context = None
    if (
        not context
        and current_result
        and current_result["events"]
        and st.query_params.get("run") == current_result["id"]
    ):
        context = {
            "run_id": current_result["id"],
            "as_of": current_result["task"]["as_of"],
            "snapshot_sha256": snapshot.digest,
        }
    show_independent_account(ledger, state, context)

elif page == "运行记录":
    header("运行记录", "选择一份已经保存的研究报告，查看当时的结果。")
    runs = [
        r
        for r in history(config.runtime / "runs")
        if r["snapshot"]["sha256"] == snapshot.digest and r.get("enriched") is not False
    ]
    if runs:
        chosen = st.selectbox(
            "选择历史报告",
            range(len(runs)),
            format_func=lambda i: (
                f"截至 {runs[i]['task']['as_of']} · {', '.join(runs[i]['task']['symbols'])}"
                f" · {runs[i]['created_at'][:19]} · {runs[i]['id'][:8]}"
            ),
        )
        selected_report = runs[chosen]
        if state and selected_report["task"]["as_of"] > state["day"]:
            st.warning("这份报告晚于当前账户日期。推进账户日期或取消关联账户后可查看。")
        else:
            st.button("载入并返回研究工作台", on_click=open_report, args=(selected_report, "研究工作台"))
            show_result(selected_report)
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
                target = config.root / "data" / "local" / f"snapshot-{imported.digest[:16]}.json"
                write_snapshot(imported, target)
                st.success("快照已通过结构与哈希校验；可从侧栏选择")
            except (OSError, ValueError) as exc:
                st.error(f"导入失败：{exc}")
st.caption("JEVStock · 历史回放软件原型 · 上海时区 · 公告研究结果不直接触发交易")
