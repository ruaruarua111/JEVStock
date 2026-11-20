"""Local Streamlit UI: user task -> visible tool trace -> evidence -> manual paper orders."""

import json
from collections import Counter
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
from jevstock.presentation import APP_STYLE, show_document_text
from jevstock.research import ResearchEngine, compile_task, history, latest_workspace_report
from jevstock.trading import Ledger
from jevstock.workspace import show_service, show_snapshot_details, show_topbar

BENCHMARK_METHODS = {
    "slow": "只用复核",
    "fast": "只用初判",
    "cascade": "初判后复核",
    "full": "先筛选公告对，再判断",
}
st.set_page_config(page_title="JEVStock · 回购研究台", page_icon="◈", layout="wide")
st.html(APP_STYLE)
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
research_pages = {"研究工作台", "公告证据", "JEVDB 诊断"}
workspace_help = {
    CASE_PAGE: "从正文选案例和观察日。",
    "研究工作台": "用上方资料核验回购公告。",
    "模拟账户": "账户和委托在正文操作。",
    EVALUATION_PAGE: "从正文选评测样本，查看筛选是否漏掉正确配对。",
    "运行记录": "查看上方资料的已保存报告。",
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


def clear_query(*keys):
    for key in keys:
        if key in st.query_params:
            del st.query_params[key]


def switch_workspace():
    target = st.session_state["workspace"]
    previous = st.session_state["page"]
    if target == "模拟账户" or previous == "模拟账户":
        clear_query("account", "run", "as_of", "order_symbol")
    open_page(target)


if "workspace" not in st.session_state:
    default_page = "研究工作台" if st.query_params.get("dataset") and not requested_view else CASE_PAGE
    target = next((name for name, route in views.items() if route == requested_view), default_page)
    open_page(target)
page = st.session_state["page"]
st.query_params["view"] = views[page]
with st.sidebar:
    st.html('<div class="jev-brand"><span class="jev-icon" aria-hidden="true">◈</span>JEVStock</div>')
    source_area = (
        st.container(border=True, key="sidebar-source") if page not in {CASE_PAGE, EVALUATION_PAGE} else None
    )
    with st.container(key="sidebar-navigation"):
        workspace = st.radio("工作区", workspaces, key="workspace", on_change=switch_workspace)
        st.caption(workspace_help[workspace])
        if page in research_pages:
            evidence_nav, diagnostics_nav = st.columns(2)
            evidence_nav.button("公告证据", on_click=open_page, args=("公告证据",), width="stretch")
            diagnostics_nav.button("配对对照", on_click=open_page, args=("JEVDB 诊断",), width="stretch")
    service_area = st.container(key="sidebar-footer")

with service_area:
    inference_ready = show_service(config)
show_topbar(page)

if page == CASE_PAGE:
    clear_query("dataset", "account", "run", "as_of", "order_symbol", "study")
    default_case, default_step = legacy_cases.get(requested_view, ("saic", "replay"))
    show_cases(config, default_case=default_case, default_step=default_step)
    st.stop()
clear_query("case", "on", "step", "demo")
if page == EVALUATION_PAGE:
    clear_query("dataset", "account", "run", "as_of", "order_symbol")
    show_pair_evaluation(config)
    st.stop()
clear_query("study")

datasets, dataset_errors = snapshot_catalog(config.root)
sources = {}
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
    st.title("模拟账户")
    st.info("本机尚无可用于模拟的行情。先按案例演示页的提示准备上汽或药明康德的历史行情。")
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
    key: "、".join(c.name for c in item.companies)
    + (" · 真实历史" if item.kind == "source" else " · 合成测试")
    for key, item in sources.items()
}
label_counts = Counter(source_labels.values())
source_label = {
    key: f"{label} · {key}" if label_counts[label] > 1 else label for key, label in source_labels.items()
}.__getitem__


with source_area:
    source_key = st.selectbox(
        "行情资料" if page == "模拟账户" else "研究资料",
        source_keys,
        index=source_keys.index(initial_source),
        format_func=source_label,
        key="source-selection",
    )
    snapshot = sources[source_key]
    st.caption("此页的账户仅使用这份行情。" if page == "模拟账户" else "切换后更新右侧公司和记录。")
    for error in dataset_errors:
        st.warning("未载入无效快照：" + error)
    if requested_dataset and requested_dataset not in sources:
        st.caption("链接中的资料在此页不可用。")
if requested_dataset and requested_dataset != source_key:
    clear_query("run", "as_of", "account", "order_symbol")
st.session_state["active_source"] = source_key
st.query_params["dataset"] = source_key

