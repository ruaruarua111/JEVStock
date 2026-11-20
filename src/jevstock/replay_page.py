"""Streamlit entry point for reviewing a repurchase and its source evidence."""

from __future__ import annotations

from datetime import date
from html import escape

import streamlit as st

from .cases import Case
from .config import Settings
from .data import Announcement, Snapshot, load_snapshot
from .evaluation_data import load_study, read_manifest
from .i18n import event_label, tr
from .presentation import show_document_text, show_quote
from .repurchase_replay import PAIR_SQL, Replay, replay_announcements, screening_counts

STATUS_COLORS = {"已完成": "green", "进行中": "blue", "已披露方案": "gray", "已终止": "red"}


def _excerpt(title: str, quotes: list[str], fallback: str, notes: tuple[str, ...] = ()) -> str:
    body = "".join(f"<blockquote>{escape(text)}</blockquote>" for text in quotes)
    notes_html = "".join(f"<p>{escape(note)}</p>" for note in notes)
    return (
        f'<section class="jev-evidence-item"><h4>{escape(title)}</h4>'
        + (body or f"<p>{escape(fallback)}</p>")
        + notes_html
        + "</section>"
    )


def _show_evidence(replay: Replay, doc: Announcement, snapshot: Snapshot, *, pending=False):
    # 归属明确、状态待核验的公告会出现在两个页签，组件键需包含页签。
    section = "review" if pending else "timeline"
    with st.container(border=True, key=f"announcement-sheet-{section}-{doc.id}"):
        heading, action = st.columns([4, 1.2], vertical_alignment="center")
        category = (
            tr("方案公告", "Buyback plan") if doc.role == "plan" else tr("回购更新公告", "Buyback update")
        )
        published = escape(doc.published_at[:10])
        visible = doc.available_at(snapshot.calendar).date().isoformat()
        heading.html(
            f'<p class="jev-announcement-meta">{category}</p>'
            f'<h3 class="jev-announcement-title">{escape(doc.title)}</h3>'
            f'<p class="jev-announcement-meta">{tr(f"公告披露 {published} · 回放首次可见 {visible}", f"Disclosed {published} · first visible {visible}")}</p>'
        )
        action.link_button(
            tr("查看 PDF", "Open PDF"),
            doc.source_url,
            width="stretch",
            icon=":material/open_in_new:",
        )
        st.html('<hr class="jev-announcement-divider">')
        if doc.role == "plan":
            header = replay.plan_headers[doc.id]
            st.markdown(tr("**方案编号**", "**Plan identifier**"))
            if header:
                show_quote(header.quote)
            else:
                st.caption("页首未识别出可核对的方案编号。")
        else:
            evidence = replay.updates[doc.id]
            if evidence.review_reason:
                st.warning(evidence.review_reason)
            reference = _excerpt(
                tr("正文里的方案引用", "Plan reference") if pending else tr("本轮归属", "Matched buyback"),
                list(dict.fromkeys(citation.quote for citation in evidence.plan_citations)),
                "没有识别到带明确编号的方案引文。",
                tuple(dict.fromkeys(evidence.first_disclosure)),
            )
            status = _excerpt(
                tr("状态依据", "Evidence for status"),
                [evidence.status_quote] if evidence.status_quote else [],
                "需要核对正文才能确定本次更新的状态。",
            )
            st.html('<div class="jev-evidence-grid">' + reference + status + "</div>")
            if evidence.background:
                with st.expander(tr("背景中提及的历史回购", "Earlier buybacks mentioned in the filing")):
                    for quote in dict.fromkeys(evidence.background):
                        show_quote(quote)
        with st.expander(tr("阅读全文", "Read full filing text")):
            show_document_text(doc.text)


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
                "状态": event_label(replay.updates[doc.id].status if doc.role == "update" else "已披露方案"),
                "公告": doc.title,
            }
            for doc in timeline
        ],
        hide_index=True,
        width="stretch",
        column_config={
            "披露日": tr("披露日", "Disclosed"),
            "首次可见日": tr("首次可见日", "First visible"),
            "状态": tr("状态", "Status"),
            "公告": tr("公告", "Filing"),
        },
    )


def _show_date_change(snapshot, plan, updates, current, as_of, earlier, before):
    prior = _assigned_updates(before, plan.id, snapshot)
    previous_status = _status(before, prior) if plan.id in before.plan_headers else "方案尚不可见"
    prior_ids = {doc.id for doc in prior}
    added = [doc for doc in updates if doc.id not in prior_ids]
    previous_label, current_label = event_label(previous_status), event_label(current)
    st.markdown(
        tr(
            f"**{earlier:%m 月 %d 日} {previous_label} → {as_of:%m 月 %d 日} {current_label}**",
            f"**{earlier:%Y-%m-%d} {previous_label} → {as_of:%Y-%m-%d} {current_label}**",
        )
    )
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
            reason = "排除 · 方案的披露日或可见时间晚于这份更新"
        elif not pair.reference_pass:
            reason = "排除 · 正文引文指向另一份方案"
        elif replay.updates[update_id].plan_id == pair.plan_id:
            reason = "归属 · 原文引用与方案公告编号一致"
        else:
            reason = "保留 · 等待模型或人工核验"
        rows.append({"候选方案": docs[pair.plan_id].title, "处理结果": reason})
    with st.expander(tr("与其他回购轮次核对", "Compare with other buyback rounds")):
        st.dataframe(rows, hide_index=True, width="stretch")


