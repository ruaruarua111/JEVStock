"""Streamlit entry point for reviewing a repurchase and its source evidence."""

from __future__ import annotations

from datetime import date

import streamlit as st

from .config import Settings
from .data import Announcement, Snapshot
from .evaluation_data import load_study
from .repurchase_replay import PAIR_SQL, Replay, replay_announcements, screening_counts

REPLAY_PAGE = "回购事件回放"
SAIC_DAYS = (date(2024, 6, 7), date(2024, 6, 13), date(2024, 6, 14))


def _show_evidence(replay: Replay, doc: Announcement, snapshot: Snapshot):
    st.link_button("打开公告原文 PDF", doc.source_url)
    st.caption(
        f"公告披露 {doc.published_at[:10]} · 在本快照自 {doc.available_at(snapshot.calendar):%Y-%m-%d} 可用"
    )
    if doc.role == "plan":
        header = replay.plan_headers[doc.id]
        st.markdown("**方案公告页首**")
        st.write(header.quote if header else "页首未识别出可核对的方案编号。")
        return

    evidence = replay.updates[doc.id]
    st.markdown("**本次引用的方案**")
    if not evidence.plan_citations:
        st.write("没有识别到带明确编号的方案引文。")
    for quote in dict.fromkeys(citation.quote for citation in evidence.plan_citations):
        st.write(quote)
    for quote in dict.fromkeys(evidence.first_disclosure):
        st.caption(quote)
    if evidence.background:
        st.markdown("**背景中提及的历史回购**")
        for quote in dict.fromkeys(evidence.background):
            st.write(quote)
    st.markdown("**判断事件状态的原文**")
    st.write(evidence.status_quote or "需要核对正文才能确定本次更新的状态。")
    if evidence.review_reason:
        st.warning(evidence.review_reason)


def _show_timeline(replay: Replay, plan: Announcement, snapshot: Snapshot):
    doc_by_id = {doc.id: doc for doc in replay.visible}
    updates = sorted(
        (doc_by_id[update_id] for plan_id, update_id in replay.assigned if plan_id == plan.id),
        key=lambda doc: (doc.available_at(snapshot.calendar), doc.published_at, doc.id),
    )
    current = replay.updates[updates[-1].id].status if updates else "已披露方案"
    st.subheader(plan.title)
    metrics = st.columns(3)
    metrics[0].metric("截至当日状态", current)
    metrics[1].metric("本轮已归属的更新", len(updates))
    pending = sum(bool(evidence.review_reason) for evidence in replay.updates.values()) + len(
        replay.incomplete
    )
    metrics[2].metric("该公司待核验公告", pending)

    timeline = [plan, *updates]
    st.dataframe(
        [
            {
                "披露日": doc.published_at[:10],
                "快照可见日": doc.available_at(snapshot.calendar).date().isoformat(),
                "状态": replay.updates[doc.id].status if doc.role == "update" else "已披露方案",
                "公告": doc.title,
            }
            for doc in timeline
        ],
        hide_index=True,
        width="stretch",
    )
    return timeline, current


def _show_candidate_decisions(replay: Replay, update_id: str, docs: dict[str, Announcement]):
    pairs = [pair for pair in replay.pairs if pair.update_id == update_id]
    if len(pairs) < 2:
        return
    rows = []
    for pair in pairs:
        if not pair.time_pass:
            reason = "排除 · 方案在这份更新之后才可见"
        elif not pair.reference_pass:
            reason = "排除 · 正文引文指向另一份方案"
        elif replay.updates[update_id].plan_id == pair.plan_id:
            reason = "归属 · 原文引用与方案公告编号一致"
        else:
            reason = "保留 · 等待模型或人工核验"
        rows.append({"候选方案": docs[pair.plan_id].title, "处理结果": reason})
    with st.expander("查看其他候选方案为何排除"):
        st.dataframe(rows, hide_index=True, width="stretch")


def show_repurchase_replay(config: Settings):
    st.title(REPLAY_PAGE)
    st.caption("选公司和日期，查看当时可见的回购进展，以及每份公告归到这一轮的依据。")
    try:
        manifest, snapshot = load_study(config.root)
    except FileNotFoundError:
        st.info("首次使用请在项目目录运行下列命令，准备公告后刷新页面。")
        st.code(".venv/bin/python -m jevstock.cli prepare-evaluation", language="bash")
        return
    except (ValueError, OSError) as exc:
        st.error(f"公告快照校验失败。{exc}")
        return

    companies = {company.symbol: company.name for company in snapshot.companies}
    left, right = st.columns(2)
    symbol = left.selectbox(
        "选择公司", list(reversed(companies)), format_func=lambda code: f"{companies[code]} · {code}"
    )
    days = SAIC_DAYS if symbol == "600104" else manifest.cutoffs
    as_of = right.selectbox("观察日（收盘 15:00）", days, key=f"replay-day-{symbol}")
    st.caption("真实公开公告 · 本机 JEVDB 筛选 · 仅有发布日期的公告从下一交易日可见")

    try:
        replay = replay_announcements(snapshot, as_of, [symbol])
    except (RuntimeError, ValueError, OSError) as exc:
        st.error(f"回放未完成。{exc}")
        return
    docs = {doc.id: doc for doc in replay.visible}
    plans = sorted(replay.plan_headers, key=lambda doc_id: (docs[doc_id].published_at, doc_id))
    if plans:
        plan_id = plans[0]
        if len(plans) > 1:
            plan_id = st.selectbox(
                "选择回购方案",
                plans,
                index=len(plans) - 1,
                format_func=lambda doc_id: docs[doc_id].title,
                key=f"replay-plan-{symbol}",
            )
        timeline, current = _show_timeline(replay, docs[plan_id], snapshot)
        st.subheader("查看公告证据")
        evidence_id = st.selectbox(
            "选择一份公告",
            [doc.id for doc in timeline],
            index=len(timeline) - 1,
            format_func=lambda doc_id: docs[doc_id].title,
            key=f"replay-evidence-{plan_id}-{as_of}",
        )
        _show_evidence(replay, docs[evidence_id], snapshot)
        _show_candidate_decisions(replay, evidence_id, docs)
        if symbol == "600104" and current == "已完成":
            st.link_button("打开上汽模拟买卖演示", "?view=saic&dataset=saic-repurchase-2024", type="primary")
            st.caption("模拟演示使用已有的真实研究记录和历史行情。")
    else:
        st.info("截至该日缺少可读的方案公告。换一个观察日，或在下方检查待核验公告。")

    with st.expander("查看待核验公告与筛选对照"):
        pending = [
            {"公告": docs[doc_id].title, "原因": evidence.review_reason}
            for doc_id, evidence in replay.updates.items()
            if evidence.review_reason
        ]
        pending.extend({"公告": doc.title, "原因": "正文为空或提取不完整。"} for doc in replay.incomplete)
        if pending:
            st.dataframe(pending, hide_index=True, width="stretch")
            for doc_id, evidence in replay.updates.items():
                if evidence.review_reason:
                    st.link_button(f"查看原文 · {docs[doc_id].title}", docs[doc_id].source_url)
        else:
            st.caption("当前范围的公告都已读取，更新的归属与状态均有明确原文。")
        positives = {(pair.plan_id, pair.update_id) for pair in manifest.references if pair.update_id in docs}
        st.dataframe(screening_counts(replay, positives), hide_index=True, width="stretch")
        st.caption("按当前公司和日期对照原文标注。正文筛选保留无法确认的候选，供后续模型或人工核验。")
    with st.expander("查看 JEVDB 查询语句"):
        st.code(PAIR_SQL, language="sql")
