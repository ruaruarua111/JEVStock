"""Integer-fen, transactional, close-to-next-open paper exchange. No broker API."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path

from .config import ROOT
from .data import Snapshot

_RULE_SPEC = json.loads((ROOT / "config/market-rules.json").read_text(encoding="utf-8"))
_RULE_VERSIONS = _RULE_SPEC["versions"]
RULES = next(
    row["rules"] for row in _RULE_VERSIONS if row["rules"]["version"] == _RULE_SPEC["default_version"]
)
RULES_VERSION = RULES["version"]
HISTORICAL_RULES = next(row["rules"] for row in _RULE_VERSIONS if row.get("valid_to"))


class TradingError(ValueError):
    pass


def rules_for_day(on: date) -> dict:
    for item in _RULE_VERSIONS:
        if date.fromisoformat(item["valid_from"]) <= on and (
            not item.get("valid_to") or on <= date.fromisoformat(item["valid_to"])
        ):
            return item["rules"]
    raise TradingError("该日期尚无已核验规则，请检查 config/market-rules.json 的适用区间")


def price_band(reference: int, rules: dict) -> tuple[int, int]:
    change = Decimal(rules["limit"].removesuffix("%")) / 100
    return rounded(Decimal(reference) * (1 - change)), rounded(Decimal(reference) * (1 + change))


def fen(value: str | float) -> int:
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount <= 0 or amount != amount.quantize(Decimal(".01")):
            raise TradingError("价格必须为正数且精确到分")
        return int(amount * 100)
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise TradingError("价格格式无效") from exc


def rounded(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def fees(notional: int, side: str, rules: dict | None = None) -> dict[str, int]:
    rules = rules or RULES
    return {
        "commission": max(
            rules["commission_min_fen"], rounded(Decimal(notional) * Decimal(rules["commission_rate"]))
        ),
        "stamp": rounded(Decimal(notional) * Decimal(rules["sell_stamp_rate"])) if side == "sell" else 0,
        "transfer": rounded(Decimal(notional) * Decimal(rules["transfer_rate"])),
    }


def require_known_market_state(bar):
    if any(
        getattr(bar, key) is None
        for key in ("suspended", "special_treatment", "price_limit_exception", "corporate_action")
    ):
        raise TradingError("历史市场状态尚未核验，未知标记不能默认按普通主板交易")


def supported(bar):
    require_known_market_state(bar)
    if bar.special_treatment or bar.price_limit_exception or bar.corporate_action:
        raise TradingError("该交易日涉及 ST、涨跌幅例外或公司行动，超出当前模拟规则")


def order_prices(snapshot: Snapshot, symbol: str, on: date):
    """委托前只读当前收盘；界面参考价与真正下单共用同一价格范围。"""
    if on == snapshot.calendar[-1]:
        raise TradingError("快照内已无下一交易日")
    bar = snapshot.bar(symbol, on)
    if not bar:
        raise TradingError("当前日无行情，无法检查委托")
    supported(bar)
    if bar.suspended or not bar.volume:
        raise TradingError("停牌日不接受委托")
    rules = rules_for_day(on)
    return rules, price_band(fen(bar.close), rules)


class Ledger:
    def __init__(self, path: str | Path, snapshot: Snapshot):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.snapshot = snapshot
        with self.connection() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS accounts (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, day TEXT NOT NULL,
                    cash INTEGER NOT NULL CHECK(cash>=0), initial_cash INTEGER NOT NULL,
                    realized INTEGER NOT NULL DEFAULT 0, snapshot_hash TEXT NOT NULL, rules TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS orders (
                    id TEXT PRIMARY KEY, account TEXT NOT NULL, request_key TEXT NOT NULL, payload TEXT NOT NULL,
                    symbol TEXT NOT NULL, side TEXT NOT NULL, qty INTEGER NOT NULL, limit_price INTEGER NOT NULL,
                    submitted_on TEXT NOT NULL, state TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
                    frozen_cash INTEGER NOT NULL DEFAULT 0, filled_on TEXT, fill_price INTEGER, fee_json TEXT,
                    UNIQUE(account,request_key));
                CREATE TABLE IF NOT EXISTS lots (
                    id INTEGER PRIMARY KEY, account TEXT NOT NULL, symbol TEXT NOT NULL, bought_on TEXT NOT NULL,
                    qty INTEGER NOT NULL CHECK(qty>=0), cost INTEGER NOT NULL CHECK(cost>=0));
                CREATE TABLE IF NOT EXISTS cash_events (
                    id INTEGER PRIMARY KEY, account TEXT NOT NULL, day TEXT NOT NULL, order_id TEXT,
                    kind TEXT NOT NULL, delta INTEGER NOT NULL, balance INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS equity (
                    account TEXT NOT NULL, day TEXT NOT NULL, cash INTEGER NOT NULL,
                    market_value INTEGER NOT NULL, total INTEGER NOT NULL, PRIMARY KEY(account, day));
                CREATE TABLE IF NOT EXISTS actions (
                    account TEXT NOT NULL, request_key TEXT NOT NULL, kind TEXT NOT NULL, result TEXT NOT NULL,
                    PRIMARY KEY(account, request_key));
            """)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(orders)")}
            if "research_json" not in columns:
                conn.execute("ALTER TABLE orders ADD COLUMN research_json TEXT")

    @contextmanager
    def connection(self):
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _account(self, conn, account):
        row = conn.execute("SELECT * FROM accounts WHERE id=?", [account]).fetchone()
        if not row:
            raise TradingError("账户不存在")
        if row["snapshot_hash"] != self.snapshot.digest:
            raise TradingError("账户绑定的数据快照已改变，请为新快照创建账户")
        if row["rules"] != json.dumps(rules_for_day(date.fromisoformat(row["day"])), sort_keys=True):
            raise TradingError("账户规则版本不匹配")
        return row

    def _version(self, conn, account) -> str:
        # 在同一事务中读取，HTTP 客户端据此拒绝过期页面对新账户状态的操作。
        raw = [
            tuple(conn.execute("SELECT * FROM accounts WHERE id=?", [account]).fetchone()),
            [
                tuple(r)
                for r in conn.execute(
                    "SELECT id,state,qty,frozen_cash,filled_on FROM orders WHERE account=? ORDER BY id",
                    [account],
                )
            ],
            [
                tuple(r)
                for r in conn.execute(
                    "SELECT symbol,qty,cost,bought_on FROM lots WHERE account=? ORDER BY id", [account]
                )
            ],
        ]
        return sha256(json.dumps(raw).encode()).hexdigest()

    def _expect(self, conn, account, expected_day=None, expected_version=None):
        row = self._account(conn, account)
        if (expected_day and row["day"] != expected_day) or (
            expected_version and self._version(conn, account) != expected_version
        ):
            raise TradingError("账户状态已变化，请刷新后再操作")

    def create_account(self, name: str, on: date, cash: str = "100000.00") -> str:
        if on not in self.snapshot.calendar:
            raise TradingError("起始日必须在快照交易日历内")
        rules = rules_for_day(on)
        account = uuid.uuid4().hex
        amount = fen(cash)
        if not name.strip() or len(name) > 100 or amount > 10**12:
            raise TradingError("账户名称或初始资金无效")
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO accounts VALUES (?,?,?,?,?,0,?,?)",
                [
                    account,
                    name,
                    on.isoformat(),
                    amount,
                    amount,
                    self.snapshot.digest,
                    json.dumps(rules, sort_keys=True),
                ],
            )
            conn.execute(
                "INSERT INTO cash_events(account,day,kind,delta,balance) VALUES (?,?,?,?,?)",
                [account, on.isoformat(), "initial", amount, amount],
            )
            self._mark(conn, account, on)
        return account

    def accounts(self):
        with self.connection() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    "SELECT id,name,day FROM accounts WHERE snapshot_hash=? ORDER BY rowid",
                    [self.snapshot.digest],
                )
            ]

    def _available(self, conn, account, symbol, day):
        settled = conn.execute(
            "SELECT COALESCE(SUM(qty),0) FROM lots WHERE account=? AND symbol=? AND bought_on<?",
            [account, symbol, day],
        ).fetchone()[0]
        reserved = conn.execute(
            "SELECT COALESCE(SUM(qty),0) FROM orders WHERE account=? AND symbol=? AND side='sell' AND state='open'",
            [account, symbol],
        ).fetchone()[0]
        return settled - reserved

    def submit(
        self,
        account: str,
        symbol: str,
        side: str,
        qty: int,
        limit: str,
        request_key: str,
        research: dict | None = None,
        *,
        expected_day: str | None = None,
        expected_version: str | None = None,
    ) -> dict:
        if not request_key or len(request_key) > 150:
            raise TradingError("订单必须有有效的幂等键")
        limit_price = fen(limit)
        provenance = json.dumps(research, ensure_ascii=False, sort_keys=True) if research else None
        payload = json.dumps(
            [symbol, side, qty, limit_price] + ([provenance] if research else []), ensure_ascii=False
        )
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            a = self._account(conn, account)
            if research:
                try:
                    research_day = date.fromisoformat(research["as_of"])
                    valid = (
                        research_day.isoformat() <= a["day"]
                        and research["snapshot_sha256"] == self.snapshot.digest
                        and isinstance(research["run_id"], str)
                        and len(research["run_id"]) == 32
                    )
                except (KeyError, TypeError, ValueError):
                    valid = False
                if not valid:
                    raise TradingError("研究来源无效、快照不一致或晚于账户时间")
            old = conn.execute(
                "SELECT * FROM orders WHERE account=? AND request_key=?", [account, request_key]
            ).fetchone()
            if old:
                if old["payload"] != payload:
                    raise TradingError("同一幂等键不能用于不同订单")
                return dict(old)
            self._expect(conn, account, expected_day, expected_version)
            if side not in ("buy", "sell") or type(qty) is not int or qty <= 0 or qty > 10000000:
                raise TradingError("方向或数量无效")
            if symbol not in {c.symbol for c in self.snapshot.companies}:
                raise TradingError("证券不在该快照中")
            rules, (lower, upper) = order_prices(self.snapshot, symbol, date.fromisoformat(a["day"]))
            if not lower <= limit_price <= upper:
                raise TradingError(
                    f"委托价超出范围：请填 {Decimal(lower) / 100:.2f} 至 {Decimal(upper) / 100:.2f} 元（参考当前收盘价）"
                )
            frozen = 0
            if side == "buy":
                if qty % rules["lot"]:
                    raise TradingError(f"买入数量必须为 {rules['lot']} 股的整数倍")
                frozen = qty * limit_price + sum(fees(qty * limit_price, side, rules).values())
                reserved = conn.execute(
                    "SELECT COALESCE(SUM(frozen_cash),0) FROM orders WHERE account=? AND state='open'",
                    [account],
                ).fetchone()[0]
                if frozen > a["cash"] - reserved:
                    raise TradingError("可用现金不足（包含手续费和已冻结资金）")
            else:
                available = self._available(conn, account, symbol, a["day"])
                if qty > available:
                    raise TradingError("可卖持仓不足，检查 T+1 和已冻结数量")
                if qty % rules["lot"] and qty != available:
                    raise TradingError("不足一手的余股必须一次卖出")
                # Prevent an extremely small sell from overdrawing cash through the minimum fee.
                if qty * limit_price < sum(fees(qty * limit_price, side, rules).values()):
                    raise TradingError("卖出金额不足以覆盖手续费")
            oid = uuid.uuid4().hex
            conn.execute(
                "INSERT INTO orders(id,account,request_key,payload,symbol,side,qty,limit_price,submitted_on,state,frozen_cash,research_json) VALUES (?,?,?,?,?,?,?,?,?,'open',?,?)",
                [
                    oid,
                    account,
                    request_key,
                    payload,
                    symbol,
                    side,
                    qty,
                    limit_price,
                    a["day"],
                    frozen,
                    provenance,
                ],
            )
            return dict(conn.execute("SELECT * FROM orders WHERE id=?", [oid]).fetchone())

    def quote(self, account: str, symbol: str) -> dict:
        state = self.state(account)
        on = date.fromisoformat(state["day"])
        company = next((c for c in self.snapshot.companies if c.symbol == symbol), None)
        if company is None:
            raise TradingError("证券不在该快照中")
        bar = self.snapshot.bar(symbol, on)
        result = {
            "symbol": symbol,
            "name": company.name,
            "day": state["day"],
            "account_version": state["version"],
            "close_fen": fen(bar.close) if bar else None,
            "next_session": next((str(d) for d in self.snapshot.calendar if d > on), None),
            "available_cash_fen": state["available_cash"],
            "sellable_shares": next((p["available"] for p in state["positions"] if p["symbol"] == symbol), 0),
            "lower_fen": None,
            "upper_fen": None,
            "can_submit": False,
        }
        try:
            rules, (lower, upper) = order_prices(self.snapshot, symbol, on)
            result.update(lower_fen=lower, upper_fen=upper, lot=rules["lot"], can_submit=True)
        except TradingError as exc:
            result["reason"] = str(exc)
        return result

    def cancel(self, account: str, order_id: str, *, expected_day=None, expected_version=None):
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._account(conn, account)
            row = conn.execute(
                "SELECT state FROM orders WHERE id=? AND account=?", [order_id, account]
            ).fetchone()
            if not row:
                raise TradingError("订单不存在")
            if row[0] == "cancelled":
                return
            if row[0] != "open":
                raise TradingError("只能撤销未撮合订单")
            self._expect(conn, account, expected_day, expected_version)
            conn.execute(
                "UPDATE orders SET state='cancelled', reason='用户撤单', frozen_cash=0 WHERE id=?", [order_id]
            )

    def advance(self, account: str, request_key: str, *, expected_day=None, expected_version=None) -> dict:
        if not request_key or len(request_key) > 150:
            raise TradingError("推进交易日必须有幂等键")
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            a = self._account(conn, account)
            previous = conn.execute(
                "SELECT result FROM actions WHERE account=? AND request_key=?", [account, request_key]
            ).fetchone()
            if previous:
                return json.loads(previous[0])
            self._expect(conn, account, expected_day, expected_version)
            on = next((d for d in self.snapshot.calendar if d.isoformat() > a["day"]), None)
            if not on:
                raise TradingError("已经到达快照末日")
            if json.dumps(rules_for_day(on), sort_keys=True) != a["rules"]:
                raise TradingError("不能跨越账户规则版本的适用范围；需要为新规则创建账户")
            orders = conn.execute(
                "SELECT * FROM orders WHERE account=? AND state='open' ORDER BY rowid", [account]
            ).fetchall()
            results = []
            for order in orders:
                result = self._fill(conn, order, on)
                results.append(result)
            conn.execute("UPDATE accounts SET day=? WHERE id=?", [on.isoformat(), account])
            self._mark(conn, account, on)  # A missing valuation rolls back ALL fills and the clock.
            result = {"date": on.isoformat(), "orders": results}
            conn.execute(
                "INSERT INTO actions VALUES (?,?,?,?)",
                [account, request_key, "advance", json.dumps(result, ensure_ascii=False)],
            )
            return result

    def _fill(self, conn, order, on):
        bar = self.snapshot.bar(order["symbol"], on)
        if bar is not None:
            # 清仓后没有持仓估值检查；成交前必须独立核验未知状态，并回滚整次推进。
            require_known_market_state(bar)
        side, qty = order["side"], order["qty"]
        reason = None
        if bar is None:
            reason = "次日行情缺失，委托拒绝"
        elif bar.suspended or not bar.volume:
            reason = "次日停牌或无成交"
        elif bar.special_treatment or bar.price_limit_exception or bar.corporate_action:
            reason = "次日市场规则超出支持范围"
        else:
            rules = rules_for_day(on)
            lower, upper = price_band(fen(bar.previous_close), rules)
            raw = fen(bar.open)
            slip = Decimal(str(rules["slippage_bps"])) / 10000
            price = rounded(Decimal(raw) * (1 + slip if side == "buy" else 1 - slip))
            if not lower <= raw <= upper:
                reason = "行情开盘价不符合已选涨跌幅规则"
            elif (side == "buy" and raw >= upper) or (side == "sell" and raw <= lower):
                reason = "保守假设：涨停不开买、跌停不开卖"
            elif not lower <= price <= upper:
                reason = "滑点后超出涨跌幅范围"
            elif (side == "buy" and price > order["limit_price"]) or (
                side == "sell" and price < order["limit_price"]
            ):
                reason = "开盘成交价未满足限价，日内不追价"
        if reason:
            conn.execute(
                "UPDATE orders SET state='expired',reason=?,frozen_cash=0 WHERE id=?", [reason, order["id"]]
            )
            return {"id": order["id"], "state": "expired", "reason": reason}
        charges = fees(price * qty, side, rules_for_day(on))
        cost = price * qty + sum(charges.values())
        cash = conn.execute("SELECT cash FROM accounts WHERE id=?", [order["account"]]).fetchone()[0]
        if side == "buy":
            if cost > order["frozen_cash"] or cost > cash:
                raise TradingError("冻结资金不变量失效，撮合回滚")
            delta = -cost
            conn.execute(
                "INSERT INTO lots(account,symbol,bought_on,qty,cost) VALUES (?,?,?,?,?)",
                [order["account"], order["symbol"], on.isoformat(), qty, cost],
            )
        else:
            lots = conn.execute(
                "SELECT * FROM lots WHERE account=? AND symbol=? AND bought_on<? AND qty>0 ORDER BY bought_on,id",
                [order["account"], order["symbol"], on.isoformat()],
            ).fetchall()
            remaining, basis = qty, 0
            for lot in lots:
                take = min(remaining, lot["qty"])
                part = (
                    lot["cost"] if take == lot["qty"] else rounded(Decimal(lot["cost"]) * take / lot["qty"])
                )
                conn.execute("UPDATE lots SET qty=qty-?,cost=cost-? WHERE id=?", [take, part, lot["id"]])
                basis += part
                remaining -= take
                if not remaining:
                    break
            if remaining:
                raise TradingError("交收持仓不足，撮合回滚")
            delta = price * qty - sum(charges.values())
            conn.execute(
                "UPDATE accounts SET realized=realized+? WHERE id=?", [delta - basis, order["account"]]
            )
        conn.execute("UPDATE accounts SET cash=cash+? WHERE id=?", [delta, order["account"]])
        conn.execute(
            "INSERT INTO cash_events(account,day,order_id,kind,delta,balance) VALUES (?,?,?,?,?,?)",
            [order["account"], on.isoformat(), order["id"], side, delta, cash + delta],
        )
        conn.execute(
            "UPDATE orders SET state='filled',frozen_cash=0,filled_on=?,fill_price=?,fee_json=? WHERE id=?",
            [on.isoformat(), price, json.dumps(charges), order["id"]],
        )
        return {"id": order["id"], "state": "filled", "price_fen": price, "fees_fen": charges}

    def _mark(self, conn, account, on):
        a = self._account(conn, account)
        holdings = conn.execute(
            "SELECT symbol,SUM(qty) AS qty FROM lots WHERE account=? GROUP BY symbol HAVING SUM(qty)>0",
            [account],
        ).fetchall()
        value = 0
        for holding in holdings:
            bar = self.snapshot.bar(holding["symbol"], on)
            if not bar:
                raise TradingError("持仓缺少当日估值行情，推进已回滚")
            supported(bar)
            value += holding["qty"] * fen(bar.close)
        conn.execute(
            "INSERT INTO equity VALUES (?,?,?,?,?) ON CONFLICT(account,day) DO UPDATE SET cash=excluded.cash,market_value=excluded.market_value,total=excluded.total",
            [account, on.isoformat(), a["cash"], value, a["cash"] + value],
        )

    def state(self, account: str) -> dict:
        with self.connection() as conn:
            # 合在一个读事务里，防止并行推进时把旧的交易日和新的撮合回执混在一起。
            conn.execute("BEGIN")
            a = dict(self._account(conn, account))
            a["version"] = self._version(conn, account)
            last_advance = conn.execute(
                "SELECT result FROM actions WHERE account=? AND kind='advance' ORDER BY rowid DESC LIMIT 1",
                [account],
            ).fetchone()
            a["last_advance"] = json.loads(last_advance["result"]) if last_advance else None
            a["orders"] = [
                dict(r)
                for r in conn.execute("SELECT * FROM orders WHERE account=? ORDER BY rowid DESC", [account])
            ]
            a["frozen_cash"] = sum(o["frozen_cash"] for o in a["orders"] if o["state"] == "open")
            a["available_cash"] = a["cash"] - a["frozen_cash"]
            a["positions"] = []
            for row in conn.execute(
                "SELECT symbol,SUM(qty) AS qty,SUM(cost) AS cost FROM lots WHERE account=? GROUP BY symbol HAVING SUM(qty)>0",
                [account],
            ):
                pos = dict(row)
                pos["available"] = self._available(conn, account, row["symbol"], a["day"])
                pos["frozen_qty"] = sum(
                    o["qty"]
                    for o in a["orders"]
                    if o["symbol"] == row["symbol"] and o["side"] == "sell" and o["state"] == "open"
                )
                pos["market_value"] = row["qty"] * fen(
                    self.snapshot.bar(row["symbol"], date.fromisoformat(a["day"])).close
                )
                pos["unrealized"] = pos["market_value"] - pos["cost"]
                a["positions"].append(pos)
            a["equity_history"] = [
                dict(r) for r in conn.execute("SELECT * FROM equity WHERE account=? ORDER BY day", [account])
            ]
            a["equity"] = a["cash"] + sum(p["market_value"] for p in a["positions"])
            peak, drawdown = a["initial_cash"], 0.0
            for row in a["equity_history"]:
                peak = max(peak, row["total"])
                drawdown = max(drawdown, 1 - row["total"] / peak)
            a["max_drawdown"] = drawdown
            a["cash_events"] = [
                dict(r)
                for r in conn.execute("SELECT * FROM cash_events WHERE account=? ORDER BY id", [account])
            ]
            if a["cash"] != sum(r["delta"] for r in a["cash_events"]):
                raise TradingError("现金账本不平衡")
            return a
