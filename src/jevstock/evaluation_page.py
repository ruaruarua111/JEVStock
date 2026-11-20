"""Streamlit view of the real, labelled announcement pairing study."""

from __future__ import annotations

import json

import pandas as pd
import streamlit as st

from .config import Settings
from .evaluation_data import build_labels, load_study
from .experiments import latest_benchmark
from .pruning_evaluation import audit_pruning

EVALUATION_PAGE = "真实公告评测"
CELL_COLORS = {
    "正确配对 · 保留": ("#e4f2eb", "#15563c"),
    "排除 · 公司不同": ("#eff2f6", "#394b64"),
    "排除 · 编号不同": ("#ffefda", "#704818"),
    "保留 · 待判断": ("#e8effa", "#204975"),
    "正确配对 · 误筛": ("#fae0e1", "#861e25"),
}


def describe_pair(pair):
    if pair["retained"]:
        return "正确配对 · 保留" if pair["truth"] else "保留 · 待判断"
    if pair["truth"]:
        return "正确配对 · 误筛"
    return "排除 · 公司不同" if pair["removed_by"] == "company" else "排除 · 编号不同"


def cell_style(value):
    background, foreground = CELL_COLORS[value]
    return f"background-color: {background}; color: {foreground}; font-weight: 550"


def show_model_comparison(config, report, labels):
    experiment = latest_benchmark(
        config.runtime / "experiments",
        snapshot=report["snapshot_sha256"],
        profile="live",
        as_of=report["as_of"],
        symbols=report["symbols"],
        labels=labels,
    )
    if experiment is None:
        st.caption("本机还没有当前日期的模型对照。可按开发文档运行带标注的四种方法。")
        return
    methods = {"slow": "只用 Codex", "fast": "只用本地初判", "cascade": "初判后复核", "full": "先筛选再判断"}
    statuses = {"completed": "完成", "partial": "部分完成", "failed": "失败"}
    rows = []
    for run in experiment["results"]:
        quality = run.get("quality_after_invariant_checks") if run["status"] == "completed" else None
        rows.append(
            {
                "轮次": run["repeat"] + 1,
                "方法": methods[run["mode"]],
                "状态": statuses[run["status"]],
                "错配": quality["fp"] if quality else None,
                "漏配": quality["fn"] if quality else None,
                "Codex 批次": run["slow_http_calls"],
                "耗时（秒）": round(run["elapsed_ms"] / 1000, 2),
            }
        )
    st.caption("恢复同一数据快照、截止日和原文标注的真实模型记录。错配、漏配依据软件返回的公告 ID 计算。")
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def show_pair_evaluation(config: Settings):
    st.title("真实公告配对评测")
    try:
        manifest, snapshot = load_study(config.root)
    except FileNotFoundError:
        st.info("先在项目根目录准备多公司公告数据，再刷新本页。")
        st.code(".venv/bin/python -m jevstock.cli prepare-evaluation", language="bash")
        return
    except (OSError, ValueError) as exc:
        st.error(f"本机评测数据校验失败。{exc}")
        return
    companies = {company.symbol: company.name for company in snapshot.companies}
    st.caption("检查先筛选公告，能减少多少候选，会不会排除原文已核对的正确配对。")
    as_of = st.selectbox("截至日（上海 15:00）", manifest.cutoffs, index=len(manifest.cutoffs) - 1)
    try:
        labels = build_labels(manifest, snapshot, as_of)
        result = audit_pruning(snapshot, as_of, labels, max_document_chars=config.max_document_chars)
    except (ValueError, RuntimeError, OSError) as exc:
        st.error(f"JEVDB 评测未完成。{exc}")
        return
    counts = result["counts"]
    for column, label, key in zip(
        st.columns(4),
        ("全部候选对", "留下同公司", "再按方案编号筛选", "误筛的正确配对"),
        ("initial", "after_company", "after_plan_key", "positive_removed"),
    ):
        column.metric(label, counts[key])
    if counts["positive_removed"]:
        st.warning(f"筛选丢掉了 {counts['positive_removed']} 个已核对的正确配对。")
    elif counts["labelled_positive"]:
        st.success(
            f"排除了 {counts['initial'] - counts['after_plan_key']} 对候选，保留了全部 {counts['labelled_positive']} 对正确配对。"
        )
    st.subheader("筛选结果矩阵")
    st.caption("每格是一份方案与一份后续公告的组合。用下方的公告选择框查看原文依据。")
    docs = {doc["id"]: doc for doc in result["documents"]}

    def short_title(doc):
        day = doc["published_at"][2:] if doc["role"] == "plan" else doc["published_at"][5:]
        return f"{companies[doc['symbol']][:2]} {day}"

    plans = [doc for doc in docs.values() if doc["role"] == "plan"]
    updates = [doc for doc in docs.values() if doc["role"] == "update"]
    cells = {(pair["plan_id"], pair["update_id"]): describe_pair(pair) for pair in result["pairs"]}
    matrix = pd.DataFrame(
        {short_title(update): [cells[(plan["id"], update["id"])] for plan in plans] for update in updates},
        index=pd.Index([short_title(plan) for plan in plans], name="方案"),
    )
    st.dataframe(
        matrix.style.map(cell_style),
        width="stretch",
        height=(len(plans) + 1) * 35 + 2,
        column_config={
            "_index": st.column_config.Column(width=140),
            **{column: st.column_config.Column(width=123) for column in matrix},
        },
    )
    if updates:
        st.subheader("同一份公告，对照不同轮次")
        options = [doc["id"] for doc in updates]
        example = next(
            (pair["update_id"] for pair in result["pairs"] if pair["removed_by"] == "plan_key"), options[0]
        )
        selected = st.selectbox(
            "选择要核对的更新公告",
            options,
            index=options.index(example),
            format_func=lambda doc_id: docs[doc_id]["title"],
        )
        update = docs[selected]
        st.link_button("打开这份更新公告 PDF", update["source_url"])
        st.write(update["key_evidence"] or "这份公告缺少明确编号，无法靠编号排除方案。")
        same_company = [
            pair
            for pair in result["pairs"]
            if pair["update_id"] == selected and docs[pair["plan_id"]]["symbol"] == update["symbol"]
        ]
        if not same_company:
            st.info("截至当日，资料里没有这家公司的可见方案。")
        else:
            columns = st.columns(2) if len(same_company) > 1 else [st.container()]
            for index, pair in enumerate(same_company):
                plan = docs[pair["plan_id"]]
                with columns[index % len(columns)], st.container(border=True):
                    st.markdown(f"**{describe_pair(pair)}**")
                    st.write(plan["title"])
                    st.caption(plan["key_evidence"] or "方案编号未核对")
                    st.link_button("打开方案 PDF", plan["source_url"])

    with st.expander("V1.1、V1.2、V1.3 各做了什么"):
        st.markdown(
            "- **V1.1 · 准备真实样本**　从原文核对正确配对，给后续评测一个答案。\n"
            "- **V1.2 · 检查筛选有没有漏掉正确配对**　查看本页的数量和矩阵。\n"
            "- **V1.3 · 从正文找方案，按日回放**　到回购事件回放查看原文和状态变化。"
        )
        st.link_button("打开回购事件回放", "?view=replay")
    with st.expander("筛选查询与报告下载"):
        st.caption(f"JEVDB 查询 {result['sql_elapsed_ms']:.3f} ms · 快照 {snapshot.digest[:12]}")
        st.latex(r"M=A\odot C\odot K,\qquad \mathrm{miss}=\sum_{i,j}Y_{ij}(1-M_{ij})")
        st.caption("A 是候选矩阵，C 和 K 分别是公司和方案编号的保留条件，Y 是按原文核对的标注。")
        st.code(result["sql"], language="sql")
        st.download_button(
            "下载本次筛选报告",
            json.dumps(result, ensure_ascii=False, indent=2),
            f"pruning-{as_of.isoformat()}.json",
            "application/json",
        )
    with st.expander("已保存的真实模型对照"):
        show_model_comparison(config, result, labels)
