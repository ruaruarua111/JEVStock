"""Turn audited research results into dated facts consumed by strategies."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from typing import Literal

from pydantic import Field

from .data import SHANGHAI, Snapshot, StrictModel
from .repurchase_evidence import canonical_plan_ids
from .research import MATCH_CONDITION, STATUS_CONDITIONS

STATES = {"进行中": "active", "已完成": "completed", "已终止": "terminated", "待核验": "review"}
FACTS_VERSION = "event-facts-v4"


class EventFact(StrictModel):
    symbol: str
    plan_id: str | None
    update_id: str
    state: Literal["active", "completed", "terminated", "review"]
    available_at: str
    disclosed_on: date
    research_as_of: date
    research_id: str
    origin: str
    evidence_url: str
    evidence_quote: str
    amount_fen: int | None = None
    shares: int | None = None
    amount_quote: str | None = None
    changes: list[str] = Field(default_factory=list)
    plan_evidence_ids: list[str] = Field(default_factory=list)
    verification_attempt_ids: list[str] = Field(default_factory=list)


def latest_event_facts(facts: list[EventFact]) -> list[EventFact]:
    """A simultaneous state conflict must not be resolved by document-ID ordering."""
    groups = {}
    for fact in facts:
        groups.setdefault((fact.symbol, fact.plan_id or fact.update_id), []).append(fact)
    result = []
    for group in groups.values():
        latest = max(f.available_at for f in group)
        evidence = [f for f in group if f.available_at == latest]
        chosen = max(evidence, key=lambda f: (f.disclosed_on, f.update_id))
        if len({f.state for f in evidence}) > 1:
            chosen = chosen.model_copy(
                update={
                    "state": "review",
                    "changes": [*chosen.changes, "同一可见时间的状态存在冲突，需核对原文"],
                }
            )
        result.append(chosen)
    return sorted(result, key=lambda f: (f.available_at, f.disclosed_on, f.update_id))


def current_event_overview(facts: list[EventFact]) -> list[dict]:
    """Summarize the latest visible evidence per round, keeping conflicts explicit."""
    groups = {}
    for fact in facts:
        # 未确定归属的公告不能因为 plan_id 都是空就并成同一轮。
        groups.setdefault((fact.symbol, fact.plan_id or fact.update_id), []).append(fact)
    rows = []
    for group in groups.values():
        latest = max(f.available_at for f in group)
        evidence = [f for f in group if f.available_at == latest]
        states = {f.state for f in evidence}
        head = latest_event_facts(group)[0]
        rows.append(
            {
                "symbol": head.symbol,
                "plan_id": head.plan_id,
                "plan_evidence_ids": head.plan_evidence_ids,
                "state": head.state if len(states) == 1 else "review",
                "available_at": latest,
                "evidence_ids": [f.update_id for f in evidence],
                "amount_fen": head.amount_fen if len(evidence) == 1 else None,
                "shares": head.shares if len(evidence) == 1 else None,
                "history_count": len(group),
                "conflict": len(states) > 1,
            }
        )
    return sorted(rows, key=lambda row: (row["symbol"], row["available_at"], row["plan_id"] or ""))


def explicit_numbers(text: str) -> dict:
    """只提取当前句中唯一且明确的已执行数字，预算、否定和背景数值保持缺失。"""
    amounts, quantities = set(), set()
    quotes = {}

    def number(match, scale):
        raw = match[1]
        if not re.fullmatch(r"(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:\.\d+)?", raw):
            return None
        try:
            value = (
                Decimal(raw.replace(",", "").replace("，", ""))
                * {None: 1, "万": 10000, "亿": 100000000}[match[2]]
                * scale
            )
            return int(value) if value.is_finite() and value == value.to_integral_value() else None
        except (InvalidOperation, OverflowError):
            return None

    for sentence in re.split(r"[。；\n]", text):
        compact = re.sub(r"\s+", "", sentence)
        if "回购" not in compact or re.search(r"上一|上轮|此前|曾于|拟|预计|不超过|尚未", compact):
            continue
        for match in re.finditer(
            r"(?:累计使用资金|使用资金总额|已支付的总金额|已支付总金额)[为约人民币：:]*([\d,，.]+)(亿|万)?元",
            compact,
        ):
            amount = number(match, 100)
            amounts.add(amount)
            quotes.setdefault(amount, sentence.strip())
        for match in re.finditer(r"(?:已累计|累计|本次)回购(?:公司|A股)?股份([\d,，.]+)(亿|万)?股", compact):
            quantities.add(number(match, 1))
    amount = next(iter(amounts)) if len(amounts) == 1 else None
    quantity = next(iter(quantities)) if len(quantities) == 1 else None
    return {
        "amount_fen": amount,
        "shares": quantity,
        "amount_quote": quotes.get(amount) if amount is not None else None,
    }


def _verified_boolean_inputs(report: dict) -> dict:
    route_hash = report.get("agent_route", {}).get("configuration_sha256")
    if not route_hash or not report.get("model_audit_available"):
        return {}
    proofs = {}
    for call in report.get("model_calls", []):
        if (
            call.get("stage") != "slow"
            or call.get("run_id") != report["id"]
            or call.get("success") is not True
            or call.get("accepted") is not True
            or call.get("route_sha256") != route_hash
            or not call.get("attempt_id")
            or call.get("answer_type") not in {"boolean", "number"}
        ):
            continue
        condition = call.get("condition")
        if not isinstance(condition, str):
            continue
        predicate = sha256(condition.encode()).hexdigest()
        if call.get("predicate_sha256") != predicate:
            continue
        identities = call.get("item_ids", [])
        answers = call.get("answers", {})
        if isinstance(answers, dict):
            answers = answers.get("answers")
        if (
            not isinstance(answers, list)
            or not isinstance(identities, list)
            or len(answers) != len(identities)
        ):
            continue
        for identity, answer in zip(identities, answers, strict=True):
            exact_boolean = (
                type(answer) is bool
                if call["answer_type"] == "boolean"
                else type(answer) in (int, float) and answer in (0, 1)
            )
            if (
                not isinstance(identity, dict)
                or set(identity) not in ({"plan_id", "update_id"}, {"doc_id"})
                or any(not isinstance(value, str) or not value for value in identity.values())
            ):
                continue
            key = (predicate, tuple(sorted(identity.items())))
            # An accepted fractional answer stays unresolved even beside another exact answer.
            proofs.setdefault(key, []).append((bool(answer) if exact_boolean else None, call["attempt_id"]))
    return proofs


def _event_verification(proofs: dict, row: dict) -> list[str]:
    requirements = [
        (MATCH_CONDITION, {"plan_id": row["plan_id"], "update_id": row["update_id"]}, True),
        *(
            (condition, {"doc_id": row["update_id"]}, label == row["status"])
            for label, condition in STATUS_CONDITIONS.items()
        ),
    ]
    if row["status"] not in STATUS_CONDITIONS:
        return []
    attempts = set()
    for condition, identity, expected in requirements:
        key = (sha256(condition.encode()).hexdigest(), tuple(sorted(identity.items())))
        evidence = proofs.get(key, [])
        if not evidence or {answer for answer, _ in evidence} != {expected}:
            return []
        attempts.update(attempt for _, attempt in evidence)
    return sorted(attempts)


def facts_from_report(snapshot: Snapshot, report: dict) -> list[EventFact]:
    if report.get("snapshot", {}).get("sha256") != snapshot.digest:
        raise ValueError("研究结果与资料版本不一致")
    if report.get("status") not in {"completed", "partial"}:
        raise ValueError("研究尚未成功，不能用空结果代替模型失败")
    as_of = date.fromisoformat(report["task"]["as_of"])
    docs = {a.id: a for a in snapshot.visible_documents(as_of, report["task"]["symbols"])}
    aliases = canonical_plan_ids(list(docs.values()))
    origin = "live_models" if report["profile"] == "live" else "fixture_models"
    verified = origin == "fixture_models" or (
        report.get("model_audit_available")
        and any(c.get("stage") == "slow" and c.get("success") for c in report.get("model_calls", []))
    )
    require_item_audit = (
        report.get("model_provider") == "auto" or report.get("audit_contract_version", 1) >= 2
    )
    proofs = _verified_boolean_inputs(report) if require_item_audit else {}
    result = []
    matched = set()
    for row in report["events"]:
        update = docs.get(row["update_id"])
        plan = docs.get(row["plan_id"])
        if update is None or plan is None or plan.symbol != update.symbol:
            raise ValueError("事件缺少当时可见的同公司方案和原文")
        available = update.available_at(snapshot.visibility_calendar).astimezone(SHANGHAI).isoformat()
        if row["available_at"] != available:
            raise ValueError("事件首次可见时间与原件不一致")
        matched.add(update.id)
        attempts = _event_verification(proofs, row) if require_item_audit else []
        trusted = bool(attempts) if require_item_audit else verified
        result.append(
            EventFact(
                symbol=update.symbol,
                plan_id=aliases.get(plan.id, plan.id),
                plan_evidence_ids=sorted(
                    key for key, target in aliases.items() if target == aliases.get(plan.id, plan.id)
                ),
                update_id=update.id,
                state=STATES.get(row["status"], "review") if trusted else "review",
                verification_attempt_ids=attempts,
                changes=["缺少与本公告对应的一致、明确慢核验凭据，状态保留待核验"]
                if require_item_audit and not trusted
                else [],
                available_at=available,
                disclosed_on=update.disclosure_day(),
                research_as_of=as_of,
                research_id=report["id"],
                origin=origin,
                evidence_url=update.source_url,
                evidence_quote=update.text,
                **explicit_numbers(update.text),
            )
        )
    # 较新的未归属公告不能被旧的“进行中”结论遮住。
    for doc in docs.values():
        if doc.role == "update" and doc.id not in matched:
            result.append(
                EventFact(
                    symbol=doc.symbol,
                    plan_id=None,
                    update_id=doc.id,
                    state="review",
                    available_at=doc.available_at(snapshot.visibility_calendar).isoformat(),
                    disclosed_on=doc.disclosure_day(),
                    research_as_of=as_of,
                    research_id=report["id"],
                    origin=origin,
                    evidence_url=doc.source_url,
                    evidence_quote=doc.text,
                )
            )
    grouped = {}
    for fact in result:
        key = (fact.symbol, fact.plan_id, fact.update_id)
        prior = grouped.get(key)
        if prior is not None and prior.state != fact.state:
            fact = fact.model_copy(update={"state": "review"})
        grouped[key] = fact
    ordered = sorted(grouped.values(), key=lambda f: (f.available_at, f.disclosed_on, f.update_id))
    previous = {}
    for fact in ordered:
        if fact.plan_id is None:
            fact.changes.append("归属尚未确定，不能汇总到具体回购轮次")
            continue
        key = (fact.symbol, fact.plan_id)
        prior = previous.get(key)
        if prior is None:
            fact.changes.append("首次可见的本轮披露")
        elif prior.state != fact.state:
            fact.changes.append(f"状态由 {prior.state} 变为 {fact.state}")
        else:
            fact.changes.append("状态未变，更新披露证据")
        if len(fact.plan_evidence_ids) > 1:
            fact.changes.append("方案公告与报告书的首次披露日一致，归为同一轮；各原件编号均保留")
        if (
            prior
            and fact.amount_fen is not None
            and prior.amount_fen is not None
            and fact.amount_fen != prior.amount_fen
        ):
            fact.changes.append("已执行金额披露值变化，具体统计口径见引用原文")
        previous[key] = fact
    return ordered
