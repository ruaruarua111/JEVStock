"""Public quote formats and a dated display cache, separate from trading inputs."""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from hashlib import sha256

import httpx

from .config import ROOT
from .data import SHANGHAI
from .repository import atomic_json


def reconcile_sina(left, right, symbol, sessions, previous_day):
    expected = [previous_day, *sessions]
    if [r[0] for r in left] != list(map(str, expected)) or [r["day"] for r in right] != list(
        map(str, expected)
    ):
        raise ValueError("备用行情缺失、重复或与交易日历不一致")
    previous = Decimal(left[0][2])
    records = []
    for a, b in zip(left, right, strict=True):
        if any(
            Decimal(a[index]) != Decimal(b[field])
            for field, index in (("open", 1), ("close", 2), ("high", 3), ("low", 4))
        ):
            raise ValueError(f"{a[0]} 腾讯与备用新浪 OHLC 不一致，停止导入")
        shares, lots = Decimal(b["volume"]), Decimal(a[5])
        # 腾讯日线以整手四舍五入，新浪为股。只按该单位精度核对，不能放宽价格或整手误差。
        if (
            not shares.is_finite()
            or shares <= 0
            or shares != shares.to_integral_value()
            or (shares / 100).quantize(Decimal(1), rounding=ROUND_HALF_UP) != lots
        ):
            raise ValueError(f"{a[0]} 两源成交量或单位不一致，停止导入")
        if a[0] != str(previous_day):
            records.append(
                {
                    "symbol": symbol,
                    "date": a[0],
                    **{
                        field: f"{Decimal(a[index]):.2f}"
                        for field, index in (("open", 1), ("close", 2), ("high", 3), ("low", 4))
                    },
                    "previous_close": f"{previous:.2f}",
                    "volume": int(lots * 100),
                    "suspended": None,
                    "special_treatment": None,
                    "price_limit_exception": None,
                    "corporate_action": None,
                }
            )
        previous = Decimal(a[2])
    return records


class QuoteBoard:
    def __init__(self, root, client=None):
        self.path = root / "runtime/market-quotes.json"
        self.spec = json.loads((ROOT / "config/acquisition.json").read_text(encoding="utf-8"))
        self.client = client
        self.lock = threading.Lock()

    def get(self, refresh=False):
        with self.lock:
            cached = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else None
            if not refresh:
                return {
                    **(cached or {"quotes": [], "retrieved_at": None, "source": self.spec["spot_quotes"]}),
                    "cached": bool(cached),
                    "stale": bool(
                        cached
                        and datetime.fromisoformat(cached["retrieved_at"])
                        < datetime.now(SHANGHAI) - timedelta(minutes=2)
                    ),
                }
            if cached and datetime.fromisoformat(cached["retrieved_at"]) > datetime.now(SHANGHAI) - timedelta(
                seconds=60
            ):
                return {**cached, "cached": True, "stale": False}
            source = self.spec["spot_quotes"] + ",".join("sh" + code for code in self.spec["watchlist"])
            try:
                response = (self.client or httpx).get(
                    source, timeout=8, **({} if self.client else {"trust_env": False})
                )
                response.raise_for_status()
                if len(response.content) > 256 * 1024:
                    raise ValueError("报价响应超过上限")
                raw = response.content.decode("gb18030")
                rows = []
                for code, content in re.findall(r'v_sh(\d{6})="([^"\n]*)";', raw):
                    fields = content.split("~")
                    if code not in self.spec["watchlist"] or len(fields) < 35 or fields[2] != code:
                        raise ValueError("报价证券代码或格式不一致")
                    price, previous = Decimal(fields[3]), Decimal(fields[4])
                    if not price.is_finite() or not previous.is_finite() or min(price, previous) <= 0:
                        raise ValueError("报价价格无效")
                    quoted_at = datetime.strptime(fields[30], "%Y%m%d%H%M%S").replace(tzinfo=SHANGHAI)
                    rows.append(
                        {
                            "symbol": code,
                            "name": fields[1],
                            "price": f"{price:.2f}",
                            "previous_close": f"{previous:.2f}",
                            "change": f"{price - previous:+.2f}",
                            "change_pct": round(float((price / previous - 1) * 100), 2),
                            "quoted_at": quoted_at.isoformat(),
                        }
                    )
                if {r["symbol"] for r in rows} != set(self.spec["watchlist"]) or len(rows) != len(
                    self.spec["watchlist"]
                ):
                    raise ValueError("报价没有完整覆盖关注列表")
                data = {
                    "quotes": rows,
                    "retrieved_at": datetime.now(SHANGHAI).isoformat(),
                    "source": source,
                    "sha256": sha256(response.content).hexdigest(),
                }
                atomic_json(self.path, data)
                return {**data, "cached": False, "stale": False}
            except (httpx.HTTPError, ValueError, IndexError, InvalidOperation) as exc:
                if cached:
                    return {
                        **cached,
                        "cached": True,
                        "stale": True,
                        "error": "公开报价刷新失败，保留上次缓存；请稍后重试",
                    }
                raise ValueError("公开报价暂时无法获取；本地资料和历史研究仍可使用") from exc
