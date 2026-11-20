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
COMPANIES = {"603259": "药明康德", "600104": "上汽集团", "600690": "海尔智家"}
HAIER_STUDY = "haier-2025-2026"


def _show_evidence(replay: Replay, doc: Announcement, snapshot: Snapshot, *, pending=False):
    st.link_button("打开待核验公告 PDF" if pending else "打开公告原文 PDF", doc.source_url)
    st.caption(
        f"公告披露 {doc.published_at[:10]} · 在本快照自 {doc.available_at(snapshot.calendar):%Y-%m-%d} 可用"
    )
    if doc.role == "plan":
        header = replay.plan_headers[doc.id]
        st.markdown("**方案公告页首**")
        st.write(header.quote if header else "页首未识别出可核对的方案编号。")
        return

    evidence = replay.updates[doc.id]
    st.markdown("**正文里的方案引用**" if pending else "**本次引用的方案**")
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


def _assigned_updates(replay: Replay, plan_id: str, snapshot: Snapshot) -> list[Announcement]:
    documents = {doc.id: doc for doc in replay.visible}
    return sorted(
        (documents[update_id] for candidate, update_id in replay.assigned if candidate == plan_id),
        key=lambda doc: (doc.available_at(snapshot.calendar), doc.published_at, doc.id),
    )


def _status(replay: Replay, updates: list[Announcement]) -> str:
    return replay.updates[updates[-1].id].status if updates else "已披露方案"


def _show_timeline(timeline: list[Announcement], replay: Replay, snapshot: Snapshot):
    st.dataframe(
        [
            {
                "披露日": doc.published_at[:10],
                "首次可见日": doc.available_at(snapshot.calendar).date().isoformat(),
                "状态": replay.updates[doc.id].status if doc.role == "update" else "已披露方案",
                "公告": doc.title,
            }
            for doc in timeline
        ],
        hide_index=True,
        width="stretch",
    )


def _show_date_change(snapshot, plan, updates, current, as_of, earlier, before):
    prior = _assigned_updates(before, plan.id, snapshot)
    previous_status = _status(before, prior) if plan.id in before.plan_headers else "方案尚不可见"
    prior_ids = {doc.id for doc in prior}
    added = [doc for doc in updates if doc.id not in prior_ids]
    st.markdown(f"**观察日对比　{earlier} {previous_status} → {as_of} {current}**")
    for doc in added:
        st.caption(f"新增可见 · {doc.title} · {doc.available_at(snapshot.calendar):%Y-%m-%d} 起可用")
    if not added:
        st.caption("这段时间，本轮没有新增已确认归属的公告。")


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
    with st.expander("对照其他方案"):
        st.dataframe(rows, hide_index=True, width="stretch")


def show_repurchase_replay(config: Settings):
    st.title(REPLAY_PAGE)
    left, right = st.columns(2)
    symbol = left.selectbox(
        "选择公司", list(COMPANIES), format_func=lambda code: f"{COMPANIES[code]} · {code}"
    )
    haier = symbol == "600690"
    try:
        manifest, snapshot = load_study(config.root, HAIER_STUDY) if haier else load_study(config.root)
    except FileNotFoundError:
        st.info(f"{COMPANIES[symbol]}的案例尚未导入。准备公告后刷新即可。")
        command = ".venv/bin/python -m jevstock.cli prepare-evaluation"
        st.code(command + (f" --study {HAIER_STUDY}" if haier else ""), language="bash")
        return
    except (ValueError, OSError) as exc:
        st.error(f"公告快照校验失败。{exc}")
        return

    days = SAIC_DAYS if symbol == "600104" else manifest.cutoffs
    as_of = right.selectbox(
        "观察日（收盘 15:00）",
        days,
        index=len(days) - 1 if haier else 0,
        key=f"replay-day-{symbol}",
    )
    earlier = max((day for day in days if day < as_of), default=None)
    try:
        replay = replay_announcements(snapshot, as_of, [symbol])
        before = replay_announcements(snapshot, earlier, [symbol]) if earlier is not None else None
    except (RuntimeError, ValueError, OSError) as exc:
        st.error(f"回放未完成。{exc}")
        return
    docs = {doc.id: doc for doc in replay.visible}
    plans = sorted(replay.plan_headers, key=lambda doc_id: (docs[doc_id].published_at, doc_id))
    pending_ids = [doc.id for doc in replay.incomplete]
    pending_ids.extend(doc_id for doc_id, evidence in replay.updates.items() if evidence.review_reason)
    timeline = []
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
        plan = docs[plan_id]
        updates = _assigned_updates(replay, plan.id, snapshot)
        timeline = [plan, *updates]
        current = _status(replay, updates)
        st.subheader(plan.title)
        status, matched, unresolved = st.columns(3)
        status.metric("有原文支持的状态", current)
        matched.metric("本轮确认的更新", len(updates))
        unresolved.metric("该公司待核验公告", len(pending_ids))
        if before is not None:
            _show_date_change(snapshot, plan, updates, current, as_of, earlier, before)
        if symbol == "600104" and current == "已完成":
            st.link_button("用上汽案例模拟买卖", "?view=saic&dataset=saic-repurchase-2024", type="primary")

    timeline_tab, review_tab, comparison_tab = st.tabs(
        ["时间线与证据", f"待核验（{len(pending_ids)}）", "筛选对照"]
    )
    with timeline_tab:
        if timeline:
            _show_timeline(timeline, replay, snapshot)
            st.caption("只有披露日期的公告，按本案例规则从下一交易日可见。")
            evidence_id = st.selectbox(
                "查看哪份公告的原文依据",
                [doc.id for doc in timeline],
                index=len(timeline) - 1,
                format_func=lambda doc_id: docs[doc_id].title,
                key=f"replay-evidence-{timeline[0].id}-{as_of}",
            )
            _show_evidence(replay, docs[evidence_id], snapshot)
            _show_candidate_decisions(replay, evidence_id, docs)
        else:
            st.info("截至该日缺少可读的方案公告。")
    with review_tab:
        if pending_ids:
            doc_id = st.selectbox(
                "选择待核验公告",
                pending_ids,
                format_func=lambda value: docs[value].title,
            )
            if doc_id in replay.updates:
                _show_evidence(replay, docs[doc_id], snapshot, pending=True)
                _show_candidate_decisions(replay, doc_id, docs)
            else:
                st.warning("正文为空或提取不完整。")
                st.link_button("打开待核验公告 PDF", docs[doc_id].source_url)
        else:
            st.info("当前没有待核验公告。")
    with comparison_tab:
        positives = {(pair.plan_id, pair.update_id) for pair in manifest.references if pair.update_id in docs}
        st.dataframe(screening_counts(replay, positives), hide_index=True, width="stretch")
        st.caption("漏筛指原文已核对为正确、但在模型判断之前就被排除的公告对。")
        with st.expander("查看 JEVDB 查询语句"):
            st.code(PAIR_SQL, language="sql")
