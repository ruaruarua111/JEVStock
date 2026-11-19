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
    "保留正例": ("#e4f2eb", "#15563c"),
    "不同公司": ("#eff2f6", "#394b64"),
    "不同编号": ("#ffefda", "#704818"),
    "留待模型判断": ("#e8effa", "#204975"),
    "误筛正例": ("#fae0e1", "#861e25"),
}


def describe_pair(pair):
    if pair["retained"]:
        return "保留正例" if pair["truth"] else "留待模型判断"
    if pair["truth"]:
        return "误筛正例"
    return "不同公司" if pair["removed_by"] == "company" else "不同编号"


def cell_style(value):
    background, foreground = CELL_COLORS[value]
    return f"background-color: {background}; color: {foreground}; font-weight: 550"


def show_model_comparison(config, report, labels):
    st.subheader("带标注的模型运行记录")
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
    st.caption(f"{' · '.join(companies.values())} · 真实公开公告")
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
        ("候选公告对", "按公司筛后", "按方案编号筛后", "误筛正例"),
        ("initial", "after_company", "after_plan_key", "positive_removed"),
    ):
        column.metric(label, counts[key])
    st.caption(
        f"原文确认的配对 {counts['labelled_positive']} 对 · 仍保留的负例 {counts['negative_retained']} 对"
        f" · JEVDB 筛选查询 {result['sql_elapsed_ms']:.3f} ms · 快照 {snapshot.digest[:12]}"
    )
    st.subheader("逐对看筛选结果")
    st.caption(
        "行是回购方案，列是后续公告。编号没有明确证据时保留该候选。保留下来的配对可以继续交给模型判断。"
    )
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
            **{column: st.column_config.Column(width=100) for column in matrix},
        },
    )
    pairs = result["pairs"]
    example = next((i for i, pair in enumerate(pairs) if pair["removed_by"] == "plan_key"), 0)
    selected = st.selectbox(
        "查看某一对公告",
        range(len(pairs)),
        index=example,
        format_func=lambda i: (
            f"{docs[pairs[i]['plan_id']]['title']} → {docs[pairs[i]['update_id']]['title']}"
        ),
    )
    pair = pairs[selected]
    reason = pair["reason"]
    for plan in plans:
        reason = reason.replace(plan["id"], plan["title"])
    st.write(f"**{describe_pair(pair)}** · {reason}")
    for col, title, doc in zip(
        st.columns(2), ("方案原文", "更新原文"), (docs[pair["plan_id"]], docs[pair["update_id"]])
    ):
        with col:
            st.link_button(title, doc["source_url"])
            st.caption(f"披露 {doc['published_at']} · 可见 {doc['available_at'][:10]}")
            st.write(doc["key_evidence"] or "未确认可直接使用的方案编号")
    with st.expander("查看筛选公式与 SQL"):
        st.latex(r"M=A\odot C\odot K,\qquad \mathrm{miss}=\sum_{i,j}Y_{ij}(1-M_{ij})")
        st.caption("A 是候选矩阵，C 和 K 分别是公司和方案编号的保留条件，Y 是按原文核对的标注。")
        st.code(result["sql"], language="sql")
    st.download_button(
        "下载本次筛选报告",
        json.dumps(result, ensure_ascii=False, indent=2),
        f"pruning-{as_of.isoformat()}.json",
        "application/json",
    )
    show_model_comparison(config, result, labels)
