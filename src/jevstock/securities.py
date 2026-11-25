"""Small cached view of the public issuer directory; never invent company codes."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta
from pathlib import Path

import httpx

from .config import ROOT
from .data import SHANGHAI
from .repository import atomic_json


class SecurityDirectory:
    def __init__(self, root: Path, client=None):
        self.path = root / "runtime/security-directory.json"
        self.client = client
        self.lock = threading.Lock()

    def search(self, query: str):
        query = query.strip().lower()
        if not 1 <= len(query) <= 80:
            raise ValueError("请输入 1 至 80 字的公司名称或证券代码")
        with self.lock:
            cached = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else None
            fresh = cached and datetime.fromisoformat(cached["retrieved_at"]) > datetime.now(
                SHANGHAI
            ) - timedelta(days=1)
            stale = False
            if not fresh:
                spec = json.loads((ROOT / "config/acquisition.json").read_text(encoding="utf-8"))
                try:
                    response = (self.client or httpx).get(
                        spec["security_lookup"], timeout=15, **({} if self.client else {"trust_env": False})
                    )
                    response.raise_for_status()
                    rows = response.json()["stockList"]
                    if not rows or any(not isinstance(r.get("code"), str) or not r.get("zwjc") for r in rows):
                        raise ValueError("证券目录格式变化")
                    cached = {
                        "retrieved_at": datetime.now(SHANGHAI).isoformat(),
                        "source": spec["security_lookup"],
                        "rows": rows,
                    }
                    atomic_json(self.path, cached)
                except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                    if cached is None:
                        raise ValueError("证券目录暂时无法获取；请重试或直接填写已知证券代码") from exc
                    stale = True
            matches = [
                r
                for r in cached["rows"]
                if query in " ".join(str(r.get(k, "")) for k in ("code", "zwjc", "pinyin")).lower()
            ]
            matches.sort(key=lambda r: (not r["code"].startswith("60"), r["code"] != query, r["code"]))
            return {
                "items": [
                    {
                        "symbol": r["code"],
                        "name": r["zwjc"],
                        "market": "上海主板" if r["code"].startswith("60") else "其他 A 股市场",
                        "supported": r["code"].startswith("60"),
                    }
                    for r in matches[:12]
                ],
                "retrieved_at": cached["retrieved_at"],
                "stale": stale,
                "source": cached["source"],
            }
