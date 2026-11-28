"""Application workflows shared by HTTP and CLI, independent of Streamlit."""

from __future__ import annotations

import base64
import csv
import io
import json
import time
import uuid
from dataclasses import replace
from datetime import date
from hashlib import sha256
from pathlib import Path

from .backtesting import run_backtest
from .collection import CollectionRequest, PublicCollector
from .config import MODEL_REVISION, Settings, codex_options
from .decisions import STRATEGY_VERSION, StrategyParams, decide, empty_account
from .events import FACTS_VERSION, current_event_overview, facts_from_report
from .ingest import extract_pdf
from .jobs import Jobs
from .repository import Repository
from .research import ResearchEngine, compile_task
from .trading import Ledger


class Application:
    def __init__(self, config: Settings):
        self.config = config
        self.repo = Repository(config.root, max_document_chars=config.max_document_chars)
        self.jobs = Jobs(config.runtime / "jobs")

    def close(self):
        self.jobs.close()

    def ledger(self, dataset_key: str) -> Ledger:
        return Ledger(self.config.runtime / "ledger.sqlite", self.repo.get(dataset_key))

    def import_csv(self, manifest: dict, announcements: str, bars: str) -> dict:
        docs = list(csv.DictReader(io.StringIO(announcements.lstrip("\ufeff"))))
        prices = list(csv.DictReader(io.StringIO(bars.lstrip("\ufeff"))))
        for row in docs:
            row["plan_keys"] = json.loads(row["plan_keys"]) if row.get("plan_keys") else None
        return self.repo.put(dict(manifest, announcements=docs, bars=prices))

    def import_pdfs(self, manifest: dict, files: list[dict]) -> dict:
        if not files or len(files) > 8:
            raise ValueError("一次上传 1 至 8 份公告，并提供对应元数据")
        docs = []
        for item in files:
            if not isinstance(item, dict) or not {"metadata", "data_base64"} <= item.keys():
                raise ValueError("每个 PDF 必须包含 metadata 和 data_base64")
            if not isinstance(item["metadata"], dict) or "source_url" not in item["metadata"]:
                raise ValueError("PDF 元数据缺少 source_url")
            metadata = dict(item["metadata"])
            url = metadata.pop("source_url")
            if not isinstance(item["data_base64"], str):
                raise ValueError("PDF 原件须以 Base64 字符串提供")  # noqa: TRY004 - HTTP invalid_input
            raw = base64.b64decode(item["data_base64"], validate=True)
            doc = extract_pdf(raw, metadata, url, self.config.root / "data/local/raw")
            docs.append(doc.model_dump(mode="json"))
        return self.repo.put(dict(manifest, announcements=docs))

    def merge(self, left: str, right: str) -> dict:
        from .repository import merged_market_issues

        a, b = self.repo.get(left), self.repo.get(right)
        if a.kind != b.kind:
            raise ValueError("真实资料不能与合成样本合并")

        def joined(rows, key):
            result = {}
            for item in rows:
                identity = key(item)
                if identity in result and result[identity] != item:
                    raise ValueError(f"相同主键 {identity} 的资料冲突，请核对来源后再合并")
                result[identity] = item
            return list(result.values())

        bars = joined([*a.bars, *b.bars], lambda r: (r.symbol, r.date))
        payload = a.model_dump(mode="json")
        payload.update(
            id="merged-" + uuid.uuid4().hex[:16],
            description="用户选定的资料合并版本",
            source_note=a.source_note + "\n\n" + b.source_note,
            companies=joined([*a.companies, *b.companies], lambda c: c.symbol),
            announcements=joined([*a.announcements, *b.announcements], lambda d: d.id),
            bars=bars,
            calendar=sorted(set(a.calendar) | set(b.calendar)),
            disclosure_calendar=sorted(set(a.visibility_calendar) | set(b.visibility_calendar)),
            **merged_market_issues([a, b], bars),
        )
        return self.repo.put(payload)

    def research(
        self,
        key: str,
        symbols: list[str],
        as_of: date,
        mode="full",
        progress=lambda *_, **__: None,
        request="整理所选公司的回购计划、实际进展和结果，列出公告证据",
        provider="codex",
        inference="cascade",
        route_snapshot=None,
    ) -> dict:
        snapshot = self.repo.get(key)
        progress("model_research", 0, None)
        task = compile_task(request, symbols, as_of, snapshot)
        if provider not in {"codex", "codex_deep", "deepseek", "auto"}:
            raise ValueError("未知核验服务")
        if inference not in {"cascade", "direct"}:
            raise ValueError("未知核验路径")
        if route_snapshot is not None and provider != "auto":
            raise ValueError("冻结核验池配置仅用于自动核验")
        report = ResearchEngine(replace(self.config, slow_provider=provider, inference_path=inference)).run(
            snapshot, task, mode=mode, progress=progress, route_snapshot=route_snapshot
        )
        return self._research_result(snapshot, report)

    def _research_result(self, snapshot, report):
        if report.get("snapshot", {}).get("sha256") != snapshot.digest:
            raise ValueError("研究结果与资料版本不一致")
        # 失败报告仍可恢复诊断；只有成功研究才能进入事实提取与交易决策。
        failed = report.get("status") == "failed"
        facts = [] if failed else facts_from_report(snapshot, report)
        return {
            "research_id": report["id"],
            "dataset_key": snapshot.digest,
            "as_of": report["task"]["as_of"],
            "status": report["status"],
            "facts": [f.model_dump(mode="json") for f in facts],
            "current_events": current_event_overview(facts),
            "event_facts_version": FACTS_VERSION,
            "pending": report.get("pending", []),
            "warnings": report.get("warnings", []),
            "elapsed_ms": report.get("elapsed_ms"),
            "profile": report["profile"],
            "mode": report.get("mode"),
            "model_provider": report.get("model_provider", "codex"),
            "inference_path": report.get("inference_path", "cascade"),
            "agent_route": report.get("agent_route"),
            "audit_contract_version": report.get("audit_contract_version", 1),
            "document_titles": {
                a.id: a.title
                for a in snapshot.visible_documents(
                    date.fromisoformat(report["task"]["as_of"]), report["task"]["symbols"]
                )
            },
            "error": report.get("error"),
            "model_call_count": len(report.get("model_calls", [])),
            "semantic_query_count": len(report.get("queries", [])),
            "diagnostics": {name: report.get(name, []) for name in ("queries", "model_calls", "steps")}
            if failed
            else None,
        }

    def restore_research(self, key):
        report = self.repo.read_run("runs", key)
        return self._research_result(self.repo.get(report["snapshot"]["sha256"]), report)

    def facts_at(self, snapshot, symbols, day: date, research_id: str):
        report = self.repo.read_run("runs", research_id)
        researched = date.fromisoformat(report["task"]["as_of"])
        if researched > day or not set(symbols) <= set(report["task"]["symbols"]):
            raise ValueError("研究日期或证券池不能支持本次决策")
        before = {a.id for a in snapshot.visible_documents(researched, symbols)}
        now = {a.id for a in snapshot.visible_documents(day, symbols)}
        if before != now:
            raise ValueError("该研究之后已有新可见公告，请按本次截至日重新研究")
        return [f for f in facts_from_report(snapshot, report) if f.symbol in symbols]

    def decision(
        self,
        key,
        symbols,
        day,
        params: StrategyParams,
        cash,
        research_id=None,
        account_id=None,
        use_events=True,
        ai_review="none",
        progress=lambda *_, **__: None,
    ):
        snapshot = self.repo.get(key)
        if use_events and not research_id:
            raise ValueError("事件决策需要先选择同资料与范围的已完成模型研究")
        facts = self.facts_at(snapshot, symbols, day, research_id) if use_events else []
        state = self.ledger(key).state(account_id) if account_id else empty_account(cash)
        rows = decide(snapshot, day, symbols, facts, state, params, use_events=use_events)
        if ai_review not in {"none", "deepseek"} or ai_review == "deepseek" and not use_events:
            raise ValueError("AI 入场复核需要已核验公告；纯行情方式不调用公告复核器")
        review_calls = []
        if ai_review == "deepseek":
            from .decision_review import EntryReviewer

            reviewer = EntryReviewer(self.config, progress)
            rows = reviewer(rows)
            review_calls = reviewer.calls
        return self.repo.save_run(
            "decisions",
            {
                "id": uuid.uuid4().hex,
                "dataset_key": snapshot.digest,
                "as_of": str(day),
                "symbols": symbols,
                "params": params.model_dump(),
                "cash": cash,
                "research_id": research_id,
                "account_id": account_id,
                "account_version": state.get("version"),
                "use_events": use_events,
                "decisions": rows,
                "strategy_version": STRATEGY_VERSION,
                "event_facts_version": FACTS_VERSION,
                "ai_review": ai_review,
                "ai_review_calls": review_calls,
            },
        )

    def backtest(
        self,
        key,
        symbols,
        start,
        end,
        cash,
        params,
        with_events,
        progress,
        research_from=None,
        ai_review=False,
        research_provider="codex",
        research_inference="cascade",
    ):
        started = time.perf_counter()
        snapshot = self.repo.get(key)
        key = uuid.uuid4().hex
        cache = {}
        research_ids = []
        reuse = []
        frozen = None
        sources = {}
        route_snapshot = None
        if research_provider not in {"codex", "codex_deep", "deepseek", "auto"}:
            raise ValueError("未知研究核验服务")
        if research_inference not in {"cascade", "direct"}:
            raise ValueError("未知研究核验路径")
        if research_from:
            source = self.repo.read_run("backtest-runs", research_from)
            if not with_events or source["dataset_key"] != snapshot.digest or not source.get("research_ids"):
                raise ValueError("沿用研究需要同资料版本、含真实研究记录的事件对照")
            frozen = [self.repo.read_run("runs", run_id) for run_id in source["research_ids"]]
            if any(
                r["snapshot"]["sha256"] != snapshot.digest or r["status"] not in {"completed", "partial"}
                for r in frozen
            ):
                raise ValueError("原研究有失败或资料版本不一致")
        contract = {
            "event_facts_version": FACTS_VERSION,
            "dataset_key": snapshot.digest,
            "profile": self.config.profile,
            "research_provider": research_provider,
            "research_inference": research_inference,
            "agent_pool": None,
            "fast_url": self.config.fast_url,
            "slow_url": self.config.slow_url,
            "cascade": [self.config.cascade_low, self.config.cascade_high],
            "laya_revision": MODEL_REVISION,
            "codex": codex_options(),
            "predicate_sha256": sha256(Path(__file__).with_name("research.py").read_bytes()).hexdigest(),
            "adapter_sha256": {
                name: sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                for name in ("models.py", "deepseek.py", "openai_api.py", "agent_pool.py", "server.py")
            },
        }

        def cache_key(visible):
            return (
                sha256(json.dumps(contract, sort_keys=True).encode()).hexdigest(),
                tuple(
                    (a.id, a.sha256, a.available_at(snapshot.visibility_calendar).isoformat())
                    for a in visible
                ),
            )

        def source_identity(report):
            return {
                "profile": report["profile"],
                "as_of": report["task"]["as_of"],
                "model_service": report.get("service", {}),
                "model_provider": report.get("model_provider", "codex"),
                "inference_path": report.get("inference_path", "cascade"),
                "agent_route": report.get("agent_route"),
                "audit_contract_version": report.get("audit_contract_version", 1),
                "report_sha256": sha256(json.dumps(report, sort_keys=True).encode()).hexdigest(),
            }

        def events_at(day):
            nonlocal route_snapshot
            visible = snapshot.visible_documents(day, symbols)
            if not visible:
                return []
            if frozen is not None:
                if not any(a.role == "update" for a in visible):
                    return []
                candidates = [
                    r
                    for r in frozen
                    if date.fromisoformat(r["task"]["as_of"]) <= day
                    and set(symbols) <= set(r["task"]["symbols"])
                    and {
                        a.id
                        for a in snapshot.visible_documents(date.fromisoformat(r["task"]["as_of"]), symbols)
                    }
                    == {a.id for a in visible}
                ]
                if not candidates:
                    raise ValueError(f"{day} 没有已选研究覆盖当时可见公告；请先实时研究，不能借用未来结论")
                chosen = max(candidates, key=lambda r: r["task"]["as_of"])
                run_id = chosen["id"]
                facts = self.facts_at(snapshot, symbols, day, run_id)
                reused = run_id in research_ids
                if not reused:
                    research_ids.append(run_id)
                reuse.append(
                    {"day": str(day), "research_id": run_id, "reused": reused, "source": "frozen_report"}
                )
                sources[run_id] = source_identity(chosen)
                return facts
            # 仅在可见原文集合变化时重新研究。此缓存只属于本次历史实验。
            scope = cache_key(visible)
            reused = scope in cache
            if not reused:
                result = self.research(
                    snapshot.digest,
                    symbols,
                    day,
                    progress=progress,
                    provider=research_provider,
                    inference=research_inference,
                    route_snapshot=route_snapshot,
                )
                raw = self.repo.read_run("runs", result["research_id"])
                if research_provider == "auto":
                    actual = raw.get("agent_route", {}).get("configuration")
                    if actual is None or route_snapshot is not None and actual != route_snapshot:
                        raise ValueError("回测子研究缺少冻结核验配置或配置已改变")
                    route_snapshot = actual
                    contract["agent_pool"] = actual
                    scope = cache_key(visible)
                cache[scope] = {
                    "facts": self.facts_at(snapshot, symbols, day, result["research_id"]),
                    "research_id": result["research_id"],
                }
                research_ids.append(result["research_id"])
                sources[result["research_id"]] = source_identity(raw) | {
                    "model_calls": len(raw.get("model_calls", [])),
                }
            reuse.append({"day": str(day), "research_id": cache[scope]["research_id"], "reused": reused})
            return cache[scope]["facts"]

        if ai_review and not with_events:
            raise ValueError("AI 对照需要公告事件，不能与仅行情方式一起使用")
        from .decision_review import EntryReviewer

        reviewer = EntryReviewer(self.config, progress) if ai_review else None
        result = run_backtest(
            snapshot,
            self.config.runtime / "backtests" / key,
            symbols,
            start,
            end,
            cash,
            params,
            events_at if with_events else None,
            progress,
            entry_review=reviewer,
        )
        result["research_ids"] = research_ids
        result["research_reuse"] = reuse
        result["reuse_contract"] = contract
        result["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 2)
        result["research_sources"] = sources
        result["new_model_calls"] = sum(s.get("model_calls", 0) for s in sources.values())
        if research_from:
            result["event_research"] = "frozen_reports"
            result["research_from"] = research_from
            result["new_model_calls"] = 0
            result["reuse_contract"] = {
                "dataset_key": snapshot.digest,
                "source_experiment": research_from,
                "model_versions": "recorded in research_sources; current defaults are not used",
            }
        result["ai_review"] = bool(reviewer)
        result["event_facts_version"] = FACTS_VERSION
        result["ai_review_calls"] = reviewer.calls if reviewer else []
        result["new_model_calls"] += len(result["ai_review_calls"])
        return self.repo.save_run("backtest-runs", result)

    def collect(self, request: CollectionRequest, progress):
        collector = PublicCollector(self.config.root)
        try:
            snapshot = collector.collect(request, progress)
            summary = self.repo.put(snapshot.model_dump(mode="json"))
            if summary["unreviewed_bars"]:
                summary["warnings"].append(
                    "联网日线的历史交易状态尚未全部核验，null 标记会阻断决策与回测，可补充核验后的资料"
                )
            return summary
        finally:
            collector.close()
