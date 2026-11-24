"""Versioned inputs and run storage. No UI or inference dependencies."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from .catalog import snapshot_catalog
from .data import SHANGHAI, Snapshot, load_snapshot, write_snapshot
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


def dataset_summary(snapshot: Snapshot) -> dict:
    counts = {c.symbol: sum(b.symbol == c.symbol for b in snapshot.bars) for c in snapshot.companies}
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
    return {
        "key": snapshot.digest,
        "id": snapshot.id,
        "kind": snapshot.kind,
        "description": snapshot.description,
        "companies": [c.model_dump() for c in snapshot.companies],
        "sessions": [d.isoformat() for d in snapshot.calendar],
        "announcement_count": len(snapshot.announcements),
        "bar_counts": counts,
        "research_available": bool(snapshot.announcements),
        "market_available": all(counts.values()),
        "unsupported_rule_days": unsupported,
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
    def __init__(self, root: Path):
        self.root = root
        self.errors: list[str] = []

    def datasets(self) -> list[tuple[Path, Snapshot]]:
        entries, errors = snapshot_catalog(self.root)
        for path in sorted((self.root / "data/local/evaluation").glob("*/snapshot.json")):
            try:
                entries.append((path, load_snapshot(path)))
            except (OSError, ValueError) as exc:
                errors.append(f"{path.parent.name}/{path.name}：{exc}")
        self.errors = errors
        return list({snapshot.digest: (path, snapshot) for path, snapshot in entries}.values())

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
        return dataset_summary(snapshot)

    def save_run(self, kind: str, payload: dict) -> dict:
        payload.setdefault("created_at", datetime.now(SHANGHAI).isoformat())
        atomic_json(run_path(self.root / "runtime" / kind, payload["id"]), payload)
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
