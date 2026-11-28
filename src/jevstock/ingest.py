"""Explicit imports from official documents and AKShare's public-data wrapper."""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlparse

import httpx

from .config import ROOT
from .data import Announcement, Snapshot, write_snapshot

DOCUMENT_HOSTS = set(
    json.loads((ROOT / "config/acquisition.json").read_text(encoding="utf-8"))["document_hosts"]
)


def fetch_announcement(
    url: str,
    metadata: dict,
    raw_dir: Path,
    *,
    expected_pdf_sha256: str | None = None,
    refresh: bool = False,
) -> Announcement:
    """Download an operator-chosen public PDF. Source documents never become code."""
    parsed = urlparse(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in DOCUMENT_HOSTS
        or not parsed.path.lower().endswith(".pdf")
    ):
        raise ValueError("仅支持上交所、巨潮资讯或已核验的上汽集团官网 HTTPS PDF 原文")
    raw_dir.mkdir(parents=True, exist_ok=True)
    max_bytes = 25 * 1024 * 1024
    if expected_pdf_sha256 and not re.fullmatch(r"[0-9a-f]{64}", expected_pdf_sha256):
        raise ValueError("PDF SHA256 格式无效")
    # 清单给出原件哈希时可复用本地 PDF，读出后仍须校验内容。
    cached = raw_dir / f"{expected_pdf_sha256}.pdf" if expected_pdf_sha256 else None
    from_cache = cached is not None and cached.is_file() and not refresh
    if from_cache:
        with cached.open("rb") as file:
            raw = file.read(max_bytes + 1)
    else:
        chunks, size = [], 0
        with httpx.stream("GET", url, timeout=45, follow_redirects=False) as response:
            response.raise_for_status()
            if response.status_code != 200:
                raise ValueError("来源未返回完整 PDF")
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > max_bytes:
                    raise ValueError("PDF 超过 25 MB，未导入")
                chunks.append(chunk)
        raw = b"".join(chunks)
    if len(raw) > max_bytes:
        raise ValueError("PDF 超过 25 MB，未导入")
    if not raw.startswith(b"%PDF"):
        raise ValueError("来源未返回 PDF")
    digest = sha256(raw).hexdigest()
    if expected_pdf_sha256 and digest != expected_pdf_sha256:
        raise ValueError("公告 PDF 与已核验的 SHA256 不符")
    return extract_pdf(raw, metadata, url, raw_dir)


def extract_pdf(raw: bytes, metadata: dict, url: str, raw_dir: Path) -> Announcement:
    """上传和联网下载共用提取逻辑；来源时间由元数据提供，不从 PDF 落款猜测。"""
    if len(raw) > 25 * 1024 * 1024 or not raw.startswith(b"%PDF"):
        raise ValueError("原件不是大小受限的 PDF")
    if not isinstance(url, str) or not url.startswith("https://"):
        raise ValueError("真实公告需附 HTTPS 来源元数据")
    if not isinstance(metadata, dict):
        raise ValueError("PDF 公告元数据须为 JSON 对象")  # noqa: TRY004 - HTTP invalid_input
    generated = {"text", "source_url", "extraction"} & metadata.keys()
    if generated:
        raise ValueError(f"PDF 元数据不能包含程序生成字段：{', '.join(sorted(generated))}")
    digest = sha256(raw).hexdigest()
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(io.BytesIO(raw))
        encrypted = reader.is_encrypted
        page_count = 0 if encrypted else len(reader.pages)
        pages = [page.extract_text() or "" for page in reader.pages] if 0 < page_count <= 100 else []
    except (
        PyPdfError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        AssertionError,
        RecursionError,
    ) as exc:
        # pypdf also exposes built-in exceptions for malformed page trees and
        # content objects. Limit this translation to parsing, before validation
        # and cache writes, so storage and application errors remain visible.
        raise ValueError("PDF 无法解析，可能已损坏或下载不完整；请检查原件后重新导入") from exc
    if encrypted:
        raise ValueError("PDF 已加密，请先解密后重新导入")
    if not page_count:
        raise ValueError("PDF 没有可读取的页面，请检查原件")
    if page_count > 100:
        raise ValueError("公告超过 100 页，请人工整理研究范围")
    text = "\n".join(pages)
    extraction = "complete" if all(page.strip() for page in pages) else "partial"
    if not text.strip():
        extraction = "failed"
    document = Announcement(**metadata, text=text, source_url=url, extraction=extraction)
    # Invalid files and metadata must not leave an apparently accepted cached original.
    raw_dir.mkdir(parents=True, exist_ok=True)
    if not (raw_dir / f"{digest}.pdf").exists():
        (raw_dir / f"{digest}.pdf").write_bytes(raw)
    (raw_dir / f"{digest}.source.json").write_text(
        json.dumps(
            {
                "url": url,
                "pdf_sha256": digest,
                "pages": len(pages),
                "text_sha256": sha256(text.encode()).hexdigest(),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return document


def import_csv(manifest: Path, announcements_csv: Path, bars_csv: Path, output: Path):
    """Manifest supplies the audited calendar and company universe, CSV the rows."""
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    with announcements_csv.open(encoding="utf-8-sig", newline="") as file:
        docs = list(csv.DictReader(file))
    for row in docs:
        row["plan_keys"] = json.loads(row["plan_keys"]) if row.get("plan_keys") else None
    with bars_csv.open(encoding="utf-8-sig", newline="") as file:
        bars = list(csv.DictReader(file))
    payload.update(announcements=docs, bars=bars)
    snapshot = Snapshot.model_validate(payload)
    write_snapshot(snapshot, output)
    return snapshot


def fetch_akshare_bars(symbol: str, start: date, end: date, output: Path):
    """Stage unadjusted quotes for review; never silently assume corporate-action rules."""
    import akshare as ak

    if not (symbol.isdecimal() and len(symbol) == 6 and symbol.startswith("60")):
        raise ValueError("此原型仅支持沪市主板代码")
    frame = ak.stock_zh_a_hist(
        symbol=symbol,
        period="daily",
        start_date=(start - timedelta(days=60)).strftime("%Y%m%d"),
        end_date=end.strftime("%Y%m%d"),
        adjust="",
    )
    if frame.empty:
        raise ValueError("行情源未返回数据")
    rows, previous = [], None
    for record in frame.sort_values("日期").to_dict("records"):
        on = date.fromisoformat(str(record["日期"]))
        if start <= on <= end:
            if previous is None:
                raise ValueError("无法确定未复权前收盘价")
            rows.append(
                {
                    "symbol": symbol,
                    "date": on.isoformat(),
                    **{
                        key: f"{float(record[source]):.2f}"
                        for key, source in [
                            ("open", "开盘"),
                            ("high", "最高"),
                            ("low", "最低"),
                            ("close", "收盘"),
                        ]
                    },
                    "previous_close": f"{previous:.2f}",
                    "volume": int(record["成交量"]) * 100,
                    "suspended": False,
                    "special_treatment": True,
                    "price_limit_exception": True,
                    "corporate_action": True,
                }
            )
        previous = float(record["收盘"])
    if not rows:
        raise ValueError("日期范围内无交易数据")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(
            {
                "source": "AKShare stock_zh_a_hist / Eastmoney, unadjusted",
                "status": "requires_rule_review",
                "note": "ST、上市涨跌幅例外及公司行动标记默认全部阻断。核验后修改；另需官方交易日历。",
                "bars": rows,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return len(rows)
