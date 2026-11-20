"""Local Streamlit UI: user task -> visible tool trace -> evidence -> manual paper orders."""

import json
import uuid
from datetime import date
from hashlib import sha256

import httpx
import pandas as pd
import streamlit as st

from jevstock.case_page import CASE_PAGE, ORDER_STATUS, show_cases
from jevstock.catalog import default_research_day, snapshot_catalog, visible_prices
from jevstock.config import settings
from jevstock.data import Snapshot, demo_snapshot, write_snapshot
from jevstock.evaluation_page import EVALUATION_PAGE, show_pair_evaluation
from jevstock.experiments import benchmark, latest_benchmark
from jevstock.research import ResearchEngine, compile_task, history, latest_workspace_report
from jevstock.trading import Ledger, TradingError

BENCHMARK_METHODS = {
    "slow": "只用复核",
    "fast": "只用初判",
    "cascade": "初判后复核",
    "full": "先筛选公告对，再判断",
}
st.set_page_config(page_title="JEVStock · 回购研究台", page_icon="◈", layout="wide")
st.markdown(
    """<style>
.block-container{padding-top:3.5rem;max-width:1280px}
[data-testid="stMain"] h1{letter-spacing:-.035em}
[data-testid="stApp"] button[kind="primary"]:not(:disabled){
    color:light-dark(#ffffff,#101115);
}
.st-key-workspace [role="radiogroup"] label{
    min-height:2.5rem;padding:.4rem .6rem;border-radius:.75rem;
}
.st-key-workspace [role="radiogroup"] label:hover{
    background:color-mix(in srgb,currentColor 5%,transparent);
}
.st-key-workspace [role="radiogroup"] label:has(input:checked){
    background:color-mix(in srgb,currentColor 9%,transparent);
}
.st-key-case-controls,.st-key-case-stage,.st-key-replay-overview,.st-key-manual-account{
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
    st.radio("工作区", workspaces, key="workspace", on_change=switch_workspace)
page = st.session_state["page"]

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

inference_ready = False
with st.sidebar:
    st.divider()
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
    with st.expander("数据来源与模型服务"):
        st.caption(f"{snapshot.id} · SHA256 {snapshot.digest[:12]}")
        st.caption(snapshot.description)
        if page in {"研究工作台", "公告证据", "JEVDB 诊断"}:
            st.caption("本地 Laya 初判、Codex 复核" if config.profile == "live" else "合成测试判定器")
            try:
                health = httpx.get(
                    config.fast_url.removesuffix("v1/") + "health", timeout=2, trust_env=False
                ).json()
                inference_ready = health["profile"] == config.profile
                st.badge(
                    "推理服务已连接" if inference_ready else "服务模式不同",
                    color="green" if inference_ready else "orange",
                )
                if inference_ready and health.get("slow_model"):
                    st.caption(f"Codex 复核 · {health['slow_model']}")
            except (httpx.HTTPError, ValueError, KeyError):
                st.badge("推理服务未连接", color="orange")
            if not inference_ready:
                st.button("重新检查服务")
        else:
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


def money(value):
    return f"¥{value / 100:,.2f}"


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


def prepare_order():
    st.session_state["order_nonce"] = uuid.uuid4().hex
    st.session_state.pop("last_order", None)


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
    default_start = min(2, len(snapshot.calendar) - 1)
    if context:
        evidence_date = date.fromisoformat(context["as_of"])
        if evidence_date in snapshot.calendar:
            default_start = snapshot.calendar.index(evidence_date)
    with st.expander("创建独立模拟账户", expanded=not bool(state)), st.form("new_account"):
        name = st.text_input("账户名称", "回购研究练习")
        start = st.selectbox("开始日期", snapshot.calendar, index=default_start)
        if st.form_submit_button("创建账户 · 初始 100,000 元", type="primary"):
            try:
                st.session_state["next_account"] = ledger.create_account(name, start)
                st.rerun()
            except TradingError as exc:
                st.error(str(exc))
    if state:
        day = date.fromisoformat(state["day"])
        next_day = next((trade_day for trade_day in snapshot.calendar if trade_day > day), None)
        open_orders = [order for order in state["orders"] if order["state"] == "open"]
        future_context = bool(context and context["as_of"] > state["day"])
        with st.container(border=True):
            clock, action = st.columns(2)
            clock.metric("当前交易日", day.isoformat())
            with action:
                st.caption(f"{len(open_orders)} 笔委托等待撮合" if open_orders else "当前没有待成交委托")
                if st.button(
                    f"推进到 {next_day}" if next_day else "已到行情最后一天",
                    key="advance-day",
                    type="primary" if open_orders else "secondary",
                    disabled=next_day is None,
                ):
                    try:
                        receipt = ledger.advance(account_id, f"ui-advance-{state['day']}")
                        st.session_state["advance_receipt"] = (account_id, receipt)
                        st.rerun()
                    except TradingError as exc:
                        st.error(str(exc))
        receipt_account, receipt = st.session_state.get("advance_receipt", (None, {}))
        if receipt_account == account_id and receipt["date"] == state["day"] and receipt["orders"]:
            orders_by_id = {order["id"]: order for order in state["orders"]}
            for fill in receipt["orders"]:
                order = orders_by_id[fill["id"]]
                side_label = "买入" if order["side"] == "buy" else "卖出"
                if fill["state"] == "filled":
                    st.success(
                        f"{day} · {side_label} {order['qty']} 股成交 · 每股 {money(fill['price_fen'])}"
                        f" · 费用 {money(sum(fill['fees_fen'].values()))}"
                    )
                else:
                    st.warning(f"{day} · {side_label} {order['qty']} 股未成交 · {fill['reason']}")
        cols = st.columns(4)
        for column, label, value in zip(
            cols,
            ["账户净值", "可用现金", "冻结现金", "已实现盈亏"],
            [
                money(state["equity"]),
                money(state["available_cash"]),
                money(state["frozen_cash"]),
                money(state["realized"]),
            ],
        ):
            column.metric(label, value, border=True)
        left, right = st.columns([1, 1.2])
        with left, st.container(border=True):
            st.subheader("提交委托")
            nonce = st.session_state.setdefault("order_nonce", uuid.uuid4().hex)
            if context:
                st.caption(f"关联研究截止日 {context['as_of']}")
            if future_context:
                st.warning(f"账户尚未到 {context['as_of']}，请先推进日期或创建该日的账户。")
            elif next_day is None:
                st.caption("行情已回放完毕，可以查看成交与账户结果。")
            with st.form("order"):
                companies = {company.symbol: company.name for company in snapshot.companies}
                codes = list(companies)
                selected = st.session_state.get("order_symbol", codes[0])
                symbol_key = f"order-symbol-{account_id}"
                side_key = f"order-side-{account_id}"
                qty_key = f"order-quantity-{account_id}"
                limit_key = f"order-limit-{account_id}"
                st.session_state.setdefault(symbol_key, selected if selected in companies else codes[0])
                st.session_state.setdefault(side_key, "buy")
                st.session_state.setdefault(qty_key, 100)
                reference = snapshot.bar(st.session_state[symbol_key], day)
                st.session_state.setdefault(
                    limit_key, reference.close if reference and snapshot.kind == "source" else "11.00"
                )
                symbol = st.selectbox(
                    "证券",
                    codes,
                    index=None,
                    format_func=lambda code: f"{companies[code]} · {code}",
                    key=symbol_key,
                )
                side = st.radio(
                    "方向",
                    ["buy", "sell"],
                    format_func=lambda x: "买入" if x == "buy" else "卖出",
                    horizontal=True,
                    index=None,
                    key=side_key,
                )
                qty = st.number_input(
                    "数量（股）", min_value=1, max_value=10000000, value=None, step=100, key=qty_key
                )
                limit = st.text_input("限价（元）", value=None, key=limit_key, help="买入上限或卖出下限。")
                submit = st.form_submit_button(
                    "提交模拟委托",
                    type="secondary" if open_orders else "primary",
                    disabled=future_context or next_day is None,
                )
            if submit:
                try:
                    if symbol is None or side is None or qty is None or not limit:
                        raise TradingError("请填齐证券、方向、数量和限价。")
                    signature = json.dumps(
                        [account_id, state["day"], symbol, side, int(qty), limit, context, nonce],
                        sort_keys=True,
                    )
                    request_key = "ui-" + sha256(signature.encode()).hexdigest()
                    order = ledger.submit(
                        account_id, symbol, side, int(qty), limit, request_key, research=context
                    )
                    st.session_state["last_order"] = order["id"]
                    st.rerun()
                except TradingError as exc:
                    st.error(str(exc))
            if st.session_state.get("last_order"):
                last = next((o for o in state["orders"] if o["id"] == st.session_state["last_order"]), None)
                if last:
                    label = ORDER_STATUS[last["state"]]
                    st.caption(f"最近提交的委托 · {label}")
            if state["orders"] and next_day is not None:
                with st.expander("更多委托操作"):
                    st.button("准备另一笔相同委托", on_click=prepare_order)
        with right, st.container(border=True):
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
            if any(
                pos["qty"] > 0 and pos["available"] == 0 and pos["frozen_qty"] == 0
                for pos in state["positions"]
            ):
                st.caption("当日买入的股票到下一交易日才可卖出（T+1）。")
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
                            "状态": ORDER_STATUS[o["state"]],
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
        with st.expander("净值曲线、费用规则与账本导出"):
            curve = pd.DataFrame(state["equity_history"])
            curve["净值"] = curve["total"] / state["initial_cash"]
            st.line_chart(curve.set_index("day")[["净值"]])
            st.caption(f"历史最大回撤 {state['max_drawdown']:.2%}")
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
