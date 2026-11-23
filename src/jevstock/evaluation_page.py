"""Streamlit view of the real, labelled announcement pairing study."""

from __future__ import annotations

import json

import altair as alt
import pandas as pd
import streamlit as st

from .config import Settings
from .data import Snapshot
from .evaluation_data import STUDY_ID, EvaluationManifest, build_labels, load_study
from .evaluation_timeline import audit_screening_timeline
from .experiments import latest_benchmark
from .i18n import app_url, localized_key, tr
from .pruning_evaluation import audit_pruning

EVALUATION_PAGE = "真实公告评测"
STUDIES = {STUDY_ID: "上汽集团与药明康德", "haier-2025-2026": "海尔智家"}
STUDIES_EN = {STUDY_ID: "SAIC Motor and WuXi AppTec", "haier-2025-2026": "Haier Smart Home"}
STUDY_PURPOSES = {
    STUDY_ID: "两家公司放在同组，用于同时检查跨公司错配和药明康德不同轮次的错配。",
    "haier-2025-2026": "单独核对同一公司多轮回购，查看编号缺失时哪些公告对仍需保留。",
}
PAIR_LABELS = {
    "正确归属，已保留": (("正确", "Match"), "Verified match retained", "#24634b", "green"),
    "公司不同，已排除": (("跨公司", "Company"), "Excluded: different company", "#555f70", "gray"),
    "回购轮次不同，已排除": (("不同轮", "Round"), "Excluded: different round", "#8b4c24", "orange"),
    "候选保留，待核验": (("待核验", "Review"), "Retained for review", "#2d55a3", "blue"),
    "正确归属被误删": (("误筛", "Missed"), "Verified match removed", "#983941", "red"),
}


def describe_pair(pair):
    if pair["retained"]:
        return "正确归属，已保留" if pair["truth"] else "候选保留，待核验"
    if pair["truth"]:
        return "正确归属被误删"
    return "公司不同，已排除" if pair["removed_by"] == "company" else "回购轮次不同，已排除"


def pair_status_label(status):
    return tr(status, PAIR_LABELS[status][1])