# 切换页签或证据卡片可复用回放。资料内容、观察日或证券变了才重新计算。
@st.cache_data(max_entries=32, show_spinner=False, hash_funcs={Snapshot: lambda snapshot: snapshot.digest})
def _replay_for_display(snapshot: Snapshot, as_of: date, symbol: str) -> Replay:
    return replay_announcements(snapshot, as_of, [symbol])


def show_repurchase_replay(config: Settings, case: Case, as_of: date):
    symbol = case.symbol
    try:
        manifest, snapshot = _case_announcements(config, case)
    except FileNotFoundError:
        st.info(tr("案例公告尚未导入。准备公告后刷新页面。", "Import the case filings, then refresh."))
        st.code(f".venv/bin/python -m jevstock.cli prepare-evaluation --study {case.study}", language="bash")
        return
    except (ValueError, OSError) as exc:
        st.error(f"公告快照校验失败。{exc}")
        return

    earlier = max((day for day in case.days if day < as_of), default=None)
    try:
        with st.spinner(tr("正在加载公告回放…", "Loading filing replay…")):
            replay = _replay_for_display(snapshot, as_of, symbol)
            before = _replay_for_display(snapshot, earlier, symbol) if earlier is not None else None
    except (RuntimeError, ValueError, OSError) as exc:
        st.error(f"回放未完成。{exc}")
        return
    docs = {doc.id: doc for doc in replay.visible}
    plans = sorted(replay.plan_headers, key=lambda doc_id: (docs[doc_id].published_at, doc_id))
    pending_ids = [doc.id for doc in replay.incomplete]
    pending_ids.extend(doc_id for doc_id, evidence in replay.updates.items() if evidence.review_reason)
    timeline = []
    if case.plan_id in plans:
        plan = docs[case.plan_id]
        updates = _assigned_updates(replay, plan.id, snapshot)
        timeline = [plan, *updates]
        current = _status(replay, updates)
        with st.container(border=True, key="replay-overview"):
            chosen, status = st.columns([4, 1])
            chosen.markdown(f"**{plan.title}**")
            chosen.caption(
                tr(
                    f"截至收盘，本轮有 {len(updates)} 份确认归属的更新公告",
                    f"{len(updates)} matched updates through market close",
                )
            )
            status.badge(event_label(current), color=STATUS_COLORS.get(current, "orange"))
            if before is not None:
                _show_date_change(snapshot, plan, updates, current, as_of, earlier, before)

    timeline_tab, review_tab, comparison_tab = st.tabs(
        [
            tr("时间线与证据", "Timeline and evidence"),
            tr(f"待核验（{len(pending_ids)}）", f"Needs review ({len(pending_ids)})"),
            tr("筛选前后", "Before and after screening"),
        ]
    )
    with timeline_tab:
        if timeline:
            _show_timeline(timeline, replay, snapshot)
            st.caption(
                tr(
                    "只有披露日期的公告从下一交易日可见。",
                    "Date-only disclosures become visible the next trading day.",
                )
            )
            evidence_id = st.selectbox(
                tr("查看哪份公告的原文依据", "Filing to inspect"),
                [doc.id for doc in timeline],
                index=len(timeline) - 1,
                format_func=lambda doc_id: docs[doc_id].title,
                key=f"replay-evidence-{timeline[0].id}-{as_of}",
            )
            _show_evidence(replay, docs[evidence_id], snapshot)
            _show_candidate_decisions(replay, evidence_id, docs)
        else:
            st.info(
                tr("截至该日缺少可读的方案公告。", "No readable plan filing is available at this cutoff.")
            )
    with review_tab:
        if pending_ids:
            doc_id = st.selectbox(
                tr("选择待核验公告", "Filing to review"),
                pending_ids,
                format_func=lambda value: docs[value].title,
            )
            if doc_id in replay.updates:
                _show_evidence(replay, docs[doc_id], snapshot, pending=True)
                _show_candidate_decisions(replay, doc_id, docs)
            else:
                st.warning("正文为空或提取不完整。")
                st.link_button(tr("打开待核验公告 PDF", "Open PDF for review"), docs[doc_id].source_url)
        else:
            st.info(tr("当前没有待核验公告。", "No filings need review at this cutoff."))
    with comparison_tab:
        st.caption("查看各步筛选还剩多少候选，以及是否保留了原文确认的归属。")
        positives = {(pair.plan_id, pair.update_id) for pair in manifest.references if pair.update_id in docs}
        st.dataframe(screening_counts(replay, positives), hide_index=True, width="stretch")
        st.caption("漏筛指原文已核对为正确、但在模型判断之前就被排除的公告对。")
        with st.expander(tr("查看 JEVDB 查询语句", "View the JEVDB query")):
            st.code(PAIR_SQL, language="sql")


def _case_announcements(config: Settings, case: Case):
    try:
        return load_study(config.root, case.study)
    except FileNotFoundError:
        if case.symbol != "600104" or not case.trade:
            raise
        # A checkout prepared with the original SAIC demo already has its PDFs and dates.
        snapshot = load_snapshot(config.root / "data/local" / f"{case.trade.snapshot_id}.json")
        if snapshot.id != case.trade.snapshot_id or snapshot.kind != "source":
            raise ValueError("上汽回购的快照来源或编号与案例不同")
        return read_manifest(config.root, case.study), snapshot
