"""Streamlit view of the real, labelled announcement pairing study."""

from __future__ import annotations

import json

import altair as alt
import pandas as pd
import streamlit as st

from .config import Settings
from .evaluation_data import STUDY_ID, build_labels, load_study
from .experiments import latest_benchmark
from .pruning_evaluation import audit_pruning

EVALUATION_PAGE = "真实公告评测"
STUDIES = {STUDY_ID: "上汽集团与药明康德", "haier-2025-2026": "海尔智家"}
STUDY_PURPOSES = {
    STUDY_ID: "两家公司放在同组，用于同时检查跨公司错配和药明康德不同轮次的错配。",
    "haier-2025-2026": "单独核对同一公司多轮回购，查看编号缺失时哪些公告对仍需保留。",
}
PAIR_LABELS = {
    "正确归属，已保留": ("正确", "#24634b", "green"),
    "公司不同，已排除": ("跨公司", "#555f70", "gray"),
    "回购轮次不同，已排除": ("不同轮", "#8b4c24", "orange"),
    "候选保留，待核验": ("待核验", "#2d55a3", "blue"),
    "正确归属被误删": ("误筛", "#983941", "red"),
}


def describe_pair(pair):
    if pair["retained"]:
        return "正确归属，已保留" if pair["truth"] else "候选保留，待核验"
    if pair["truth"]:
        return "正确归属被误删"
    return "公司不同，已排除" if pair["removed_by"] == "company" else "回购轮次不同，已排除"


