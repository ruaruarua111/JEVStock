"""Reproducible, bounded SAIC historical case; no generated quotes or decisions."""

from __future__ import annotations

import io
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import httpx

from .data import Announcement, Snapshot, write_snapshot

CASE_ID = "saic-repurchase-2024"
START, END = date(2024, 5, 27), date(2024, 6, 21)
DOCUMENTS = [
    {
        "id": "saic-plan-20230614",
        "role": "plan",
        "published_at": "2023-06-14",
        "title": "上汽集团关于以集中竞价交易方式回购公司股份方案的公告暨回购报告书",
        "url": "https://www.saicmotor.com/chinese/images/tzzgx/ggb/lsgg/2023nlsgg/2023/6/13/76779DECB9194E24B6244BDF49A458E2.pdf",
        "sha256": "cf09dcdf31a698a2e04780ab8c8e509f955fdbbc582ef28c27c9e92f9ba85416",
    },
    {
        "id": "saic-progress-20240604",
        "role": "update",
        "published_at": "2024-06-04",
        "title": "上汽集团关于以集中竞价交易方式回购公司股份的回购进展公告（2024年5月）",
        "url": "https://www.saicmotor.com/chinese/images/tzzgx/ggb/lsgg/2024nlsgg/2024/6/3/61A9C57E9F614F70BDF3D963007A7367.pdf",
        "sha256": "5c25f36893955998f064a1d5aa6af299f43972f8a901d5acf48ebbe09cce0c0a",
    },
    {
        "id": "saic-completion-20240613",
        "role": "update",
        "published_at": "2024-06-13",
        "title": "上汽集团关于股份回购实施结果暨股份变动的公告",
        "url": "https://static.cninfo.com.cn/finalpage/2024-06-13/1220337180.PDF",
        "sha256": "48cf76adba4910ebdb7d2054f3f15edc52a7da34c4c181ea34a733b66fe12b3c",
    },
]
TENCENT = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh600104,day,2024-05-24,2024-06-21,640,"
SOHU = "https://q.stock.sohu.com/hisHq?code=cn_600104&start=20240524&end=20240621&stat=1&order=A&period=d&rt=json"
CALENDAR = "https://www.sse.com.cn/disclosure/announcement/general/c/c_20240530_10758158.shtml"
DIVIDENDS = "https://www.saicmotor.com/chinese/tzzgx/jbqk/gbbhjfhqk/index.shtml"


def trading_calendar() -> list[date]:
    # The SSE notice specifies June 10 closed, June 11 reopened. No other
    # exchange holiday falls in this small, explicitly audited window.
    return [
        d
        for i in range((END - START).days + 1)
        if (d := START + timedelta(days=i)).weekday() < 5 and d != date(2024, 6, 10)
    ]


