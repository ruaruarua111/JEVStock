"""Optional AI entry filter over already risk-checked rule actions."""

from __future__ import annotations

import copy
import json
import uuid
from hashlib import sha256

import httpx
import jsonschema

ENTRY_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["reviews"],
    "properties": {
        "reviews": {
            "type": "array",
            "minItems": 1,
            "maxItems": 8,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["symbol", "allow_entry", "reason", "evidence_ids"],
                "properties": {
                    "symbol": {"type": "string"},
                    "allow_entry": {"type": "boolean"},
                    "reason": {"type": "string", "minLength": 1, "maxLength": 1200},
                    "evidence_ids": {"type": "array", "items": {"type": "string"}},
                },
            },
        }
    },
}


def entry_messages(items):
    return [
        {
            "role": "user",
            "content": json.dumps(
                {
                    "task": "Review simulated stock ENTRY candidates, not price predictions. The rule engine has already enforced trend, volatility budget, cash and market rules. Confirm only if supplied current-round filing evidence supports an actually executing active repurchase and no ambiguity is apparent. Defer if evidence conflicts or is insufficient. Do not change quantity, price, sell actions, parameters, or add securities. Use only supplied facts; no tools. Return one review per symbol, preserve exact IDs, cite the update_id for any approval. Explain the supplied evidence or risk issue briefly; never promise profits.",
                    "items": items,
                },
                ensure_ascii=False,
            ),
        }
    ]


def apply_entry_reviews(rows, answer):
    jsonschema.Draft202012Validator(ENTRY_SCHEMA).validate(answer)
    candidates = {r["symbol"]: r for r in rows if r["action"] == "buy"}
    reviews = answer["reviews"]
    if len(reviews) != len(candidates) or {r["symbol"] for r in reviews} != set(candidates):
        raise ValueError("AI 复核证券不完整或重复，未采用该结果")
    by_symbol = {r["symbol"]: r for r in reviews}
    result = copy.deepcopy(rows)
    for row in result:
        if row["symbol"] not in by_symbol:
            continue
        review = by_symbol[row["symbol"]]
        event = row.get("event") or {}
        allowed = (
            {event.get("plan_id"), event.get("update_id")} | set(event.get("plan_evidence_ids", []))
        ) - {None}
        if (
            not set(review["evidence_ids"]) <= allowed
            or review["allow_entry"]
            and event.get("update_id") not in review["evidence_ids"]
        ):
            raise ValueError("AI 引用了本次输入以外的公告，或确认入场时没有引用执行证据")
        row["rule_candidate"] = {k: row.get(k) for k in ("action", "quantity", "limit")}
        row["ai_review"] = review
        if not review["allow_entry"]:
            row.update(action="skip", quantity=0, limit=None, reserved_fen=0, target_budget_fen=0)
            row["reasons"] = [*row["reasons"], "AI 入场复核推迟：" + review["reason"]]
        else:
            row["reasons"] = [*row["reasons"], "AI 入场复核通过：" + review["reason"]]
    return result


class EntryReviewer:
    def __init__(self, config, progress=lambda *_, **__: None, transport=None):
        self.config, self.progress, self.transport = config, progress, transport
        self.calls = []

    def __call__(self, rows):
        result = copy.deepcopy(rows)
        candidates = [r for r in result if r["action"] == "buy"]
        for start in range(0, len(candidates), 8):
            batch = candidates[start : start + 8]
            # 只传本次截止日已计算的特征和事件，不传未来收益、人工标签或公司名单答案。
            items = [
                {
                    k: r.get(k)
                    for k in (
                        "symbol",
                        "as_of",
                        "action",
                        "quantity",
                        "limit",
                        "features",
                        "event",
                        "reasons",
                    )
                }
                for r in batch
            ]
            run_id = "entry-" + uuid.uuid4().hex
            self.progress("ai_entry_review", start, len(candidates), model_run_id=run_id)
            try:
                with httpx.Client(transport=self.transport, timeout=75, trust_env=False) as client:
                    response = client.post(
                        self.config.slow_url.removesuffix("v1/") + "reviews/entries",
                        json={"run_id": run_id, "items": items},
                        headers={"Authorization": f"Bearer {self.config.token}"},
                    )
                if response.is_error:
                    raise ValueError(
                        "AI 入场复核失败：" + str(response.json().get("detail", "模型服务不可用"))[:1000]
                    )
                returned = response.json()
            except httpx.HTTPError as exc:
                raise ValueError("AI 入场复核连接失败；没有静默改回纯规则建议") from exc
            reviewed = apply_entry_reviews(batch, returned["value"])
            replacements = {r["symbol"]: r for r in reviewed}
            result = [replacements.get(r["symbol"], r) for r in result]
            self.calls.append(
                {
                    "run_id": run_id,
                    "input_sha256": sha256(json.dumps(items, sort_keys=True).encode()).hexdigest(),
                    "symbols": [r["symbol"] for r in batch],
                    "model": returned["model"],
                    "elapsed_ms": returned["elapsed_ms"],
                    "usage": returned["usage"],
                    "reviews": returned["value"]["reviews"],
                }
            )
            self.progress("ai_entry_review", min(start + len(batch), len(candidates)), len(candidates))
        return result
