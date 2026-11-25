"""Discover validated snapshots and expose only prices visible at the cutoff."""

from datetime import date
from pathlib import Path

from .data import Snapshot, load_snapshot


def snapshot_catalog(root: Path) -> tuple[list[tuple[Path, Snapshot]], list[str]]:
    entries, errors = [], []
    for path in [root / "data/demo/snapshot.json", *sorted((root / "data/local").glob("*.json"))]:
        if not path.exists():
            continue
        try:
            entries.append((path, load_snapshot(path)))
        except (OSError, ValueError) as exc:
            errors.append(f"{path.name}：{exc}")
    # 同一资料 ID 优先用以 ID 命名的快照，让已有链接继续指向原资料。
    entries.sort(key=lambda item: (item[1].kind != "source", item[1].id, item[0].stem != item[1].id))
    return entries, errors


def default_research_day(snapshot: Snapshot) -> date:
    if snapshot.kind == "source":
        available = [
            a.available_at(snapshot.visibility_calendar).date()
            for a in snapshot.announcements
            if a.role == "update" and a.available_at(snapshot.visibility_calendar).date() in snapshot.calendar
        ]
        if available:
            return max(available)
    return snapshot.calendar[min(2, len(snapshot.calendar) - 1)]


def visible_prices(snapshot: Snapshot, as_of: date, *, symbols: list[str] | None = None) -> list[dict]:
    selected = set(symbols) if symbols is not None else None
    return [
        {
            "证券": b.symbol,
            "日期": b.date,
            "开盘": float(b.open),
            "最高": float(b.high),
            "最低": float(b.low),
            "收盘": float(b.close),
            "前收盘": float(b.previous_close),
            "成交量（股）": b.volume,
        }
        for b in snapshot.bars
        if b.date <= as_of and (selected is None or b.symbol in selected)
    ]
