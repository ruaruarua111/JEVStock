"""Bounded public-source collection. Downloaded quotes retain unknown rule flags."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import httpx
from pydantic import Field, model_validator

from .config import ROOT
from .data import SHANGHAI, Company, MarketDataFailure, Snapshot, StrictModel
from .historical import reconcile_quotes
from .ingest import fetch_announcement
from .market_data import reconcile_sina
from .repository import Repository, atomic_json


class CollectionRequest(StrictModel):
    symbols: list[str] = Field(min_length=1, max_length=10)
    start: date
    end: date
    lookback_days: int = Field(default=400, ge=0, le=730)
    warmup_sessions: int = Field(default=21, ge=2, le=250)

    @model_validator(mode="after")
    def scope(self):
        if self.start >= self.end or (self.end - self.start).days > 365:
            raise ValueError("首版采集区间须递增，且不超过一年")
        if len(set(self.symbols)) != len(self.symbols) or any(
            not re.fullmatch(r"60[0-9]{4}", s) for s in self.symbols
        ):
            raise ValueError("请提供不重复的上海普通主板证券代码")
        if self.end > datetime.now(SHANGHAI).date():
            raise ValueError("不能下载尚未发生的历史行情")
        return self


class PublicCollector:
    def __init__(self, root: Path, client: httpx.Client | None = None):
        self.root = root
        self.spec = json.loads((ROOT / "config/acquisition.json").read_text(encoding="utf-8"))
        self.client = client or httpx.Client(
            timeout=self.spec["timeout_seconds"],
            trust_env=False,
            follow_redirects=False,
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.cninfo.com.cn/"},
        )
        self.owned_client = client is None
        self.sources = []
        self.plan_searches = []
        self.source_failures = []
        self.fallbacks = []

    def close(self):
        if self.owned_client:
            self.client.close()

    def is_plan(self, row):
        title = re.sub(r"<[^>]+>", "", row["announcementTitle"])
        return (
            bool(re.search(r"回购报告书|回购.*方案", title))
            and not re.search(r"进展|结果|完成|终止|调整|变更", title)
            and not any(re.search(p, title) for p in self.spec["excluded_title_patterns"])
        )

    def with_prior_plans(self, symbol, org, start, end, progress):
        rows = self.notices(symbol, org, start, end)
        cursor = start
        # 用户要的区间保留全部公告；向前只补方案，不导入整年的月度进展冒充所选范围。
        for days in (180, 400, 730):
            if any(self.is_plan(r) for r in rows):
                break
            earlier = end - timedelta(days=days)
            if earlier >= cursor:
                continue
            progress("plan_backfill", 0, None)
            old = self.notices(symbol, org, earlier, cursor - timedelta(days=1))
            recovered = [r for r in old if self.is_plan(r)]
            self.plan_searches.append(
                {
                    "symbol": symbol,
                    "start": str(earlier),
                    "end": str(cursor - timedelta(days=1)),
                    "recovered_plan_ids": [r["announcementId"] for r in recovered],
                }
            )
            rows.extend(recovered)
            cursor = earlier
        unique = {r["announcementId"]: r for r in rows}
        if len(unique) > self.spec["max_documents"]:
            raise ValueError("本次公告与补查方案超过下载上限，请缩小范围")
        return sorted(unique.values(), key=lambda r: (r["announcementTime"], r["announcementId"]))

    def request(self, method: str, url: str, **kwargs):
        try:
            response = self.client.request(method, url, **kwargs)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            self.source_failures.append(
                {
                    "url": url,
                    "query": kwargs.get("data") or kwargs.get("params"),
                    "error_type": type(exc).__name__,
                    "status": exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None,
                }
            )
            raise
        if response.status_code != 200 or len(response.content) > 25 * 1024 * 1024:
            raise ValueError("来源没有返回完整的大小受限内容")
        digest = sha256(response.content).hexdigest()
        folder = self.root / "data/local/raw"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{digest}.json"
        path.write_bytes(response.content)
        self.sources.append(
            {
                "url": str(response.url),
                "sha256": digest,
                "method": method,
                "query": kwargs.get("data") or kwargs.get("params"),
                "retrieved_at": datetime.now(SHANGHAI).isoformat(),
            }
        )
        return json.loads(response.text)

    def notices(self, symbol: str, org: str, start: date, end: date) -> list[dict]:
        rows, page = [], 1
        while True:
            raw = self.request(
                "POST",
                self.spec["announcement_search"],
                data={
                    "pageNum": page,
                    "pageSize": self.spec["query_page_size"],
                    "column": "sse",
                    "tabName": "fulltext",
                    "stock": f"{symbol},{org}",
                    "searchkey": "回购",
                    "seDate": f"{start}~{end}",
                    "sortName": "announcementTime",
                    "sortType": "asc",
                    "isHLtitle": "false",
                },
            )
            if not isinstance(raw, dict) or not isinstance(raw.get("announcements"), (list, type(None))):
                raise TypeError("公告目录响应格式变化")
            total = raw.get("totalAnnouncement")
            if not isinstance(total, int) or total > self.spec["max_documents"]:
                raise ValueError("公告数超过本次采集上限，请缩小区间；没有静默丢弃多余公告")
            page_rows = raw.get("announcements") or []
            rows.extend(page_rows)
            if not raw.get("hasMore"):
                break
            if not page_rows or page * self.spec["query_page_size"] >= self.spec["max_documents"]:
                raise ValueError("公告分页未取全")
            page += 1
        distinct = {r["announcementId"]: r for r in rows}
        if len(distinct) != total or any(r["secCode"] != symbol for r in rows):
            raise ValueError("公告目录条数、分页或证券代码不一致")
        return sorted(distinct.values(), key=lambda r: (r["announcementTime"], r["announcementId"]))

    def tencent(self, code: str, start: date, end: date) -> list:
        raw = self.request("GET", self.spec["tencent"], params={"param": f"{code},day,{start},{end},640,"})
        if raw.get("code") != 0:
            raise ValueError("行情源返回错误")
        return raw["data"][code]["day"]

    def sohu(self, code: str, start: date, end: date) -> list:
        raw = self.request(
            "GET",
            self.spec["sohu"],
            params={
                "code": code,
                "start": start.strftime("%Y%m%d"),
                "end": end.strftime("%Y%m%d"),
                "stat": 1,
                "order": "A",
                "period": "d",
                "rt": "json",
            },
        )
        if (
            not isinstance(raw, list)
            or len(raw) != 1
            or raw[0].get("status") != 0
            or raw[0].get("code") != code
        ):
            raise ValueError("另一行情源返回错误或证券不一致")
        return raw[0]["hq"]

    def calendar(self, start: date, end: date) -> list[date]:
        # 用两家来源的市场指数交易日期交叉核对，不用工作日猜中国休市日。
        result = set()
        cursor = start
        while cursor <= end:
            until = min(end, cursor + timedelta(days=700))
            a = self.tencent(self.spec["calendar_symbols"]["tencent"], cursor, until)
            try:
                b = self.sohu(self.spec["calendar_symbols"]["sohu"], cursor, until)
                right = {date.fromisoformat(row[0]) for row in b if str(cursor) <= row[0] <= str(until)}
            except httpx.HTTPError as exc:
                b = self.sina_fallback(self.spec["calendar_symbols"]["tencent"], cursor, until, exc)
                right = {date.fromisoformat(row["day"]) for row in b}
            left = {date.fromisoformat(row[0]) for row in a if str(cursor) <= row[0] <= str(until)}
            if not left or left != right:
                raise ValueError("两家市场指数的交易日期不一致，不能生成研究日历")
            result.update(left)
            cursor = until + timedelta(days=1)
        return sorted(result)

    def sina_fallback(self, symbol, start, end, error):
        self.fallbacks.append(
            {
                "failed_source": self.spec["sohu"],
                "error_type": type(error).__name__,
                "status": error.response.status_code if isinstance(error, httpx.HTTPStatusError) else None,
                "replacement": self.spec["sina"],
                "symbol": symbol,
                "start": str(start),
                "end": str(end),
                "volume_comparison": "Sina shares / 100 rounded half up must equal Tencent whole lots",
            }
        )
        raw = self.request(
            "GET", self.spec["sina"], params={"symbol": symbol, "scale": 240, "ma": "no", "datalen": 1023}
        )
        if (
            not isinstance(raw, list)
            or not raw
            or any(
                not isinstance(r, dict) or not {"day", "open", "high", "low", "close", "volume"} <= r.keys()
                for r in raw
            )
        ):
            raise ValueError("备用新浪日线返回格式错误，未采用单源行情")
        return [r for r in raw if str(start) <= r["day"] <= str(end)]

    def quotes(self, symbol, sessions, full_calendar, known):
        result = []
        raw_start = sessions[0] - timedelta(days=15)
        left = self.tencent(f"sh{symbol}", raw_start, sessions[-1])
        alternate = False
        try:
            right = self.sohu(f"cn_{symbol}", raw_start, sessions[-1])
        except httpx.HTTPError as exc:
            right = self.sina_fallback(f"sh{symbol}", raw_start, sessions[-1], exc)
            alternate = True
        a_rows = {r[0]: r for r in left}
        b_rows = {r["day"] if alternate else r[0]: r for r in right}
        if len(a_rows) != len(left) or len(b_rows) != len(right):
            raise ValueError("来源行情有重复交易日")
        prior = max(d for d in full_calendar if d < sessions[0])
        expected = [prior, *sessions]
        if any(str(d) not in a_rows or str(d) not in b_rows for d in expected):
            raise ValueError("所选行情或前收盘日缺失，不能猜测缺失日的市场状态")
        # 只校验实际消费的区间和前收盘日。额外下载的缓冲行不进入指标或账本。
        if alternate:
            reconciled = reconcile_sina(
                [a_rows[str(d)] for d in expected],
                [b_rows[str(d)] for d in expected],
                symbol,
                sessions,
                prior,
            )
        else:
            reconciled, _ = reconcile_quotes(
                {"code": 0, "data": {f"sh{symbol}": {"day": [a_rows[str(d)] for d in expected]}}},
                [{"status": 0, "code": f"cn_{symbol}", "hq": [b_rows[str(d)] for d in expected]}],
                symbol=symbol,
                sessions=sessions,
                previous_day=prior,
                sources=(self.spec["tencent"], self.spec["sohu"]),
            )
        for record in reconciled:
            day = date.fromisoformat(record["date"])
            audited = known.get((symbol, day))
            matched = audited and all(
                str(getattr(audited, k)) == str(record[k])
                for k in ("open", "close", "high", "low", "previous_close", "volume")
            )
            for key in ("suspended", "special_treatment", "price_limit_exception", "corporate_action"):
                record[key] = getattr(audited, key) if matched else None
            result.append(record)
        return result

    def collect(self, task: CollectionRequest, progress: Callable[[str, int, int], None]) -> Snapshot:
        history_start = task.start - timedelta(days=task.lookback_days)
        progress("security_lookup", 0, len(task.symbols))
        directory = self.request("GET", self.spec["security_lookup"])["stockList"]
        securities = {r["code"]: r for r in directory}
        if not set(task.symbols) <= securities.keys():
            raise ValueError("来源目录缺少所选证券，未用模型猜测代码")
        companies = [Company(symbol=s, name=securities[s]["zwjc"]) for s in task.symbols]
        notices = []
        for index, symbol in enumerate(task.symbols):
            progress("announcement_index", index, len(task.symbols))
            notices.extend(
                self.with_prior_plans(symbol, securities[symbol]["orgId"], history_start, task.end, progress)
            )
        if not notices:
            raise ValueError("查询范围内没有回购公告，请调整范围或上传已有资料")
        first_disclosure = min(
            datetime.fromtimestamp(r["announcementTime"] / 1000, SHANGHAI).date() for r in notices
        )
        full_calendar = self.calendar(
            min(
                first_disclosure - timedelta(days=15),
                task.start - timedelta(days=task.warmup_sessions * 3 + 20),
            ),
            min(task.end + timedelta(days=15), datetime.now(SHANGHAI).date()),
        )
        before = [d for d in full_calendar if d < task.start]
        if len(before) < task.warmup_sessions:
            raise ValueError("来源日历不足以提供请求的指标预热期")
        sessions = before[-task.warmup_sessions :] + [d for d in full_calendar if task.start <= d <= task.end]
        if len([d for d in sessions if d >= task.start]) < 2:
            raise ValueError("请求区间内不足两个实际交易日")
        documents = []
        excluded = []
        for index, row in enumerate(notices):
            progress("download_announcements", index, len(notices))
            title = re.sub(r"<[^>]+>", "", row["announcementTitle"])
            reason = next(
                (pattern for pattern in self.spec["excluded_title_patterns"] if re.search(pattern, title)),
                None,
            )
            if reason:
                # 这些标题明确属于辅助文件或激励注销，不把它们冒充本轮执行进展。
                # 原始目录仍完整落盘，排除清单也随采集记录保存。
                excluded.append({"id": row["announcementId"], "title": title, "matched_pattern": reason})
                continue
            plan = self.is_plan(row)
            role = "plan" if plan else "update"
            # 目录中的零点时间常只有日期精度，采用下一交易日可见的保守规则。
            published = datetime.fromtimestamp(row["announcementTime"] / 1000, SHANGHAI).date()
            doc = fetch_announcement(
                self.spec["pdf_base"] + row["adjunctUrl"].lstrip("/"),
                {
                    "id": row["announcementId"],
                    "symbol": row["secCode"],
                    "role": role,
                    "title": title,
                    "published_at": str(published),
                    "precision": "day",
                    "plan_keys": None,
                },
                self.root / "data/local/raw",
            )
            documents.append(doc)
        issues = [
            f"{symbol} 未找到前序回购方案（已在有界范围内补查）；现有公告保留，归属仍待核验"
            for symbol in task.symbols
            if not any(d.role == "plan" and d.symbol == symbol for d in documents)
        ]
        known = {}
        for _, existing in Repository(self.root).datasets():
            if existing.kind == "source":
                known.update({(b.symbol, b.date): b for b in existing.bars})
        bars, market_failures = [], []
        for index, symbol in enumerate(task.symbols):
            progress("reconcile_quotes", index, len(task.symbols))
            try:
                bars.extend(self.quotes(symbol, sessions, full_calendar, known))
            except (ValueError, httpx.HTTPError) as exc:
                # 公告仍可研究，但冲突行情不进入资料。界面必须显示部分完成与具体缺项。
                reason = (
                    f"行情服务 HTTP {exc.response.status_code}"
                    if isinstance(exc, httpx.HTTPStatusError)
                    else "行情服务连接超时，请稍后重试或导入 CSV"
                    if isinstance(exc, httpx.HTTPError)
                    else str(exc)
                )
                issues.append(f"{symbol} 行情未导入：{reason}；已保存公告，不可进行决策回测")
                if isinstance(exc, httpx.HTTPError):
                    market_failures.append(
                        MarketDataFailure(
                            symbol=symbol,
                            sessions=sessions,
                            kind="http" if isinstance(exc, httpx.HTTPStatusError) else "connection",
                            status=exc.response.status_code
                            if isinstance(exc, httpx.HTTPStatusError)
                            else None,
                        )
                    )
        progress("reconcile_quotes", len(task.symbols), len(task.symbols))
        snapshot = Snapshot(
            id="collected-" + sha256(f"{task.model_dump_json()}".encode()).hexdigest()[:16],
            kind="source",
            description="按选定证券与历史日期定向采集的回购资料",
            source_note="来源目录和原件已保存。日历和日线用腾讯＋搜狐核对；搜狐连接失败时尝试腾讯＋新浪，换源与单位校验记录另存。"
            "未核验的历史状态为 null，只可研究，不可交易。\n\n"
            + json.dumps(self.sources, ensure_ascii=False),
            calendar=sessions,
            disclosure_calendar=full_calendar,
            companies=companies,
            announcements=documents,
            bars=bars,
            data_issues=issues,
            market_data_failures=market_failures,
        )
        atomic_json(
            self.root / "runtime/collections" / f"{snapshot.digest}.json",
            {
                "request": task.model_dump(mode="json"),
                "sources": self.sources,
                "excluded_documents": excluded,
                "plan_backfill": self.plan_searches,
                "source_failures": self.source_failures,
                "source_fallbacks": self.fallbacks,
                "data_issues": issues,
                "market_data_failures": [f.model_dump(mode="json") for f in market_failures],
                "dataset_key": snapshot.digest,
                "unreviewed_bars": sum(b.special_treatment is None for b in snapshot.bars),
            },
        )
        return snapshot