ledger = Ledger(config.runtime / "ledger.sqlite", snapshot) if page != "运行记录" else None
accounts = ledger.accounts() if ledger else []
account_ids = [a["id"] for a in accounts]
account_labels = {a["id"]: f"{a['name']} · {a['day']} · {a['id'][:6]}" for a in accounts}
saved_account = st.query_params.get("account")
account_id = None
if page == "模拟账户":
    st.title("模拟账户")
    st.caption("自己填写限价委托，逐日查看成交与账户变化。")
    with st.container(border=True, key="manual-account"):
        st.markdown(f"**{source_label(source_key)}**")
        st.caption(
            f"行情窗口 {snapshot.calendar[0]} 至 {snapshot.calendar[-1]} · {len(snapshot.calendar)} 个交易日"
        )
        if account_ids:
            new_account = st.session_state.pop("next_account", None)
            chosen = new_account or saved_account or st.session_state.get("selected_account")
            if chosen not in account_ids:
                chosen = account_ids[-1]
            key = f"manual-account-{snapshot.digest}"
            if new_account or key not in st.session_state:
                st.session_state[key] = chosen
            account_id = st.selectbox(
                "当前账户",
                account_ids,
                format_func=account_labels.__getitem__,
                key=key,
            )
        st.session_state["selected_account"] = account_id
elif page in research_pages and accounts:
    with source_area, st.expander("关联账户日期（可选）", expanded=saved_account in account_ids):
        account_id = st.selectbox(
            "研究时间跟随",
            [None, *account_ids],
            index=account_ids.index(saved_account) + 1 if saved_account in account_ids else 0,
            format_func=lambda choice: account_labels[choice] if choice else "独立研究",
            key=f"research-account-{snapshot.digest}",
        )
        st.caption("关联后，截止日跟随所选账户的回放日期。")
if account_id:
    st.query_params["account"] = account_id
else:
    clear_query("account")
state = ledger.state(account_id) if ledger and account_id else None
can_run_research = inference_ready and (config.profile == "live" or snapshot.kind == "synthetic")
requested_day = next(
    (day for day in snapshot.calendar if day.isoformat() == st.query_params.get("as_of")), None
)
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


