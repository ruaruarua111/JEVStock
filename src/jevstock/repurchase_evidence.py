"""Read explicit repurchase-plan references and status from announcement text."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from .data import SHANGHAI, Announcement

NUMBER = r"20[0-9]{2}[-－–—−][0-9]{2,4}(?![0-9])"
TITLE = r"《(?P<title>[^《》。]{4,110})》"
HEADER_NUMBER = re.compile(rf"(?:公告)?编号[:：](?:临)?(?P<number>{NUMBER})")
NUMBER_AFTER_TITLE = re.compile(rf"{TITLE}[（(](?:(?:公告)?编号[:：]?)?(?:临)?(?P<number>{NUMBER})[）)]")
NUMBER_BEFORE_TITLE = re.compile(rf"(?:临)?(?P<number>{NUMBER})号公告{TITLE}")
FIRST_DISCLOSURE = re.compile(r"回购方案首次披露日(?:期)?[:：]?(\d{4})[/-年](\d{1,2})[/-月](\d{1,2})日?")
PAST_ROUNDS = re.compile(r"(?:继前(?:[一二两三四五六七八九十0-9]+)?次|此前)[^。；;]{0,100}?股份回购后")
HISTORICAL_REFERENCE = re.compile(r"前(?:[一二两三四五六七八九十0-9]+)?[次轮]|上一轮|此前|曾于|作为参考")
REFERENCE_CONTEXT = re.compile(r"详见|披露|发布|刊登")
PLAN_TITLE = re.compile(r"(?:回购报告书|回购[^《》]{0,24}方案(?:的)?公告)$")
PLAN_SUBJECT = re.compile(r"回购报告书|回购[^《》]{0,24}方案")
REVISION = re.compile(r"修订|变更|调整|更正|补充")
STATUS_PATTERNS = {
    "已完成": re.compile(
        r"公司(?:已)?完成(?:(?:20\d{2}年)?第[一二三四五六七八九十\d]+次)?回购(?:股份)?(?=[，。,．]|$)"
    ),
    "已终止": re.compile(r"公司(?:董事会)?(?:已)?(?:决定|审议通过(?:了)?《关于)终止本次(?:股份)?回购"),
    "进行中": re.compile(
        r"公司(?:本次回购)?(?:通过[^。，；;]{1,24}?(?:方式|系统))?"
        r"(?:首次实施回购(?:公司|A股)?股份|(?:首次|已累计|已|累计)?回购(?:公司|A股)?股份\d[\d,，.]*(?:万)?股)"
    ),
}
STATUS_HEADINGS = {
    "已完成": ("实施结果", "回购结果", "回购完成"),
    "已终止": ("终止",),
    "进行中": ("进展", "首次回购"),
}
HYPOTHETICAL = re.compile(r"(?:^|[，。,；;：:])(?:若|如|如果)|拟|尚未|未能|不保证|可能")


@dataclass(frozen=True)
class Citation:
    number: str
    quote: str


@dataclass(frozen=True)
class UpdateEvidence:
    plan_id: str | None
    plan_citations: tuple[Citation, ...]
    first_disclosure: tuple[str, ...]
    background: tuple[str, ...]
    status: Literal["进行中", "已完成", "已终止", "待核验"]
    status_quote: str
    review_reason: str = ""


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _citation(match: re.Match) -> Citation:
    return Citation(re.sub(r"[－–—−]", "-", match["number"]), match[0])


def _plan_number(doc: Announcement) -> Citation | None:
    # An announcement number belongs to the document only when it appears in its own header.
    header = _compact(doc.text)[:180]
    match = HEADER_NUMBER.search(header.partition("本公司董事会")[0])
    return _citation(match) if match else None


def _disclosure_date(doc: Announcement) -> date:
    if doc.precision == "day":
        return date.fromisoformat(doc.published_at)
    return datetime.fromisoformat(doc.published_at).astimezone(SHANGHAI).date()


def _status(doc: Announcement, text: str) -> tuple[str, str]:
    findings = {}
    # 标题限定要核对的状态，正文证据则要明确描述已经发生的事项。
    for label, pattern in STATUS_PATTERNS.items():
        if not any(heading in doc.title for heading in STATUS_HEADINGS[label]):
            continue
        for sentence in re.split(r"[。；;]", text):
            match = pattern.search(sentence)
            if match and not HYPOTHETICAL.search(sentence[: match.start() + 2]):
                findings[label] = sentence if len(sentence) <= 185 else match[0]
                break
    return next(iter(findings.items())) if len(findings) == 1 else ("待核验", "")


def _update_evidence(
    doc: Announcement, plans: dict[str, list[Announcement]], calendar: list[date]
) -> UpdateEvidence:
    text = _compact(doc.text)
    past = list(PAST_ROUNDS.finditer(text))
    background = [match[0] for match in past]
    citations = []
    amended = False
    matches = sorted(
        [*NUMBER_AFTER_TITLE.finditer(text), *NUMBER_BEFORE_TITLE.finditer(text)],
        key=lambda match: match.start(),
    )
    for match in matches:
        title = match["title"]
        prefix = re.split(r"[。；;]", text[max(0, match.start() - 75) : match.start()])[-1]
        # Require an explicit disclosure reference and skip clauses scoped to prior rounds.
        if not REFERENCE_CONTEXT.search(prefix) or HISTORICAL_REFERENCE.search(prefix):
            continue
        if any(old.start() <= match.start() < old.end() for old in past):
            continue
        if PLAN_SUBJECT.search(title) and REVISION.search(title):
            amended = True
            citations.append(_citation(match))
        elif PLAN_TITLE.search(title):
            citations.append(_citation(match))

    # 归属和状态分别核对。识别出属于哪一轮后，状态仍可能需要人工确认。
    disclosure_matches = list(FIRST_DISCLOSURE.finditer(text))
    status, quote = _status(doc, text)
    plan_id = None
    numbers = {citation.number for citation in citations}
    if amended or len(numbers) > 1:
        reason = "方案编号有冲突或涉及修订，需核对本次披露所对应的版本。"
    elif not numbers:
        reason = "正文中没有可绑定到回购报告书的明确编号，保留候选。"
    else:
        candidates = plans.get(next(iter(numbers)), [])
        eligible = [plan for plan in candidates if plan.available_at(calendar) <= doc.available_at(calendar)]
        if len(eligible) != 1:
            reason = "当前时点没有唯一且先于该更新的同公司方案，保留候选。"
        else:
            plan = eligible[0]
            day = _disclosure_date(plan)
            if any(tuple(map(int, m.groups())) != (day.year, day.month, day.day) for m in disclosure_matches):
                reason = "正文里的首次披露日与方案公告日期不一致，保留候选。"
            else:
                plan_id = plan.id
                reason = "" if quote else "已核对方案归属，公告中的事件状态仍需人工核验。"
    return UpdateEvidence(
        plan_id,
        tuple(citations),
        tuple(m[0] for m in disclosure_matches),
        tuple(background),
        status,
        quote,
        reason,
    )


def inspect_announcements(
    visible: list[Announcement], calendar: list[date]
) -> tuple[dict[str, Citation | None], dict[str, UpdateEvidence]]:
    """Resolve updates by company, literal plan number and time using only visible documents."""
    headers = {}
    by_company = defaultdict(lambda: defaultdict(list))
    for doc in visible:
        if doc.role == "plan":
            header = _plan_number(doc)
            headers[doc.id] = header
            if header:
                by_company[doc.symbol][header.number].append(doc)
    updates = {
        doc.id: _update_evidence(doc, by_company[doc.symbol], calendar)
        for doc in visible
        if doc.role == "update"
    }
    return headers, updates