def show_matrix(matrix: pd.DataFrame, result: dict, docs: dict, short_title):
    rows = []
    for pair in result["pairs"]:
        plan, update = docs[pair["plan_id"]], docs[pair["update_id"]]
        status = describe_pair(pair)
        rows.append(
            {
                "方案": short_title(plan),
                "更新": short_title(update),
                "标识": PAIR_LABELS[status][0],
                "结果": status,
                "方案公告": plan["title"],
                "更新公告": update["title"],
                "原文标注": pair["reason"],
            }
        )
    if not rows:
        st.info("截至该日尚无可对照的方案与更新。")
        return
    base = alt.Chart(pd.DataFrame(rows)).encode(
        x=alt.X(
            "更新:N",
            title="更新公告",
            sort=list(matrix.columns),
            axis=alt.Axis(labelAngle=-30, labelLimit=120),
            scale=alt.Scale(paddingInner=0.045, paddingOuter=0.015),
        ),
        y=alt.Y(
            "方案:N",
            title="回购方案",
            sort=list(matrix.index),
            scale=alt.Scale(paddingInner=0.08, paddingOuter=0.04),
        ),
        tooltip=[
            alt.Tooltip("结果:N"),
            alt.Tooltip("方案公告:N"),
            alt.Tooltip("更新公告:N"),
            alt.Tooltip("原文标注:N"),
        ],
    )
    tiles = base.mark_rect(cornerRadius=6).encode(
        color=alt.Color(
            "结果:N",
            scale=alt.Scale(domain=list(PAIR_LABELS), range=[color for _, color, _ in PAIR_LABELS.values()]),
            legend=None,
        )
    )
    labels = base.mark_text(color="#ffffff", fontSize=13, fontWeight=600).encode(text="标识:N")
    height = max(246, len(matrix) * 50 + 92)
    st.altair_chart(
        tiles + labels,
        height=height,
        width="stretch",
        key="pair-screening-matrix",
    )
    legend = "".join(
        f'<span><span style="background:{color};color:white;padding:.12rem .4rem;border-radius:.4rem">'
        f"{short}</span> {status}</span>"
        for status, (short, color, _) in PAIR_LABELS.items()
    )
    st.html(
        '<div aria-label="矩阵图例" style="display:flex;flex-wrap:wrap;gap:.5rem 1rem;font-size:.8rem">'
        + legend
        + "</div>"
    )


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
    st.caption("一份进展或结果公告属于哪一轮回购？用原文核对答案，再检查筛选有没有留下正确归属。")
    requested = st.query_params.get("study", st.session_state.get("active-study", STUDY_ID))
    with st.container(border=True, key="evaluation-controls"):
        scope, cutoff = st.columns(2)
        study = scope.selectbox(
            "评测公告组",
            list(STUDIES),
            index=list(STUDIES).index(requested) if requested in STUDIES else 0,
            format_func=STUDIES.__getitem__,
            key="evaluation-study",
        )
        st.caption(STUDY_PURPOSES[study])
    st.session_state["active-study"] = st.query_params["study"] = study
    try:
        manifest, snapshot = load_study(config.root, study)
    except FileNotFoundError:
        st.info("先在项目根目录准备这组公告，再刷新本页。")
        st.code(f".venv/bin/python -m jevstock.cli prepare-evaluation --study {study}", language="bash")
        return
    except (OSError, ValueError) as exc:
        st.error(f"本机评测数据校验失败。{exc}")
        return
    companies = {company.symbol: company.name for company in snapshot.companies}
    as_of = cutoff.selectbox(
        "评测截止日（收盘 15:00）",
        manifest.cutoffs,
        index=len(manifest.cutoffs) - 1,
        key=f"cutoff-{study}",
    )
    try:
        labels = build_labels(manifest, snapshot, as_of)
        result = audit_pruning(snapshot, as_of, labels)
    except (ValueError, RuntimeError, OSError) as exc:
        st.error(f"JEVDB 评测未完成。{exc}")
        return
    counts = result["counts"]
    for column, label, key in zip(
        st.columns(4),
        ("全部候选", "同公司候选", "编号筛选后", "正确归属被误删"),
        ("initial", "after_company", "after_plan_key", "positive_removed"),
    ):
        column.metric(label, counts[key], border=True)
    if counts["positive_removed"]:
        st.warning(f"筛选丢掉了 {counts['positive_removed']} 个已核对的正确配对。")
    elif counts["labelled_positive"]:
        st.success(
            f"排除了 {counts['initial'] - counts['after_plan_key']} 对候选，保留了全部 {counts['labelled_positive']} 对正确配对。"
        )
    st.subheader("方案与更新公告的筛选结果")
    st.caption("每行是一份回购方案，每列是一份更新公告。悬停看一格的依据，下方可选公告查原文。")
    docs = {doc["id"]: doc for doc in result["documents"]}

    def short_title(doc):
        day = doc["published_at"][2:]
        return f"{companies[doc['symbol']][:2]} {day}"

    plans = [doc for doc in docs.values() if doc["role"] == "plan"]
    updates = [doc for doc in docs.values() if doc["role"] == "update"]
    cells = {(pair["plan_id"], pair["update_id"]): describe_pair(pair) for pair in result["pairs"]}
    matrix = pd.DataFrame(
        {short_title(update): [cells[(plan["id"], update["id"])] for plan in plans] for update in updates},
        index=pd.Index([short_title(plan) for plan in plans], name="方案"),
    )
    show_matrix(matrix, result, docs, short_title)
    if not matrix.empty:
        with st.expander("表格明细"):
            st.dataframe(matrix, width="stretch")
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
        with st.container(border=True):
            evidence, action = st.columns([3, 1])
            evidence.write(update["key_evidence"] or "这份公告缺少明确编号，无法靠编号排除方案。")
            action.link_button("更新原文 ↗", update["source_url"], width="stretch")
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
                    note = describe_pair(pair)
                    st.badge(note, color=PAIR_LABELS[note][2])
                    st.write(plan["title"])
                    st.caption(plan["key_evidence"] or "方案编号未核对")
                    st.link_button("打开方案 PDF", plan["source_url"])

    st.link_button(
        "看同一轮回购的状态变化",
        "?view=cases&case=haier" if study == "haier-2025-2026" else "?view=cases&case=wuxi-third",
    )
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
        visible = snapshot.visible_documents(as_of, list(companies))
        if any(len(doc.text.strip()) > config.max_document_chars for doc in visible):
            st.caption("本样本含超出模型正文预算的公告。上面的筛选评测使用已经核对的公告编号。")
        else:
            show_model_comparison(config, result, labels)
