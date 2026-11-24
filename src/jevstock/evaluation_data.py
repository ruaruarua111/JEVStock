"""A frozen, source-backed set of repurchase announcement pairs for evaluation."""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from pydantic import Field, model_validator

from .config import ROOT, Settings
from .data import Company, Snapshot, StrictModel, load_snapshot, write_snapshot
from .ingest import fetch_announcement


def study_catalog(root: Path) -> dict[str, dict]:
    result = {}
    for path in sorted((root / "data/evaluation").glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and {"documents", "cutoffs", "companies"} <= raw.keys():
            result[raw["id"]] = raw
    return result


STUDY_ID = json.loads((ROOT / "data/presets/cases.json").read_text(encoding="utf-8"))["default_study"]
STUDY_DESCRIPTIONS = {key: value.get("description", key) for key, value in study_catalog(ROOT).items()}


class ReviewedDocument(StrictModel):
    id: str
    symbol: str
    role: Literal["plan", "update"]
    published_at: date
    title: str
    url: str
    pdf_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    text_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    key: str | None = None
    key_evidence: str = ""

    def metadata(self) -> dict:
        return self.model_dump(mode="json", include={"id", "symbol", "role", "published_at", "title"}) | {
            "precision": "day",
            "plan_keys": [self.key] if self.key else None,
            "key_evidence": self.key_evidence,
        }


class ReviewedPair(StrictModel):
    plan_id: str
    update_id: str
    reason: str = Field(min_length=1)


class EvaluationManifest(StrictModel):
    id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,99}$")
    description: str = ""
    display_name: str = ""
    display_name_en: str = ""
    purpose: str = ""
    purpose_en: str = ""
    case_slug: str = ""
    calendar_source: str
    calendar_start: date
    closed_weekdays: list[date]
    cutoffs: list[date] = Field(min_length=1)
    companies: list[Company] = Field(min_length=1)
    documents: list[ReviewedDocument] = Field(min_length=3)
    references: list[ReviewedPair]

    def calendar(self) -> list[date]:
        closed = set(self.closed_weekdays)
        return [
            on
            for offset in range((self.cutoffs[-1] - self.calendar_start).days + 1)
            if (on := self.calendar_start + timedelta(days=offset)).weekday() < 5 and on not in closed
        ]

    @model_validator(mode="after")
    def reference_scope(self):
        if self.cutoffs != sorted(set(self.cutoffs)) or not set(self.cutoffs) <= set(self.calendar()):
            raise ValueError("评测截止日须为核验窗口内的交易日，且递增不重复")
        companies = {company.symbol for company in self.companies}
        docs = {doc.id: doc for doc in self.documents}
        if len(docs) != len(self.documents) or any(doc.symbol not in companies for doc in self.documents):
            raise ValueError("评测公告必须有唯一 ID 与登记证券")
        # 一份更新只登记一个正确方案，同一方案可以对应多份更新。
        updates = {doc.id for doc in self.documents if doc.role == "update"}
        if {ref.update_id for ref in self.references} != updates or len(self.references) != len(updates):
            raise ValueError("每份更新公告需要一条原文支持的正确配对")
        for ref in self.references:
            plan, update = docs.get(ref.plan_id), docs[ref.update_id]
            if (
                plan is None
                or plan.role != "plan"
                or plan.symbol != update.symbol
                or plan.published_at > update.published_at
                or not ref.reason.strip()
            ):
                raise ValueError(f"{ref.update_id} 的正确配对与公告来源、时间或依据不符")
        return self


def study_folder(root: Path, study_id: str = STUDY_ID) -> Path:
    return root / "data" / "local" / "evaluation" / study_id


def read_manifest(root: Path, study_id: str = STUDY_ID) -> EvaluationManifest:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,99}", study_id):
        raise ValueError("评测清单编号无效")
    path = root / "data" / "evaluation" / f"{study_id}.json"
    manifest = EvaluationManifest.model_validate_json(path.read_bytes())
    if manifest.id != study_id:
        raise ValueError("评测清单编号与文件名不一致")
    return manifest


