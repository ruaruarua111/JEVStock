"""Versioned inputs and run storage. No UI or inference dependencies."""

from __future__ import annotations

import json
import re
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock

from .config import MAX_DOCUMENT_CHARS
from .data import (
    SHANGHAI,
    MarketDataFailure,
    Snapshot,
    load_snapshot,
    research_document_issue,
    write_snapshot,
)
from .trading import TradingError, rules_for_day


def atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False) as f:
        temporary = Path(f.name)
        try:
            json.dump(payload, f, ensure_ascii=False, indent=2, default=str)
        except BaseException:
            f.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def run_path(folder: Path, key: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", key):
        raise ValueError("运行编号格式无效")
    return folder / f"{key}.json"


def merged_market_issues(snapshots: list[Snapshot], bars: list) -> dict:
    failures, issues = {}, []
    for snapshot in snapshots:
        recorded = list(snapshot.market_data_failures)
        for issue in snapshot.data_issues:
            issues.append(issue)
            # 只迁移旧采集器的两种网络失败；冲突、缺页及未知错误不能靠补行情消除。
            match = re.fullmatch(
                r"(60[0-9]{4}) 行情未导入：(?:行情服务 HTTP ([3-5][0-9]{2})|"
                r"行情服务连接超时，请稍后重试或导入 CSV)；已保存公告，不可进行决策回测",
                issue,
            )
            if (
                match
                and match[1] in {company.symbol for company in snapshot.companies}
                and not any(f.issue == issue for f in recorded)
            ):
                recorded.append(
                    MarketDataFailure(
                        symbol=match[1],
                        sessions=snapshot.calendar,
                        kind="http" if match[2] else "connection",
                        status=int(match[2]) if match[2] else None,
                    )
                )
        for failure in recorded:
            failures[failure.model_dump_json()] = failure
    by_key = {(bar.symbol, bar.date): bar for bar in bars}
    resolved = {}
    for failure in failures.values():
        complete = all(
            (bar := by_key.get((failure.symbol, day))) is not None
            and all(
                getattr(bar, flag) is not None
                for flag in ("suspended", "special_treatment", "price_limit_exception", "corporate_action")
            )
            for day in failure.sessions
        )
        resolved[failure.issue] = resolved.get(failure.issue, True) and complete
    return {
        "data_issues": [issue for issue in dict.fromkeys(issues) if not resolved.get(issue, False)],
        # 原采集失败及覆盖范围仍随资料保存，解除当前缺项不会删除历史记录。
        "market_data_failures": list(failures.values()),
    }


def dataset_summary(snapshot: Snapshot, *, max_document_chars: int = MAX_DOCUMENT_CHARS) -> dict:
    counts = {c.symbol: sum(b.symbol == c.symbol for b in snapshot.bars) for c in snapshot.companies}
    excluded = [
        {
            "id": document.id,
            "title": document.title,
            "symbol": document.symbol,
            "reason": reason,
            "characters": len(document.text),
        }
        for document in snapshot.announcements
        if (reason := research_document_issue(document, max_document_chars)) is not None
    ]
    usable_documents = len(snapshot.announcements) - len(excluded)
    warnings = list(snapshot.data_issues)
    if snapshot.disclosure_calendar is None and any(
        a.precision == "day" and a.disclosure_day() < snapshot.calendar[0] for a in snapshot.announcements
    ):
        warnings.append("旧资料的披露日历早于行情窗口时覆盖不明，旧公告不应作为新的入场信号")
    unsupported = []
    for day in snapshot.calendar:
        try:
            rules_for_day(day)
        except TradingError:
            unsupported.append(day.isoformat())
    account_days, disabled_days = [], {}
    for day in snapshot.calendar:
        reasons = []
        bars = [b for b in snapshot.bars if b.date == day]
        if day.isoformat() in unsupported:
            reasons.append("该日不在已核验交易规则区间")
        if len({b.symbol for b in bars}) != len(snapshot.companies):
            reasons.append("该日行情未覆盖所选资料中的全部公司")
        if any(
            getattr(b, key) is None
            for b in bars
            for key in ("suspended", "special_treatment", "price_limit_exception", "corporate_action")
        ):
            reasons.append("历史市场状态尚未核验")
        if any(
            b.suspended or b.special_treatment or b.price_limit_exception or b.corporate_action for b in bars
        ):
            reasons.append("该日含当前撮合规则不支持的市场状态")
        if snapshot.data_issues:
            reasons.append("资料含未解决的数据缺项或冲突")
        if reasons:
            disabled_days[day.isoformat()] = reasons
        else:
            account_days.append(day.isoformat())
    return {
        "key": snapshot.digest,
        "id": snapshot.id,
        "kind": snapshot.kind,
        "description": snapshot.description,
        "companies": [c.model_dump() for c in snapshot.companies],
        "sessions": [d.isoformat() for d in snapshot.calendar],
        "announcement_count": len(snapshot.announcements),
        "data_status": "partial" if snapshot.data_issues or not snapshot.bars else "complete",
        "bar_counts": counts,
        "research_available": bool(usable_documents),
        "research_capability": {
            "status": "unavailable" if not usable_documents else "partial" if excluded else "ready",
            "max_document_chars": max_document_chars,
            "usable_documents": usable_documents,
            "excluded_documents": excluded,
        },
        "market_available": all(counts.values()),
        "unsupported_rule_days": unsupported,
        "account_days": account_days,
        "disabled_trade_days": disabled_days,
        "unreviewed_bars": sum(
            any(
                getattr(b, key) is None
                for key in ("suspended", "special_treatment", "price_limit_exception", "corporate_action")
            )
            for b in snapshot.bars
        ),
        "warnings": warnings,
        "sha256": snapshot.digest,
    }


class Repository:
    def __init__(self, root: Path, *, max_document_chars: int = MAX_DOCUMENT_CHARS):
        self.root = root
        self.max_document_chars = max_document_chars
        self.errors: list[str] = []
        self._lock = RLock()
        self._snapshots = {}
        self._summaries = {}
        self._record_index = {}

    def datasets(self) -> list[tuple[Path, Snapshot]]:
        paths = [
            self.root / "data/demo/snapshot.json",
            *sorted((self.root / "data/local").glob("*.json")),
            *sorted((self.root / "data/local/evaluation").glob("*/snapshot.json")),
        ]
        entries, errors = [], []
        with self._lock:
            for path in paths:
                if not path.is_file():
                    continue
                info = path.stat()
                stamp = (info.st_mtime_ns, info.st_ctime_ns, info.st_ino, info.st_size)
                cached = self._snapshots.get(path)
                if cached is None or cached[0] != stamp:
                    try:
                        cached = (stamp, load_snapshot(path), None)
                    except (OSError, ValueError) as exc:
                        cached = (stamp, None, f"{path.name}：{exc}")
                    self._snapshots[path] = cached
                if cached[2]:
                    errors.append(cached[2])
                else:
                    entries.append((path, cached[1]))
            self._snapshots = {p: c for p, c in self._snapshots.items() if p in paths}
            self.errors = errors
        entries.sort(key=lambda item: (item[1].kind != "source", item[1].id, item[0].stem != item[1].id))
        return list({snapshot.digest: (path, snapshot) for path, snapshot in entries}.values())

    def summaries(self) -> list[dict]:
        rows = []
        for path, snapshot in self.datasets():
            key = (snapshot.digest, "evaluation" in path.parts)
            with self._lock:
                if key not in self._summaries:
                    row = dataset_summary(snapshot, max_document_chars=self.max_document_chars)
                    row["purpose"] = (
                        "test" if snapshot.kind != "source" else "evaluation" if key[1] else "research"
                    )
                    self._summaries[key] = row
                rows.append(deepcopy(self._summaries[key]))
        return rows

    def records(self, dataset_key: str | None = None) -> list[dict]:
        rows, seen = [], set()
        # 列表只需要摘要。按文件版本更新索引，不在每次切页解析全部原文、SQL 和模型轨迹。
        with self._lock:
            for folder, kind in (
                ("runs", "research"),
                ("decisions", "decision"),
                ("backtest-runs", "backtest"),
                ("case-runs", "case"),
            ):
                for path in (self.root / "runtime" / folder).glob("*.json"):
                    seen.add(path)
                    info = path.stat()
                    stamp = (info.st_mtime_ns, info.st_ctime_ns, info.st_ino, info.st_size)
                    cached = self._record_index.get(path)
                    if cached is None or cached[0] != stamp:
                        record = json.loads(path.read_text(encoding="utf-8"))
                        row = {
                            "id": record["id"],
                            "kind": kind,
                            "dataset_key": record.get("dataset_key")
                            or record.get("snapshot", {}).get("sha256"),
                            "created_at": record.get("created_at", ""),
                            "as_of": record.get("as_of")
                            or record.get("task", {}).get("as_of")
                            or record.get("end"),
                            "status": record.get("status", "completed"),
                            "has_event_research": bool(record.get("research_ids")),
                        }
                        cached = (stamp, row)
                        self._record_index[path] = cached
                    if not dataset_key or cached[1]["dataset_key"] == dataset_key:
                        rows.append(dict(cached[1]))
            self._record_index = {p: c for p, c in self._record_index.items() if p in seen}
        return sorted(rows, key=lambda row: row["created_at"], reverse=True)

    def get(self, key: str) -> Snapshot:
        rows = [s for _, s in self.datasets() if key in {s.digest, s.id}]
        if len(rows) != 1:
            raise ValueError("资料不存在或编号对应多个版本，请使用完整 SHA256 选择版本")
        return rows[0]

    def put(self, payload: dict) -> dict:
        snapshot = Snapshot.model_validate(payload)
        path = self.root / "data/local" / f"snapshot-{snapshot.digest}.json"
        # 以内容摘要命名，不覆盖已有资料，已有账户始终能找到原始版本。
        if not path.exists():
            write_snapshot(snapshot, path)
        return dataset_summary(snapshot, max_document_chars=self.max_document_chars)

    def save_run(self, kind: str, payload: dict) -> dict:
        payload.setdefault("created_at", datetime.now(SHANGHAI).isoformat())
        path = run_path(self.root / "runtime" / kind, payload["id"])
        atomic_json(path, payload)
        # 同大小内容在时间精度较粗的挂载盘上也必须立即失效。
        with self._lock:
            self._record_index.pop(path, None)
        return payload

    def read_run(self, kind: str, key: str) -> dict:
        return json.loads(run_path(self.root / "runtime" / kind, key).read_text(encoding="utf-8"))

    def runs(self, kind: str) -> list[dict]:
        return [
            json.loads(p.read_text(encoding="utf-8"))
            for p in sorted(
                (self.root / "runtime" / kind).glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True
            )
        ]
