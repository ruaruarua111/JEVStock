"""Versioned, immutable input snapshots; dates are Shanghai market time."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SHANGHAI = ZoneInfo("Asia/Shanghai")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Company(StrictModel):
    symbol: str = Field(pattern=r"^60[0-9]{4}$")
    name: str
    board: Literal["SSE_MAIN"] = "SSE_MAIN"


class Announcement(StrictModel):
    id: str = Field(min_length=1, max_length=100)
    symbol: str = Field(pattern=r"^60[0-9]{4}$")
    role: Literal["plan", "update"]
    title: str
    published_at: str
    precision: Literal["day", "timestamp"] = "timestamp"
    # Only audited, explicit plan references qualify as pruning keys.
    plan_keys: list[str] | None = None
    key_evidence: str = ""
    text: str
    source_url: str
    extraction: Literal["complete", "partial", "failed"] = "complete"
    sha256: str = ""

    @model_validator(mode="after")
    def check_document(self):
        if self.precision == "day":
            date.fromisoformat(self.published_at)
        else:
            stamp = datetime.fromisoformat(self.published_at)
            if stamp.tzinfo is None:
                raise ValueError("timestamp 必须含时区，例如 +08:00")
        if self.plan_keys is not None:
            if not self.plan_keys or len(set(self.plan_keys)) != len(self.plan_keys):
                raise ValueError("未知回购计划编号请用 null，不能用空列表或重复键")
            if not self.key_evidence or self.key_evidence not in self.text:
                raise ValueError("剪枝键必须有原文中的 key_evidence")
            if any(key not in self.key_evidence for key in self.plan_keys):
                raise ValueError("每个剪枝键必须逐字出现在已核验的证据中")
        digest = sha256(self.text.encode("utf-8")).hexdigest()
        if self.sha256 and digest != self.sha256:
            raise ValueError("公告正文 SHA256 不匹配")
        self.sha256 = digest
        return self

    def disclosure_day(self) -> date:
        if self.precision == "day":
            return date.fromisoformat(self.published_at)
        return datetime.fromisoformat(self.published_at).astimezone(SHANGHAI).date()

    def available_at(self, calendar: list[date]) -> datetime:
        if self.precision == "timestamp":
            return datetime.fromisoformat(self.published_at).astimezone(SHANGHAI)
        published = date.fromisoformat(self.published_at)
        next_day = next((d for d in calendar if d > published), None)
        # A day-only publication beyond the supplied calendar remains unavailable.
        return datetime.combine(next_day or date.max, time.min, tzinfo=SHANGHAI)

    def can_precede(self, update: Announcement, calendar: list[date]) -> bool:
        # Weekend filings can have different disclosure dates but the same first visible trading day.
        return self.disclosure_day() <= update.disclosure_day() and self.available_at(
            calendar
        ) <= update.available_at(calendar)


def research_document_issue(document: Announcement, max_document_chars: int) -> str | None:
    """Catalog warnings and model inputs must use the same full-text eligibility rule."""
    if document.extraction != "complete":
        return "incomplete"
    if not document.text.strip():
        return "empty"
    if len(document.text) > max_document_chars:
        return "too_long"
    return None


class Bar(StrictModel):
    symbol: str = Field(pattern=r"^60[0-9]{4}$")
    date: date
    open: str
    high: str
    low: str
    close: str
    previous_close: str
    volume: int = Field(ge=0)
    suspended: bool | None = False
    special_treatment: bool | None = False
    price_limit_exception: bool | None = False
    corporate_action: bool | None = False

    @model_validator(mode="after")
    def prices(self):
        from decimal import Decimal, InvalidOperation

        try:
            prices = [Decimal(getattr(self, k)) for k in ("open", "high", "low", "close", "previous_close")]
        except InvalidOperation as exc:
            raise ValueError("行情价格必须是有效的十进制字符串") from exc
        if any(not p.is_finite() or p <= 0 or p != p.quantize(Decimal(".01")) for p in prices):
            raise ValueError("原始行情价格必须为正数，精度为分")
        opening, high, low, closing, _ = prices
        if high < max(opening, closing) or low > min(opening, closing) or high < low:
            raise ValueError("OHLC 范围无效")
        return self


class MarketDataFailure(StrictModel):
    symbol: str = Field(pattern=r"^60[0-9]{4}$")
    sessions: list[date] = Field(min_length=1)
    kind: Literal["http", "connection"]
    status: int | None = Field(default=None, ge=300, le=599)

    @model_validator(mode="after")
    def scope(self):
        if self.sessions != sorted(set(self.sessions)):
            raise ValueError("行情采集失败的日期须递增且不重复")
        if (self.kind == "http") != (self.status is not None):
            raise ValueError("HTTP 失败须记录响应状态，连接失败不附响应状态")
        return self

    @property
    def issue(self) -> str:
        reason = (
            f"行情服务 HTTP {self.status}"
            if self.kind == "http"
            else "行情服务连接超时，请稍后重试或导入 CSV"
        )
        return f"{self.symbol} 行情未导入：{reason}；已保存公告，不可进行决策回测"


class Snapshot(StrictModel):
    schema_version: Literal[1] = 1
    id: str
    kind: Literal["synthetic", "source"]
    description: str
    source_note: str
    calendar: list[date]
    companies: list[Company]
    announcements: list[Announcement]
    bars: list[Bar]
    # 披露日历可早于行情窗口。旧快照省略时沿用原日历，保持历史报告与账本哈希兼容。
    disclosure_calendar: list[date] | None = None
    data_issues: list[str] = Field(default_factory=list)
    market_data_failures: list[MarketDataFailure] = Field(default_factory=list)

    @field_validator("calendar")
    @classmethod
    def sorted_calendar(cls, value):
        if not value or value != sorted(set(value)):
            raise ValueError("交易日历必须非空、递增且不重复")
        return value

    @model_validator(mode="after")
    def consistency(self):
        if self.disclosure_calendar is not None:
            days = self.disclosure_calendar
            if not days or days != sorted(set(days)) or not set(self.calendar) <= set(days):
                raise ValueError("披露日历须递增不重复，并覆盖全部行情交易日")
            if any(a.disclosure_day() < days[0] for a in self.announcements):
                raise ValueError("披露日历没有覆盖最早公告，不能推断首次可见时间")
        symbols = {c.symbol for c in self.companies}
        if len(symbols) != len(self.companies):
            raise ValueError("公司代码重复")
        if len({a.id for a in self.announcements}) != len(self.announcements):
            raise ValueError("公告 ID 重复")
        keys = [(b.symbol, b.date) for b in self.bars]
        if len(set(keys)) != len(keys):
            raise ValueError("行情主键重复")
        if any(x.symbol not in symbols for x in [*self.announcements, *self.bars]):
            raise ValueError("公告或行情包含未登记证券")
        if any(b.date not in self.calendar for b in self.bars):
            raise ValueError("行情日期不在交易日历中")
        if any(
            failure.symbol not in symbols or not set(failure.sessions) <= set(self.calendar)
            for failure in self.market_data_failures
        ):
            raise ValueError("行情采集失败记录须属于资料证券池和交易日历")
        if self.kind == "source" and any(not a.source_url.startswith("https://") for a in self.announcements):
            raise ValueError("真实公告必须附 HTTPS 原始来源")
        if self.kind == "source":
            required_flags = {"suspended", "special_treatment", "price_limit_exception", "corporate_action"}
            if any(not required_flags <= b.model_fields_set for b in self.bars):
                raise ValueError("真实行情必须显式核验并填写停牌、ST、涨跌幅例外及公司行动标记")
        return self

    @property
    def digest(self) -> str:
        excluded = {"disclosure_calendar"} if self.disclosure_calendar is None else set()
        if not self.data_issues:
            excluded.add("data_issues")
        if not self.market_data_failures:
            excluded.add("market_data_failures")
        return sha256(self.model_dump_json(exclude=excluded).encode("utf-8")).hexdigest()

    @property
    def visibility_calendar(self) -> list[date]:
        return self.disclosure_calendar if self.disclosure_calendar is not None else self.calendar

    def bar(self, symbol: str, on: date) -> Bar | None:
        return next((b for b in self.bars if b.symbol == symbol and b.date == on), None)

    def visible_documents(self, as_of: date, symbols: list[str]) -> list[Announcement]:
        cutoff = datetime.combine(as_of, time(15), SHANGHAI)
        return [
            a
            for a in self.announcements
            if a.symbol in symbols and a.available_at(self.visibility_calendar) <= cutoff
        ]


def load_snapshot(path: str | Path) -> Snapshot:
    return Snapshot.model_validate_json(Path(path).read_text(encoding="utf-8"))


def write_snapshot(snapshot: Snapshot, path: str | Path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # The UI may be reading while a source refresh completes. Publish in one
    # rename only after validation and writing have completed.
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False) as f:
        temporary = Path(f.name)
        try:
            f.write(snapshot.model_dump_json(indent=2))
        except BaseException:
            f.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def demo_snapshot() -> Snapshot:
    """Authored test data, never scraped or presented as actual listed-company facts."""
    days = [date(2026, 10, 12) + timedelta(days=i) for i in range(12)]
    days = [d for d in days if d.weekday() < 5]
    companies = [Company(symbol=f"60010{i}", name=f"虚构样本{label}") for i, label in enumerate("甲乙丙")]
    docs: list[Announcement] = []

    def doc(id, company, role, day, keys, text, *, precision="timestamp", extraction="complete"):
        evidence = "、".join(keys) if keys else ""
        docs.append(
            Announcement(
                id=id,
                symbol=companies[company].symbol,
                role=role,
                title=text.split("。", 1)[0],
                published_at=f"2026-10-{day:02d}" + ("T08:00:00+08:00" if precision == "timestamp" else ""),
                precision=precision,
                plan_keys=keys,
                key_evidence=evidence,
                text=text,
                source_url=f"fixture://repurchase/{id}",
                extraction=extraction,
            )
        )

    doc(
        "p-a1",
        0,
        "plan",
        12,
        ["A-2026-01"],
        "回购计划 A-2026-01。公司拟用自有资金回购股份，金额 5000 万至 1 亿元，用于注销减少注册资本。董事会已通过。",
    )
    doc(
        "p-a2",
        0,
        "plan",
        12,
        ["A-2026-02"],
        "回购计划 A-2026-02。拟回购 3000 万元股份用于员工持股，期限为六个月。",
    )
    doc("p-b1", 1, "plan", 12, ["B-2026-01"], "回购计划 B-2026-01。董事会拟用 8000 万元回购股份用于注销。")
    doc(
        "p-c1",
        2,
        "plan",
        12,
        None,
        "公司于 2026 年 10 月 12 日通过回购方案，拟回购 2000 万元用于员工激励。原文未给出计划编号。",
    )
    doc(
        "u-a1",
        0,
        "update",
        13,
        ["A-2026-01"],
        "回购计划 A-2026-01 进展。截至公告日已累计回购 1200 万元，尚未完成，后续继续实施。",
    )
    doc(
        "u-a2",
        0,
        "update",
        14,
        ["A-2026-02"],
        "回购计划 A-2026-02 终止。因资金安排调整，董事会决定终止本次回购，累计成交金额为零。",
    )
    doc(
        "u-b1",
        1,
        "update",
        14,
        ["B-2026-01"],
        "回购计划 B-2026-01 已实施完毕。累计成交金额 8100 万元，回购股份将全部注销。",
    )
    doc(
        "u-c1",
        2,
        "update",
        14,
        None,
        "关于 2026 年 10 月 12 日回购方案的进展。已回购 500 万元用于员工激励，尚在实施，原文未提供计划编号。",
    )
    doc(
        "u-a3",
        0,
        "update",
        15,
        None,
        "本公告只披露 A-2026-01 用于注销的回购进展：已累计回购 3000 万元；A-2026-02 员工持股计划已终止，此处仅为背景提及。",
    )
    doc("u-a4", 0, "update", 19, ["A-2026-01"], "回购计划 A-2026-01 已完成，累计回购 9000 万元。")
    doc(
        "u-c-day",
        2,
        "update",
        15,
        None,
        "10 月 12 日员工激励回购方案进展：累计成交 1200 万元，继续实施。",
        precision="day",
    )
    doc("u-c-bad", 2, "update", 16, None, "公告 PDF 提取失败，仅有封面。", extraction="failed")
    # Same semantic content, distinct evidence row: query-local deduplication must retain both rows.
    docs.append(
        docs[4].model_copy(update={"id": "u-a1-copy", "source_url": "fixture://repurchase/u-a1-copy"})
    )
    bars = []
    for i, company in enumerate(companies):
        previous = 1000 + i * 500
        for j, day in enumerate(days):
            opening = previous + [10, -5, 20, -15, 8, 3, -10, 12, 6, -4][j]
            close = opening + [8, 5, -12, 10, -3, 6, 8, -5, 10, 3][j]
            money = lambda x: f"{x / 100:.2f}"
            bars.append(
                Bar(
                    symbol=company.symbol,
                    date=day,
                    open=money(opening),
                    close=money(close),
                    high=money(max(opening, close) + 10),
                    low=money(min(opening, close) - 10),
                    previous_close=money(previous),
                    volume=1000000,
                )
            )
            previous = close
    return Snapshot(
        id="synthetic-repurchase-v1",
        kind="synthetic",
        description="自编回购公告与行情，仅供软件演示；代码和公司对应关系为虚构。",
        source_note="CC0 authored fixture; no market data or investment signal",
        calendar=days,
        companies=companies,
        announcements=docs,
        bars=bars,
    )