def show_matrix(matrix: pd.DataFrame, result: dict, docs: dict, short_title):
    rows = []
    for pair in result["pairs"]:
        plan, update = docs[pair["plan_id"]], docs[pair["update_id"]]
        status = describe_pair(pair)
        rows.append(
            {
                "方案": short_title(plan),
                "更新": short_title(update),
                "标识": tr(*PAIR_LABELS[status][0]),
                "结果": pair_status_label(status),
                "方案公告": plan["title"],
                "更新公告": update["title"],
                "原文标注": pair["reason"],
            }
        )
    if not rows:
        st.info(tr("截至该日尚无可对照的方案与更新。", "No plan-update pairs are visible by this cutoff."))
        return
    base = alt.Chart(pd.DataFrame(rows)).encode(
        x=alt.X(
            "更新:N",
            title=tr("更新公告", "Update filings"),
            sort=list(matrix.columns),
            axis=alt.Axis(labelAngle=-30, labelLimit=120),
            scale=alt.Scale(paddingInner=0.045, paddingOuter=0.015),
        ),
        y=alt.Y(
            "方案:N",
            title=tr("回购方案", "Buyback plans"),
            sort=list(matrix.index),
            scale=alt.Scale(paddingInner=0.08, paddingOuter=0.04),
        ),
        tooltip=[
            alt.Tooltip("结果:N", title=tr("结果", "Screening result")),
            alt.Tooltip("方案公告:N", title=tr("方案公告", "Plan filing")),
            alt.Tooltip("更新公告:N", title=tr("更新公告", "Update filing")),
            alt.Tooltip("原文标注:N", title=tr("原文标注", "Source annotation")),
        ],
    )
    tiles = base.mark_rect(cornerRadius=6).encode(
        color=alt.Color(
            "结果:N",
            scale=alt.Scale(
                domain=[pair_status_label(status) for status in PAIR_LABELS],
                range=[color for _, _, color, _ in PAIR_LABELS.values()],
            ),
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
        f"{tr(*short)}</span> {tr(status, label_en)}</span>"
        for status, (short, label_en, color, _) in PAIR_LABELS.items()
    )
    st.html(
        f'<div aria-label="{tr("矩阵图例", "Matrix legend")}" '
        'style="display:flex;flex-wrap:wrap;gap:.5rem 1rem;font-size:.8rem">' + legend + "</div>"
    )


def show_model_comparison(config, report, labels):
    # 模型对照读取已保存的结果，连人工标签也要与当前筛选评测一致。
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


def select_audit_date(container, manifest: EvaluationManifest, label: str):
    return container.selectbox(
        label,
        manifest.cutoffs,
        index=len(manifest.cutoffs) - 1,
        key=f"cutoff-{manifest.id}",
    )


def show_screening_timeline(manifest: EvaluationManifest, snapshot: Snapshot):
    with st.spinner(tr("正在核对各日期的可见公告…", "Checking filings visible at each cutoff…")):
        report = audit_screening_timeline(manifest, snapshot)
    dates = report["dates"]
    registered = tr("登记编号", "Registered IDs")
    source = tr("正文与顺序", "Source evidence and chronology")
    method_order = [registered, source]
    st.subheader(tr("两个筛选规则各保留多少候选", "Candidate pairs retained by each rule"))
    st.caption(
        tr(
            "每个截止日使用截至 15:00 可见的公告。登记编号使用已核对的编号键，正文规则检查引用和披露顺序。",
            "Each cutoff uses filings visible at 15:00. One rule uses registered IDs; the other checks "
            "source references and filing order.",
        )
    )
    chart_rows = [
        {"as_of": row["as_of"], "rule": label, **row["screens"][method]}
        for row in dates
        for method, label in (("registered_keys", registered), ("source_evidence", source))
    ]
    chart = (
        alt.Chart(pd.DataFrame(chart_rows))
        .mark_bar(cornerRadiusEnd=4)
        .encode(
            y=alt.Y(
                "as_of:N",
                title=None,
                sort=[row["as_of"] for row in dates],
                scale=alt.Scale(type="band"),
                axis=alt.Axis(labelAngle=0),
            ),
            yOffset=alt.YOffset("rule:N", sort=method_order),
            x=alt.X(
                "retained:Q", title=tr("保留候选数", "Candidates retained"), axis=alt.Axis(tickMinStep=1)
            ),
            color=alt.Color(
                "rule:N",
                title=None,
                scale=alt.Scale(domain=method_order, range=["#5574b1", "#21806b"]),
                legend=alt.Legend(orient="bottom", columns=1),
            ),
            tooltip=[
                alt.Tooltip("as_of:O", title=tr("截止日", "Cutoff")),
                alt.Tooltip("rule:N", title=tr("筛选规则", "Rule")),
                alt.Tooltip("retained:Q", title=tr("保留候选", "Retained"), format="d"),
                alt.Tooltip(
                    "missed_verified:Q", title=tr("漏筛正确配对", "Verified pairs missed"), format="d"
                ),
            ],
        )
        # 固定离散刻度的步长，让同一天的两根柱子有独立的纵向空间。
        .properties(height=alt.Step(42))
    )
    st.altair_chart(chart, width="stretch", key="timeline-screening-chart")
    st.dataframe(
        [
            {
                tr("截止日", "Cutoff"): row["as_of"],
                tr("全部候选", "Initial pairs"): row["all_pairs"],
                tr("同公司", "Same company"): row["same_company_pairs"],
                tr("人工确认", "Verified pairs"): row["verified_pairs"],
                tr("编号保留", "IDs retained"): row["screens"]["registered_keys"]["retained"],
                tr("编号漏筛", "IDs missed"): row["screens"]["registered_keys"]["missed_verified"],
                tr("正文保留", "Evidence retained"): row["screens"]["source_evidence"]["retained"],
                tr("正文漏筛", "Evidence missed"): row["screens"]["source_evidence"]["missed_verified"],
            }
            for row in dates
        ],
        hide_index=True,
        width="stretch",
    )
    st.caption(
        tr(
            "漏筛数指被排除的人工确认配对。同一配对可能在多个日期出现。",
            "Missed counts measure verified pairs removed by a rule. Pairs can recur across cutoffs.",
        )
    )
    st.subheader(tr("哪些配对的去留不同", "Pairs treated differently"))
    selected = select_audit_date(st, manifest, tr("核对差异的日期", "Cutoff to inspect"))
    differences = next(row["changed_pairs"] for row in dates if row["as_of"] == selected.isoformat())
    if differences:
        titles = {doc.id: doc.title for doc in snapshot.announcements}
        kept = {True: tr("保留", "Retained"), False: tr("排除", "Excluded")}
        rows = []
        for pair in differences:
            if pair["source_evidence_kept"]:
                reason = tr("正文规则允许保留", "Retained under source rules")
            elif not pair["chronology_pass"]:
                reason = tr("方案晚于更新", "Plan came after the update")
            else:
                reason = tr("正文引用另一方案", "Source refers to a different plan")
            rows.append(
                {
                    tr("方案公告", "Plan filing"): titles[pair["plan_id"]],
                    tr("更新公告", "Update filing"): titles[pair["update_id"]],
                    registered: kept[pair["registered_keys_kept"]],
                    source: kept[pair["source_evidence_kept"]],
                    tr("正文依据", "Source rule reason"): reason,
                    tr("人工核对", "Reference check"): (
                        tr("同一轮", "Same round") if pair["verified"] else tr("不同轮", "Different rounds")
                    ),
                }
            )
        st.dataframe(rows, hide_index=True, width="stretch")
    else:
        st.info(tr("这一天两个规则保留的配对相同。", "Both rules kept the same pairs on this date."))
    st.download_button(
        tr("下载跨日期评测报告", "Download audit across dates"),
        json.dumps(report, ensure_ascii=False, indent=2),
        f"{manifest.id}-screening-timeline.json",
        "application/json",
        on_click="ignore",
    )


def show_pair_evaluation(config: Settings):
    st.title(tr("真实公告配对评测", "Filing Pairing Audit"))
    st.caption(
        tr(
            "核对候选筛选是否保留了原文确认的配对。",
            "Check whether screening preserves the pairs verified in source filings.",
        )
    )
    views = {"day": tr("单日明细", "Single-day audit"), "timeline": tr("跨日期对照", "Compare dates")}
    view = st.segmented_control(
        tr("评测视图", "Audit view"),
        list(views),
        default=st.session_state.get("active-audit-view", "day"),
        format_func=views.__getitem__,
        key=localized_key("evaluation-view"),
        label_visibility="collapsed",
        required=True,
    )
    st.session_state["active-audit-view"] = view
    requested = st.query_params.get("study", st.session_state.get("active-study", STUDY_ID))
    with st.container(border=True, key="evaluation-controls"):
        scope, cutoff = st.columns(2) if view == "day" else (st, None)
        study = scope.selectbox(
            tr("评测公告组", "Filing set"),
            list(STUDIES),
            index=list(STUDIES).index(requested) if requested in STUDIES else 0,
            format_func=lambda value: tr(STUDIES[value], STUDIES_EN[value]),
            key=localized_key("evaluation-study"),
        )
        purpose_en = (
            "Test cross-company pairing and separate WuXi's buyback rounds."
            if study == STUDY_ID
            else "Check which candidates stay when Haier's plan identifiers are missing."
        )
        st.caption(tr(STUDY_PURPOSES[study], purpose_en))
    st.session_state["active-study"] = st.query_params["study"] = study
    try:
        manifest, snapshot = load_study(config.root, study)
    except FileNotFoundError:
        st.info(tr("先准备这组公告，再刷新本页。", "Prepare this filing set, then refresh."))
        st.code(f".venv/bin/python -m jevstock.cli prepare-evaluation --study {study}", language="bash")
        return
    except (OSError, ValueError) as exc:
        st.error(f"本机评测数据校验失败。{exc}")
        return
    try:
        if view == "timeline":
            show_screening_timeline(manifest, snapshot)
            return
        as_of = select_audit_date(
            cutoff, manifest, tr("评测截止日（收盘 15:00）", "Audit cutoff (15:00 close)")
        )
        labels = build_labels(manifest, snapshot, as_of)
        result = audit_pruning(snapshot, as_of, labels)
    except (ValueError, RuntimeError, OSError) as exc:
        st.error(f"JEVDB 评测未完成。{exc}")
        return
    companies = {company.symbol: company.name for company in snapshot.companies}
    counts = result["counts"]
    for column, label, key in zip(
        st.columns(4),
        (
            tr("全部候选", "Initial pairs"),
            tr("同公司候选", "Same company"),
            tr("编号筛选后", "After ID screening"),
            tr("正确归属被误删", "True pairs removed"),
        ),
        ("initial", "after_company", "after_plan_key", "positive_removed"),
    ):
        column.metric(label, counts[key], border=True)
    if counts["positive_removed"]:
        st.warning(
            tr(
                f"筛选丢掉了 {counts['positive_removed']} 个已核对的正确配对。",
                f"Screening removed {counts['positive_removed']} verified pairs.",
            )
        )
    elif counts["labelled_positive"]:
        removed = counts["initial"] - counts["after_plan_key"]
        kept = counts["labelled_positive"]
        st.success(
            tr(
                f"排除了 {removed} 对候选，保留了全部 {kept} 对正确配对。",
                f"Removed {removed} candidates and retained all {kept} verified pairs.",
            )
        )
    st.subheader(tr("方案与更新公告的筛选结果", "Candidate matrix"))
    st.caption(
        tr(
            "每行是回购方案，每列是更新公告。悬停格子查看依据。",
            "Rows are buyback plans. Columns are updates. Hover over a cell to see the evidence.",
        )
    )
    docs = {doc["id"]: doc for doc in result["documents"]}

    def short_title(doc):
        day = doc["published_at"][2:]
        symbol = doc["symbol"]
        return f"{tr(companies[symbol][:2], symbol)} {day}"

    plans = [doc for doc in docs.values() if doc["role"] == "plan"]
    updates = [doc for doc in docs.values() if doc["role"] == "update"]
    cells = {
        (pair["plan_id"], pair["update_id"]): pair_status_label(describe_pair(pair))
        for pair in result["pairs"]
    }
    matrix = pd.DataFrame(
        {short_title(update): [cells[(plan["id"], update["id"])] for plan in plans] for update in updates},
        index=pd.Index([short_title(plan) for plan in plans], name=tr("方案", "Plan")),
    )
    show_matrix(matrix, result, docs, short_title)
    if not matrix.empty:
        with st.expander(tr("表格明细", "Matrix as a table")):
            st.dataframe(matrix, width="stretch")
    if updates:
        st.subheader(tr("同一份公告，对照不同轮次", "Compare plans for one update"))
        options = [doc["id"] for doc in updates]
        example = next(
            (pair["update_id"] for pair in result["pairs"] if pair["removed_by"] == "plan_key"), options[0]
        )
        selected = st.selectbox(
            tr("选择要核对的更新公告", "Update to inspect"),
            options,
            index=options.index(example),
            format_func=lambda doc_id: docs[doc_id]["title"],
            key=f"audit-update-{study}-{as_of}",
        )
        update = docs[selected]
        with st.container(border=True):
            evidence, action = st.columns([3, 1])
            evidence.write(
                update["key_evidence"]
                or tr(
                    "这份公告缺少明确编号，无法靠编号排除方案。", "This update lacks a plan ID for screening."
                )
            )
            action.link_button(
                tr("更新原文", "Open update"),
                update["source_url"],
                width="stretch",
                icon=":material/open_in_new:",
            )
        same_company = [
            pair
            for pair in result["pairs"]
            if pair["update_id"] == selected and docs[pair["plan_id"]]["symbol"] == update["symbol"]
        ]
        if not same_company:
            st.info(
                tr("截至当日，资料里没有这家公司的可见方案。", "No plan from this company is visible yet.")
            )
        else:
            columns = st.columns(2) if len(same_company) > 1 else [st.container()]
            for index, pair in enumerate(same_company):
                plan = docs[pair["plan_id"]]
                with columns[index % len(columns)], st.container(border=True):
                    note = describe_pair(pair)
                    st.badge(pair_status_label(note), color=PAIR_LABELS[note][3])
                    st.write(plan["title"])
                    st.caption(plan["key_evidence"] or tr("方案编号未核对", "Plan ID unverified"))
                    st.link_button(tr("打开方案 PDF", "Open plan PDF"), plan["source_url"])

    st.link_button(
        tr("查看对应的案例回放", "Replay the matching case"),
        app_url(view="cases", case="haier" if study == "haier-2025-2026" else "wuxi-third"),
    )
    with st.expander(tr("筛选查询与报告下载", "Screening query and report")):
        st.caption(f"JEVDB 查询 {result['sql_elapsed_ms']:.3f} ms · 快照 {snapshot.digest[:12]}")
        st.latex(r"M=A\odot C\odot K,\qquad \mathrm{miss}=\sum_{i,j}Y_{ij}(1-M_{ij})")
        st.caption("A 是候选矩阵，C 和 K 分别是公司和方案编号的保留条件，Y 是按原文核对的标注。")
        st.code(result["sql"], language="sql")
        st.download_button(
            tr("下载本次筛选报告", "Download audit report"),
            json.dumps(result, ensure_ascii=False, indent=2),
            f"pruning-{as_of.isoformat()}.json",
            "application/json",
        )
    with st.expander(tr("已保存的真实模型对照", "Saved live model benchmark")):
        visible = snapshot.visible_documents(as_of, list(companies))
        if any(len(doc.text.strip()) > config.max_document_chars for doc in visible):
            st.caption("本样本含超出模型正文预算的公告。上面的筛选评测使用已经核对的公告编号。")
        else:
            show_model_comparison(config, result, labels)
