"""Prepare the audited 2024 second repurchase of WuXi AppTec for simulation."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from .cases import CASES, case_signal
from .data import Snapshot, write_snapshot
from .evaluation_data import read_manifest, study_folder
from .historical import fetch_artifact, reconcile_quotes
from .ingest import fetch_announcement

TENCENT = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh603259,day,2024-05-17,2024-06-07,640,"
SOHU = "https://q.stock.sohu.com/hisHq?code=cn_603259&start=20240517&end=20240607&stat=1&order=A&period=d&rt=json"
CALENDAR = "https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20231226_5733941.shtml"
DIVIDEND = "https://epaper.stcn.com/pic/202406/20/6505c19bb8662bd9d22361c21d22cae8.pdf"
FIRST_QUOTE, LAST_QUOTE = date(2024, 5, 17), date(2024, 6, 7)
DOCUMENT_IDS = {"wuxi-second-plan", "wuxi-second-progress", "wuxi-second-result"}


def build_wuxi_case(root: Path, *, refresh: bool = False) -> tuple[Snapshot, dict]:
    case = CASES["wuxi-second"]
    assert case.trade is not None
    manifest = read_manifest(root, case.study)
    raw_dir = study_folder(root, case.study) / "raw"
    documents, artifacts = [], []
    for source in manifest.documents:
        if source.id not in DOCUMENT_IDS:
            continue
        doc = fetch_announcement(
            source.url,
            source.metadata(),
            raw_dir,
            expected_pdf_sha256=source.pdf_sha256,
            refresh=refresh,
        )
        if doc.extraction != "complete" or doc.sha256 != source.text_sha256:
            raise ValueError(f"{source.id} 的正文与完整、已核验的原文不符")
        documents.append(doc)
        artifacts.append({"url": source.url, "pdf_sha256": source.pdf_sha256, "text_sha256": doc.sha256})
    if {doc.id for doc in documents} != DOCUMENT_IDS:
        raise ValueError("第二轮回购的方案、进展和结果公告必须齐全")

    tencent, tencent_artifact = fetch_artifact(root, "wuxi-probe-tencent.json", TENCENT, refresh=refresh)
    sohu, sohu_artifact = fetch_artifact(root, "wuxi-probe-sohu.json", SOHU, refresh=refresh)
    sessions = [
        day
        for offset in range(1, (LAST_QUOTE - FIRST_QUOTE).days + 1)
        if (day := FIRST_QUOTE + timedelta(days=offset)).weekday() < 5
    ]
    bars, reconciliation = reconcile_quotes(
        json.loads(tencent),
        json.loads(sohu.decode("gb18030")),
        symbol=case.symbol,
        sessions=sessions,
        previous_day=FIRST_QUOTE,
        sources=(TENCENT, SOHU),
    )
    # 前段日线用于两源对账和首日的前收盘，交易快照从完成公告可见日开始。
    trading_days = [day for day in sessions if day >= case.trade.signal_day]
    trading_bars = [row for row in bars if row["date"] >= case.trade.signal_day.isoformat()]
    snapshot = Snapshot(
        id=case.trade.snapshot_id,
        kind="source",
        description="药明康德（603259）第二轮回购方案、进展与完成公告，配合 2024-05-27 至 06-07 未复权日线。",
        source_note=(
            "完整公告来自巨潮资讯，首次可见日按下一交易日计算。早于行情窗口的公告在窗口首日可见，"
            "更早的观察日使用经过核验的公告回放日历。\n\n"
            f"行情由腾讯 {TENCENT} 与搜狐 {SOHU} 交叉核对。2024-05-24 收盘仅用作首日前收盘。"
            "全段 OHLC、成交量及前收盘校验通过。\n\n"
            f"日历见上交所 {CALENDAR}。第二轮回购注销于 05-24 完成，年度派息除权日 06-26 在窗口之后"
            f"（发行人公告 {DIVIDEND}）。窗口内两源每日均有正成交量。"
            "仅支持这段已核验的普通主板日线，来源与哈希保存在 data/local/raw/wuxi-second-provenance.json。"
        ),
        calendar=trading_days,
        companies=[company for company in manifest.companies if company.symbol == case.symbol],
        announcements=documents,
        bars=trading_bars,
    )
    case_signal(case, snapshot)
    receipt = {
        "imported_at": datetime.now(UTC).isoformat(),
        "case": snapshot.id,
        "snapshot_sha256": snapshot.digest,
        "artifacts": [*artifacts, tencent_artifact, sohu_artifact],
        "reconciliation": reconciliation | {"imported_rows": len(trading_bars)},
        "rule_review": {
            "scope": [trading_days[0].isoformat(), trading_days[-1].isoformat()],
            "calendar": CALENDAR,
            "dividend": DIVIDEND,
            "corporate_action": "2024-05-24 repurchase cancellation before window, 2024-06-26 ex-date after window",
        },
    }
    write_snapshot(snapshot, root / "data/local" / f"{snapshot.id}.json")
    (root / "data/local/raw/wuxi-second-provenance.json").write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return snapshot, receipt