def reconcile_quotes(
    tencent: dict,
    sohu: list,
    *,
    symbol: str = "600104",
    sessions: list[date] | None = None,
    previous_day: date = date(2024, 5, 24),
    sources: tuple[str, str] = (TENCENT, SOHU),
) -> tuple[list[dict], dict]:
    """Require both providers to agree; never use Tencent's current `qt`/`prec`."""
    if tencent.get("code") != 0 or len(sohu) != 1 or sohu[0].get("status") != 0:
        raise ValueError("历史行情源返回错误")
    if sohu[0].get("code") != f"cn_{symbol}":
        raise ValueError("行情源证券代码不符")
    left = tencent["data"][f"sh{symbol}"]["day"]  # `day`, not qfqday/hfqday
    right = sohu[0]["hq"]
    # 多取的第一条行情提供首个回放日的前收盘，导入从 sessions 的第一天起。
    expected = [previous_day, *(trading_calendar() if sessions is None else sessions)]
    if [date.fromisoformat(r[0]) for r in left] != expected or [
        date.fromisoformat(r[0]) for r in right
    ] != expected:
        raise ValueError("行情缺失、重复、无序或与已核验交易日历不一致")
    bars = []
    previous = Decimal(left[0][2])
    for a, b in zip(left, right):
        # Tencent: date, open, close, high, low, volume(lots).
        # Sohu: date, open, close, change, change%, low, high, volume(lots), amount(10k).
        if any(Decimal(a[i]) != Decimal(b[j]) for i, j in [(1, 1), (2, 2), (3, 6), (4, 5), (5, 7)]):
            raise ValueError(f"{a[0]} 两家行情源 OHLC/成交量不一致，停止导入")
        on = date.fromisoformat(a[0])
        if on != previous_day:
            if Decimal(b[2]) - Decimal(b[3]) != previous:
                raise ValueError(f"{on} 前收盘与另一来源涨跌额不符，可能存在除权或数据异常")
            volume = Decimal(a[5]) * 100
            if volume <= 0 or volume != volume.to_integral_value():
                raise ValueError(f"{on} 无成交或成交量单位异常")
            average = Decimal(b[8]) * 10000 / volume
            if not Decimal(a[4]) <= average <= Decimal(a[3]):
                raise ValueError(f"{on} 成交均价超出区间，拒绝错误的成交量单位")
            bars.append(
                {
                    "symbol": symbol,
                    "date": on.isoformat(),
                    **{
                        k: f"{Decimal(a[i]):.2f}"
                        for k, i in [("open", 1), ("close", 2), ("high", 3), ("low", 4)]
                    },
                    "previous_close": f"{previous:.2f}",
                    "volume": int(volume),
                    # These flags apply ONLY to the reviewed case, not arbitrary tickers.
                    "suspended": False,
                    "special_treatment": False,
                    "price_limit_exception": False,
                    "corporate_action": False,
                }
            )
        previous = Decimal(a[2])
    return bars, {
        "providers": list(sources),
        "compared_rows": len(left),
        "imported_rows": len(bars),
        "fields": ["open", "high", "low", "close", "volume"],
        "mismatches": 0,
        "previous_close": "preceding unadjusted close, checked against Sohu close minus change",
        "volume": "raw lots × 100 shares; providers round to lots",
        "ignored_response_fields": ["qt (current quote)", "prec", "market"],
    }


def fetch_artifact(
    root: Path, name: str, url: str, *, refresh: bool, expected_hash: str | None = None
) -> tuple[bytes, dict]:
    # 不论从哪里读取，原始资料都要校验大小。有固定哈希的文件还要核对内容。
    path = root / "data/local/raw" / name
    cached = path.is_file() and not refresh
    max_bytes = 25 * 1024 * 1024
    if cached:
        with path.open("rb") as file:
            raw = file.read(max_bytes + 1)
    else:
        chunks, size = [], 0
        with httpx.stream("GET", url, timeout=45, follow_redirects=False) as response:
            response.raise_for_status()
            if response.status_code != 200:
                raise ValueError(f"来源未返回完整内容：{url}")
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > max_bytes:
                    raise ValueError("来源超过 25 MB，停止导入")
                chunks.append(chunk)
        raw = b"".join(chunks)
    if len(raw) > max_bytes:
        raise ValueError("来源超过 25 MB，停止导入")
    digest = sha256(raw).hexdigest()
    if expected_hash and digest != expected_hash:
        raise ValueError(f"{name} 原始 PDF 哈希变化，须重新核验来源")
    if not cached:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    return raw, {
        "file": str(path.relative_to(root)),
        "url": url,
        "sha256": digest,
        "bytes": len(raw),
        "cached": cached,
    }