def to_order(symbol, report_id):
    clear_query("account", "as_of")
    st.query_params.update(run=report_id, order_symbol=symbol)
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
    header("研究工作台", "选定公司和历史日期，查回购进展与对应公告。")
    saved_task = current_result["task"] if current_result else {}
    companies = {company.symbol: company.name for company in snapshot.companies}
    form_key = f"{snapshot.digest[:12]}-{current_result['id'] if current_result else requested_day}"
    with st.container(border=True, key="research-controls"):
        title, source = st.columns([1, 2], vertical_alignment="center")
        title.subheader("研究条件")
        source.badge(source_label(source_key), color="blue" if snapshot.kind == "source" else "gray")
        st.caption("用左栏的「研究资料」切换公司来源。下方日期以当日收盘为界。")
        left, right = st.columns([2, 1])
        symbols = left.multiselect(
            "研究公司",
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
            "研究截止日",
            snapshot.calendar,
            index=snapshot.calendar.index(default_day),
            disabled=bool(state),
            key=f"research-day-{form_key}-{state['day'] if state else 'independent'}",
        )
        query = st.text_area(
            "研究问题",
            saved_task.get("request", "整理所选公司的回购计划、进展与结果，列出公告证据。"),
            height=84,
            key=f"research-query-{form_key}",
            help="支持追踪回购，也可以写「只看已完成」等状态筛选。",
        )
        if state:
            st.caption("截止日跟随已关联账户。可在左侧解除关联。")
        action, hint = st.columns([1, 2], vertical_alignment="center")
        submitted = action.button(
            "运行回购研究", type="primary", disabled=not can_run_research or not symbols
        )
        if snapshot.kind == "source" and config.profile != "live":
            hint.caption("真实资料可查看已保存报告。重新核验需要 live 服务。")
        elif not inference_ready:
            hint.caption("连接推理服务后可运行。状态和刷新入口在左栏底部。")
        elif not symbols:
            hint.caption("至少选择一家公司。")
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
    with st.container(border=True, key="research-result"):
        st.subheader("研究结果")
        if current_result:
            saved = "已载入本地保存的研究报告 · " if st.session_state.get("result_origin") == "saved" else ""
            report_names = "、".join(companies[symbol] for symbol in saved_task["symbols"])
            st.caption(
                f"{saved}{report_names} · 截止 {saved_task['as_of']} 15:00 · 运行 {current_result['id'][:8]}"
                f" · 生成于 {current_result['created_at'][:19]}"
            )
            if (as_of.isoformat(), set(symbols), query.strip()) != (
                saved_task["as_of"],
                set(saved_task["symbols"]),
                saved_task["request"],
            ):
                st.caption("上方条件已调整。这里仍显示最近打开的报告。")
            show_result(current_result)
        elif st.query_params.get("run"):
            st.info("这份报告无法在当前资料或账户日期下打开。可到运行记录选择同一资料的报告。")
        else:
            st.caption("运行后在此查看公告对应关系，也可从「运行记录」打开已保存的报告。")
    if snapshot.kind == "source" and snapshot.bars:
        with st.expander("研究条件下的历史日线（未复权）"):
            price_rows = visible_prices(snapshot, as_of, symbols=symbols)
            st.caption(f"显示所选公司截至 {as_of} 收盘的已导入行情。")
            if price_rows:
                frame = pd.DataFrame(price_rows)
                st.line_chart(frame, x="日期", y="收盘", color="证券", y_label="收盘价（元）")
                st.dataframe(frame, hide_index=True, width="stretch")
            else:
                st.info("所选公司在截止日前没有已导入的日线。")
    with st.expander("公告和行情来源" if snapshot.bars else "公告来源"):
        show_snapshot_details(snapshot)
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
                with st.expander("阅读全文"):
                    show_document_text(
                        "\n\n".join(f"[{item['number']}] {item['text']}" for item in evidence["paragraphs"])
                    )
        if any(bar.symbol == event["symbol"] for bar in snapshot.bars):
            st.button(
                "用这份证据开始模拟",
                on_click=to_order,
                args=(event["symbol"], current_result["id"]),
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
        company_names = {company.symbol: company.name for company in snapshot.companies}
        default_day = (
            default_research_day(snapshot)
            if snapshot.kind == "source"
            else snapshot.calendar[min(3, len(snapshot.calendar) - 1)]
        )
        if state:
            default_day = date.fromisoformat(state["day"])
        days = [day for day in snapshot.calendar if not state or day <= default_day]
        left, right = st.columns([2, 1])
        benchmark_symbols = left.multiselect(
            "对照公司",
            list(company_names),
            default=list(company_names),
            format_func=company_names.__getitem__,
            key=f"contrast-companies-{snapshot.digest}",
        )
        benchmark_day = right.selectbox(
            "对照截止日",
            days,
            index=days.index(default_day),
            key=f"contrast-day-{snapshot.digest}",
        )
    benchmark_scope = {
        "snapshot": snapshot.digest,
        "profile": report_profile,
        "as_of": benchmark_day.isoformat(),
        "symbols": benchmark_symbols,
    }
    if benchmark_symbols:
        st.caption(f"对照范围 · 证券池 {', '.join(benchmark_symbols)} · 截止 {benchmark_day}")
    saved = latest_benchmark(config.runtime / "experiments", **benchmark_scope)
    result_area = st.container()
    if st.button(
        "运行四组对照（各重复 2 次）", type="primary", disabled=not can_run_research or not benchmark_symbols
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
            label.caption(f"关联研究 · {symbol} · 截至 {context['as_of']} · 报告 {run_id[:8]}")
            action.button("解除研究关联", on_click=clear_query, args=("run", "order_symbol"))
        else:
            st.info("链接中的研究证据无法用于当前行情。可以独立提交委托。")
            clear_query("run", "order_symbol")
    show_independent_account(ledger, state, context)

elif page == "运行记录":
    header("运行记录", "选择一份已经保存的研究报告，查看当时的结果。")
    st.badge(source_label(source_key), color="blue" if snapshot.kind == "source" else "gray")
    runs = [
        r
        for r in history(config.runtime / "runs")
        if r["snapshot"]["sha256"] == snapshot.digest
        and r["profile"] == report_profile
        and r["mode"] == "full"
        and r.get("enriched") is not False
    ]
    if runs:
        chosen = st.selectbox(
            "选择历史报告",
            range(len(runs)),
            index=next((i for i, run in enumerate(runs) if run["id"] == st.query_params.get("run")), 0),
            format_func=lambda i: (
                f"截至 {runs[i]['task']['as_of']} · {', '.join(runs[i]['task']['symbols'])}"
                f" · {runs[i]['created_at'][:19]} · {runs[i]['id'][:8]}"
            ),
            key=f"history-{snapshot.digest}",
        )
        selected_report = runs[chosen]
        st.query_params["run"] = selected_report["id"]
        with st.container(border=True, key="saved-research"):
            st.button("载入并返回研究工作台", on_click=open_report, args=(selected_report, "研究工作台"))
            show_result(selected_report)
    else:
        st.info("暂无研究记录。")
    with st.expander("导入已核验的数据快照 JSON"):
        st.caption("快照格式见数据契约。导入后可在左栏选择。真实资料的新研究需要 live 服务。")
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
