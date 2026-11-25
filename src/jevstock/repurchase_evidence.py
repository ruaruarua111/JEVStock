"""Read explicit repurchase-plan references and status from announcement text."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Literal

from .data import Announcement

NUMBER = r"20[0-9]{2}[-－–—−][0-9]{2,4}(?![0-9])"
TITLE = r"《(?P<title>[^《》。]{4,110})》"
HEADER_NUMBER = re.compile(rf"(?:公告)?编号[:：](?:临)?(?P<number>{NUMBER})")
NUMBER_AFTER_TITLE = re.compile(rf"{TITLE}[（(](?:(?:公告)?编号[:：]?)?(?:临)?(?P<number>{NUMBER})[）)]")
NUMBER_BEFORE_TITLE = re.compile(rf"(?:临)?(?P<number>{NUMBER})号公告{TITLE}")
FIRST_DISCLOSURE = re.compile(r"回购方案首次披露日(?:期)?[:：]?(\d{4})[/-年](\d{1,2})[/-月](\d{1,2})日?")
PAST_ROUNDS = re.compile(r"(?:继前(?:[一二两三四五六七八九十0-9]+)?次|此前)[^。；;]{0,100}?股份回购后")
SENTENCE_END = re.compile(r"[。；;！？!?]")
HISTORICAL_REFERENCE = re.compile(
    r"(?<!当)前(?:[一二两三四五六七八九十0-9]+)?[次轮]|上(?:一)?[轮次]|此前|曾于"
    r"|历史(?:回购|方案|轮次)|(?:作为|仅作|仅供)参考|仅(?:用于|作|供)(?:对照|比较)"
)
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
CURRENT_BUYBACK = r"本[次轮](?:股份)?回购(?:股份)?(?:方案|计划)?"
UNRELATED_REFERENCE = re.compile(rf"(?:并非|不是|不属于|不适用于){CURRENT_BUYBACK}|与{CURRENT_BUYBACK}无关")
NEGATION = r"(?:尚未|仍未|并未|还未|未能|没有|未)(?:全部|正式)?"
DENIED_STATUS = {
    label: re.compile(rf"{CURRENT_BUYBACK}{NEGATION}{verb}|{NEGATION}{verb}{CURRENT_BUYBACK}")
    for label, verb in {"已完成": "完成", "已终止": "终止", "进行中": "(?:实施|开始)"}.items()
}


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


def _status(doc: Announcement, sentences: list[str]) -> tuple[str, str]:
    findings = {}
    # 标题限定要核对的状态，正文证据则要明确描述已经发生的事项。
    for label, pattern in STATUS_PATTERNS.items():
        if not any(heading in doc.title for heading in STATUS_HEADINGS[label]):
            continue
        if any(DENIED_STATUS[label].search(sentence) for sentence in sentences):
            continue
        for sentence in sentences:
            if HISTORICAL_REFERENCE.search(sentence):
                continue
            match = pattern.search(sentence)
            if match and not HYPOTHETICAL.search(sentence[: match.start() + 2]):
                findings[label] = sentence if len(sentence) <= 185 else match[0]
                break
    return next(iter(findings.items())) if len(findings) == 1 else ("待核验", "")


def _update_evidence(
    doc: Announcement, plans: dict[str, list[Announcement]], calendar: list[date]
) -> UpdateEvidence:
    text = _compact(doc.text)
    background = [match[0] for match in PAST_ROUNDS.finditer(text)]
    # “仅作历史方案对照”等限定既可以在引文之前，也可以在引文之后。
    sentences = SENTENCE_END.split(text)
    citations = []
    amended = False
    for sentence in sentences:
        if HISTORICAL_REFERENCE.search(sentence) or UNRELATED_REFERENCE.search(sentence):
            continue
        matches = sorted(
            [*NUMBER_AFTER_TITLE.finditer(sentence), *NUMBER_BEFORE_TITLE.finditer(sentence)],
            key=lambda match: match.start(),
        )
        for match in matches:
            if not REFERENCE_CONTEXT.search(sentence[max(0, match.start() - 75) : match.start()]):
                continue
            title = match["title"]
            if PLAN_SUBJECT.search(title) and REVISION.search(title):
                amended = True
                citations.append(_citation(match))
            elif PLAN_TITLE.search(title):
                citations.append(_citation(match))

    # 归属和状态分别核对。识别出属于哪一轮后，状态仍可能需要人工确认。
    disclosure_matches = list(FIRST_DISCLOSURE.finditer(text))
    status, quote = _status(doc, sentences)
    plan_id = None
    numbers = {citation.number for citation in citations}
    if amended or len(numbers) > 1:
        reason = "方案编号有冲突或涉及修订，需核对本次披露所对应的版本。"
    elif not numbers:
        reason = "正文中没有可绑定到回购报告书的明确编号，保留候选。"
    else:
        candidates = plans.get(next(iter(numbers)), [])
        eligible = [plan for plan in candidates if plan.can_precede(doc, calendar)]
        if len(eligible) != 1:
            reason = "当前时点没有唯一且先于该更新的同公司方案，保留候选。"
        else:
            plan = eligible[0]
            day = plan.disclosure_day()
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


def canonical_plan_ids(visible: list[Announcement]) -> dict[str, str]:
    """Collapse an original scheme and its report only with a shared explicit disclosure anchor."""
    plans = [doc for doc in visible if doc.role == "plan" and not REVISION.search(doc.title)]
    anchors = {}
    for doc in plans:
        values = {tuple(map(int, match.groups())) for match in FIRST_DISCLOSURE.finditer(_compact(doc.text))}
        if len(values) == 1:
            try:
                anchors[doc.id] = date(*next(iter(values)))
            except ValueError:
                pass
    mapping = {doc.id: doc.id for doc in plans}
    for report in plans:
        if "报告书" not in report.title or report.id not in anchors:
            continue
        candidates = [
            doc
            for doc in plans
            if doc.symbol == report.symbol
            and "方案" in doc.title
            and "报告书" not in doc.title
            and doc.disclosure_day() == anchors[report.id]
            and anchors.get(doc.id) == anchors[report.id]
            and doc.disclosure_day() < report.disclosure_day()
        ]
        if len(candidates) == 1:
            original = candidates[0]
            if (
                original.plan_keys
                and report.plan_keys
                and set(original.plan_keys).isdisjoint(report.plan_keys)
            ):
                continue
            mapping[report.id] = original.id
    return mapping