def build_case(root: Path, *, refresh: bool = False) -> tuple[Snapshot, dict]:
    from importlib.metadata import version

    from pypdf import PdfReader

    raw_dir = root / "data/local/raw"
    artifacts = []

    def fetch(name: str, url: str, expected_hash: str | None = None) -> bytes:
        raw, artifact = fetch_artifact(root, name, url, refresh=refresh, expected_hash=expected_hash)
        artifacts.append(artifact)
        return raw

    docs = []
    for entry in DOCUMENTS:
        raw = fetch(entry["id"] + ".pdf", entry["url"], entry["sha256"])
        if not raw.startswith(b"%PDF"):
            raise ValueError("来源不是 PDF")
        reader = PdfReader(io.BytesIO(raw))
        if len(reader.pages) > 100:
            raise ValueError("PDF 超过页数预算")
        pages = [p.extract_text() or "" for p in reader.pages]
        if not all(p.strip() for p in pages):
            raise ValueError("PDF 提取不完整，需要人工处理；不以摘要代替全文")
        text = "\n".join(pages)
        docs.append(
            Announcement(
                id=entry["id"],
                symbol="600104",
                role=entry["role"],
                title=entry["title"],
                published_at=entry["published_at"],
                precision="day",
                text=text,
                source_url=entry["url"],
                plan_keys=None,
                extraction="complete",
            )
        )
        (raw_dir / (entry["id"] + ".txt")).write_text(text, encoding="utf-8")
        artifacts[-1].update(pages=len(pages), text_sha256=docs[-1].sha256, characters=len(text))
    calendar = fetch("sse-2024-dragon-boat.html", CALENDAR).decode("utf-8")
    if "6月10日（星期一）休市" not in calendar or "6月11日（星期二）起照常开市" not in calendar:
        raise ValueError("交易所日历来源变化，须复核")
    dividend = fetch("saic-dividends.html", DIVIDENDS).decode("utf-8")
    if "2024-08-16" not in dividend or "2023-07-19" not in dividend:
        raise ValueError("发行人除息日来源变化，须复核")
    bars, reconciliation = reconcile_quotes(
        json.loads(fetch("tencent-probe.json", TENCENT)),
        json.loads(fetch("sohu-crosscheck.json", SOHU).decode("gb18030")),
    )
    snapshot = Snapshot(
        id=CASE_ID,
        kind="source",
        description="上汽集团（600104）真实历史案例：2023 年回购方案、2024 年 5 月进展和 6 月完成公告，配合 2024-05-27 至 06-21 未复权日行情。",
        source_note=(
            "公告来自上汽集团官网与巨潮资讯，pypdf 提取全部 16 页，未生成或摘编正文。仅有发布日期，"
            "6 月 4 日进展从 6 月 5 日可见；6 月 13 日完成公告从 6 月 14 日可见。"
            "2023 年方案在本窗口之前已公开，在窗口首日可见。计划编号横线格式不同，未伪造统一剪枝键。\n\n"
            f"行情：腾讯公开历史日线 {TENCENT}；搜狐历史日线 {SOHU} 交叉核对全部 20 日 OHLC、成交量及 19 日前收盘。"
            "5 月 24 日仅用来计算首日前收盘；忽略响应中的当前行情。成交量从整手换算为股，非逐笔精确股数。\n\n"
            f"日历：{CALENDAR}；6 月 10 日休市。普通主板、非 ST 假设依据当期公告证券简称及既有上市历史；"
            "窗口内两源均有正成交量，无缺日。发行人分红表显示相邻除息日为 2023-07-19、2024-08-16，"
            f"本窗口不涉及除权除息：{DIVIDENDS}。这是事后数据质量检查，分红表不进入模型研究证据。\n\n"
            "仅回放此已复核窗口；不覆盖所有公告、不证明策略有效，也非交易所授权逐笔行情。"
            "每份原始文件、下载地址、SHA256、依赖版本和规则审查保存在 data/local/raw/saic-provenance.json。"
            "原始数据仅本地使用，不随代码再分发。"
        ),
        calendar=trading_calendar(),
        companies=[{"symbol": "600104", "name": "上汽集团"}],
        announcements=docs,
        bars=bars,
    )
    manifest = {
        "imported_at": datetime.now(UTC).isoformat(),
        "case": CASE_ID,
        "snapshot_sha256": snapshot.digest,
        "artifacts": artifacts,
        "reconciliation": reconciliation,
        "tools": {
            "pypdf": version("pypdf"),
            "httpx": version("httpx"),
            "quote_adapter": "jevstock.historical direct HTTP; AKShare is not executed",
        },
        "rule_review": {
            "scope": [START.isoformat(), END.isoformat()],
            "calendar": CALENDAR,
            "suspended": "positive volume on every expected session in both sources",
            "special_treatment": "ordinary name 上汽集团 in contemporary issuer PDFs; case-only review",
            "price_limit_exception": "existing mainboard listing; full-window positive volume; no new/relisting case",
            "corporate_action": "issuer dividend table: 2023-07-19 and 2024-08-16; no intervening event in this window; close-change checks agree",
            "limitations": "manual case review, not an authoritative historical security-master feed; do not extend this range without review",
        },
        "external_rights": "public access does not grant redistribution rights; raw data remains in ignored data/local",
    }
    # Publish only after every input has passed; a failed refresh leaves the old snapshot intact.
    write_snapshot(snapshot, root / "data/local" / f"{CASE_ID}.json")
    (raw_dir / "saic-provenance.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return snapshot, manifest