def load_study(root: Path, study_id: str = STUDY_ID) -> tuple[EvaluationManifest, Snapshot]:
    manifest = read_manifest(root, study_id)
    snapshot = load_snapshot(study_folder(root, study_id) / "snapshot.json")
    # 本地快照可能来自较早的导入，先与当前清单核对公告和交易日历。
    docs = {doc.id: doc for doc in snapshot.announcements}
    if (
        snapshot.id != manifest.id
        or snapshot.kind != "source"
        or snapshot.bars
        or snapshot.companies != manifest.companies
        or snapshot.calendar != manifest.calendar()
        or list(docs) != [source.id for source in manifest.documents]
    ):
        raise ValueError("本机评测快照和审定清单不同，请重新准备数据")
    for source in manifest.documents:
        doc = docs[source.id]
        expected = source.metadata() | {
            "source_url": source.url,
            "sha256": source.text_sha256,
            "extraction": "complete",
        }
        if doc.model_dump(include=set(expected)) != expected:
            raise ValueError(f"公告 {source.id} 与审定清单不同，请重新准备数据")
    return manifest, snapshot


def build_labels(manifest: EvaluationManifest, snapshot: Snapshot, as_of: date) -> dict:
    if as_of not in manifest.cutoffs:
        raise ValueError("请选择已经登记的评测截至日")
    docs = snapshot.visible_documents(as_of, [company.symbol for company in manifest.companies])
    plans = [doc for doc in docs if doc.role == "plan"]
    updates = [doc for doc in docs if doc.role == "update"]
    references = {pair.update_id: pair for pair in manifest.references}
    plan_ids = {doc.id for doc in plans}
    if any(references[update.id].plan_id not in plan_ids for update in updates):
        raise ValueError("存在已可见的更新公告，其标注方案在截至日仍不可见")
    # 每个截止日重新展开正例和负例，尚未可见的公告不进入评测。
    rows = []
    for plan in plans:
        for update in updates:
            ref = references[update.id]
            truth = plan.id == ref.plan_id
            reason = ref.reason
            if plan.symbol != update.symbol:
                reason = f"公告发行人不同（{plan.symbol} 与 {update.symbol}）。"
            elif not truth:
                reason = f"更新公告对应同公司另一份方案 {ref.plan_id}。{ref.reason}"
            rows.append({"plan_id": plan.id, "update_id": update.id, "truth": truth, "reason": reason})
    return {
        "snapshot_sha256": snapshot.digest,
        "as_of": as_of.isoformat(),
        "annotation_basis": "选定公告正文中的回购方案引用、披露日期及审议与实施内容",
        "labels": rows,
    }


def prepare_study(root: Path, *, study_id: str = STUDY_ID, refresh: bool = False) -> dict:
    manifest = read_manifest(root, study_id)
    folder = study_folder(root, study_id)
    docs = []
    for source in manifest.documents:
        doc = fetch_announcement(
            source.url,
            source.metadata(),
            folder / "raw",
            expected_pdf_sha256=source.pdf_sha256,
            refresh=refresh,
        )
        if doc.extraction != "complete" or doc.sha256 != source.text_sha256:
            raise ValueError(f"公告 {source.id} 的正文提取与审定版本不同，请用 pypdf 6.1.3 复核")
        if study_id == STUDY_ID and not 0 < len(doc.text.strip()) <= Settings().max_document_chars:
            raise ValueError(f"公告 {source.id} 超出当前研究正文预算")
        docs.append(doc)
    snapshot = Snapshot(
        id=manifest.id,
        kind="source",
        description=STUDY_DESCRIPTIONS[study_id],
        source_note=f"原文按清单校验，交易日历依据 {manifest.calendar_source}。快照只包含公告。",
        calendar=manifest.calendar(),
        companies=manifest.companies,
        announcements=docs,
        bars=[],
    )
    labels = {day.isoformat(): build_labels(manifest, snapshot, day) for day in manifest.cutoffs}
    folder.mkdir(parents=True, exist_ok=True)
    for day, report in labels.items():
        target = folder / f"labels-{day}.json"
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, suffix=".tmp", delete=False) as file:
            temporary = Path(file.name)
            file.write(json.dumps(report, ensure_ascii=False, indent=2))
        try:
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    write_snapshot(snapshot, folder / "snapshot.json")
    return {
        "snapshot": str((folder / "snapshot.json").relative_to(root)),
        "snapshot_sha256": snapshot.digest,
        "documents": len(snapshot.announcements),
        "companies": len(snapshot.companies),
        "cutoffs": {
            day: {
                "pairs": len(report["labels"]),
                "positives": sum(row["truth"] for row in report["labels"]),
            }
            for day, report in labels.items()
        },
    }
