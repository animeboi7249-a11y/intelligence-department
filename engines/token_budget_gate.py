
"""
token_budget_gate.py
====================

Production-oriented monthly cost control plane for DeepSeek LLM calls.

Design:
    - Monthly hard cap in CNY
    - 10% emergency reserve
    - Atomic call-level reservations
    - Shadow mode -> Enforcement mode
    - Per-task daily envelopes
    - Actual-cost reconciliation from provider usage
    - Idempotent reconciliation
    - Unknown usage handled conservatively
    - No dependency on TE/QIA/Topology
    - No LLM decisions about budget
    - Uses existing SQLite audit_events when available

Expected DB:
    data/tactical_audit.db

Environment overrides:
    INTEL_MONTHLY_BUDGET_CNY=50
    INTEL_BUDGET_RESERVE_FRACTION=0.10
    INTEL_BUDGET_ENFORCEMENT=0|1
    INTEL_BUDGET_SHADOW=1|0
    INTEL_USD_CNY=6.7828

This module intentionally keeps pricing/configuration local.
Update pricing config when provider pricing changes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from decimal import Decimal, ROUND_CEILING, getcontext
from pathlib import Path
from typing import Any, Iterator, Optional

getcontext().prec = 28

DB_DEFAULT = Path("data/tactical_audit.db")
PRICING_DEFAULT = Path("config/deepseek_pricing.json")
STATE_DEFAULT = Path("data/token_budget_state.json")

D0 = Decimal("0")
D1 = Decimal("1")
MILLION = Decimal("1000000")
CNY_QUANT = Decimal("0.000001")


class BudgetError(RuntimeError):
    pass


class BudgetBlocked(BudgetError):
    pass


class UnknownTask(BudgetError):
    pass


@dataclass(frozen=True)
class Pricing:
    model: str
    usd_cny: Decimal

    peak_hit_per_m: Decimal
    peak_miss_per_m: Decimal
    peak_output_per_m: Decimal

    offpeak_hit_per_m: Decimal
    offpeak_miss_per_m: Decimal
    offpeak_output_per_m: Decimal

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "Pricing":
        return Pricing(
            model=str(data["model"]),
            usd_cny=Decimal(str(data["usd_cny"])),
            peak_hit_per_m=Decimal(str(data["peak"]["input_cache_hit_per_million"])),
            peak_miss_per_m=Decimal(str(data["peak"]["input_cache_miss_per_million"])),
            peak_output_per_m=Decimal(str(data["peak"]["output_per_million"])),
            offpeak_hit_per_m=Decimal(str(data["off_peak"]["input_cache_hit_per_million"])),
            offpeak_miss_per_m=Decimal(str(data["off_peak"]["input_cache_miss_per_million"])),
            offpeak_output_per_m=Decimal(str(data["off_peak"]["output_per_million"])),
        )


@dataclass(frozen=True)
class TaskPolicy:
    minimum_daily_cny: Decimal
    maximum_daily_cny: Decimal
    enabled: bool = True


TASKS: dict[str, TaskPolicy] = {
    "A1": TaskPolicy(Decimal("0.80"), Decimal("25.00")),
    "SNIPER": TaskPolicy(Decimal("0.20"), Decimal("12.00")),
    "ARBITRATION": TaskPolicy(Decimal("0.10"), Decimal("8.00")),
    "ENTITY_EXTRACTION": TaskPolicy(Decimal("0.05"), Decimal("6.00")),
    "REPORT": TaskPolicy(Decimal("0.05"), Decimal("5.00")),
}

# DeepSeek V4 Flash bootstrap prices.
# Keep these in config/deepseek_pricing.json for production.
DEFAULT_PRICING = {
    "model": "deepseek-v4-flash",
    "usd_cny": 6.7828,
    "peak": {
        "input_cache_hit_per_million": 0.014,
        "input_cache_miss_per_million": 0.44,
        "output_per_million": 1.32,
    },
    "off_peak": {
        "input_cache_hit_per_million": 0.007,
        "input_cache_miss_per_million": 0.22,
        "output_per_million": 0.66,
    },
}


def env_decimal(name: str, default: str) -> Decimal:
    raw = os.getenv(name, default)
    try:
        return Decimal(raw)
    except Exception as exc:
        raise ValueError(f"Invalid decimal environment value {name}={raw!r}") from exc


# 修真 2026-08-31: gate 自己載 intel_dept/.env — 唔靠 caller,
# 確保 ENFORCING 喺所有進程 (daemon/cron/手動) 都生效
_env = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
if os.path.exists(_env):
    for _line in open(_env, encoding="utf-8"):
        _line = _line.strip()
        if "=" in _line and not _line.startswith("#"):
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip())


MONTHLY_BUDGET_CNY = env_decimal("INTEL_MONTHLY_BUDGET_CNY", "50")
RESERVE_FRACTION = env_decimal("INTEL_BUDGET_RESERVE_FRACTION", "0.10")
ENFORCEMENT = os.getenv("INTEL_BUDGET_ENFORCEMENT", "0") == "1"
SHADOW = os.getenv("INTEL_BUDGET_SHADOW", "1") == "1"
USD_CNY_OVERRIDE = os.getenv("INTEL_USD_CNY")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def month_key(dt: Optional[datetime] = None) -> str:
    dt = dt or utc_now()
    return dt.strftime("%Y-%m")


def day_key(dt: Optional[datetime] = None) -> str:
    dt = dt or utc_now()
    return dt.strftime("%Y-%m-%d")


def qmoney(v: Decimal) -> Decimal:
    return v.quantize(CNY_QUANT)


def load_pricing(path: Path = PRICING_DEFAULT) -> Pricing:
    if path.exists():
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = DEFAULT_PRICING.copy()

    if USD_CNY_OVERRIDE is not None:
        data["usd_cny"] = USD_CNY_OVERRIDE

    return Pricing.from_dict(data)


def is_peak_utc(dt: datetime) -> bool:
    """
    Peak:
      Monday-Friday
      01:00-04:00 UTC
      06:00-10:00 UTC
    """
    if dt.weekday() > 4:
        return False

    h = dt.hour
    return (1 <= h < 4) or (6 <= h < 10)


def calculate_cost_cny(
    *,
    input_cache_hit_tokens: int = 0,
    input_cache_miss_tokens: int = 0,
    output_tokens: int = 0,
    at: Optional[datetime] = None,
    pricing: Optional[Pricing] = None,
) -> Decimal:
    if min(
        input_cache_hit_tokens,
        input_cache_miss_tokens,
        output_tokens,
    ) < 0:
        raise ValueError("Token counts cannot be negative")

    at = at or utc_now()
    pricing = pricing or load_pricing()

    if is_peak_utc(at):
        hit = pricing.peak_hit_per_m
        miss = pricing.peak_miss_per_m
        out = pricing.peak_output_per_m
    else:
        hit = pricing.offpeak_hit_per_m
        miss = pricing.offpeak_miss_per_m
        out = pricing.offpeak_output_per_m

    usd = (
        Decimal(input_cache_hit_tokens) / MILLION * hit
        + Decimal(input_cache_miss_tokens) / MILLION * miss
        + Decimal(output_tokens) / MILLION * out
    )

    return qmoney(usd * pricing.usd_cny)


def estimate_cost_cny(
    *,
    input_tokens: int,
    output_tokens_ceiling: int,
    at: Optional[datetime] = None,
    pricing: Optional[Pricing] = None,
) -> Decimal:
    """
    Conservative runtime reservation:
      Assume every input token is a cache miss.
      Reserve the full configured output ceiling.
    """
    return calculate_cost_cny(
        input_cache_hit_tokens=0,
        input_cache_miss_tokens=max(0, int(input_tokens)),
        output_tokens=max(0, int(output_tokens_ceiling)),
        at=at,
        pricing=pricing,
    )


def parse_provider_usage(
    usage: Any,
) -> dict[str, Any]:
    """
    Tolerant parser for common usage structures.

    Returns:
      input_tokens
      output_tokens
      cache_hit_tokens
      cache_miss_tokens
      unknown_cost
    """
    if usage is None:
        return {
            "input_tokens": None,
            "output_tokens": None,
            "cache_hit_tokens": None,
            "cache_miss_tokens": None,
            "unknown_cost": True,
        }

    def get(obj: Any, *keys: str) -> Any:
        for k in keys:
            if isinstance(obj, dict) and k in obj:
                return obj[k]
            if hasattr(obj, k):
                try:
                    return getattr(obj, k)
                except Exception:
                    pass
        return None

    prompt = get(usage, "prompt_tokens", "input_tokens")
    completion = get(usage, "completion_tokens", "output_tokens")
    total = get(usage, "total_tokens")

    prompt_details = get(
        usage,
        "prompt_tokens_details",
        "input_tokens_details",
    )

    cache_hit = get(
        prompt_details,
        "cached_tokens",
        "cache_hit_tokens",
    )

    if cache_hit is None:
        cache_hit = get(
            usage,
            "cached_tokens",
            "cache_hit_tokens",
        )

    def to_int(v: Any) -> Optional[int]:
        try:
            if v is None:
                return None
            return max(0, int(v))
        except Exception:
            return None

    prompt = to_int(prompt)
    completion = to_int(completion)
    total = to_int(total)
    cache_hit = to_int(cache_hit)

    if prompt is None and total is not None and completion is not None:
        prompt = max(0, total - completion)

    if prompt is not None and cache_hit is not None:
        cache_hit = min(cache_hit, prompt)
        cache_miss = prompt - cache_hit
    elif prompt is not None:
        cache_hit = 0
        cache_miss = prompt
    else:
        cache_miss = None

    unknown = (
        prompt is None
        or completion is None
        or cache_miss is None
    )

    return {
        "input_tokens": prompt,
        "output_tokens": completion,
        "cache_hit_tokens": cache_hit,
        "cache_miss_tokens": cache_miss,
        "unknown_cost": unknown,
    }


class TokenBudgetGate:
    """
    Main-path enforcement object.

    Mode:
      SHADOW:
          calculate and audit decisions, but do not block.
      ENFORCING:
          reserve atomically before provider call.
    """

    def __init__(
        self,
        *,
        db_path: str | Path = DB_DEFAULT,
        pricing_path: str | Path = PRICING_DEFAULT,
        monthly_budget_cny: Decimal = MONTHLY_BUDGET_CNY,
        reserve_fraction: Decimal = RESERVE_FRACTION,
        enforcement: bool = ENFORCEMENT,
        shadow: bool = SHADOW,
    ):
        self.db_path = Path(db_path)
        self.pricing_path = Path(pricing_path)
        self.monthly_budget_cny = qmoney(monthly_budget_cny)
        self.reserve_fraction = reserve_fraction
        self.enforcement = enforcement
        self.shadow = shadow
        self.pricing = load_pricing(self.pricing_path)
        self._lock = threading.RLock()

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(
            self.db_path,
            timeout=30,
            isolation_level=None,
        )
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=30000")
            conn.execute("PRAGMA journal_mode=WAL")
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS token_budget_state (
                    month_key TEXT PRIMARY KEY,
                    monthly_budget_cny TEXT NOT NULL,
                    reserve_cny TEXT NOT NULL,
                    operational_budget_cny TEXT NOT NULL,
                    actual_spend_cny TEXT NOT NULL DEFAULT '0',
                    reserved_spend_cny TEXT NOT NULL DEFAULT '0',
                    unknown_cost_cny TEXT NOT NULL DEFAULT '0',
                    mode TEXT NOT NULL,
                    updated_utc TEXT NOT NULL
                )
                """
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS token_budget_reservations (
                    reservation_id TEXT PRIMARY KEY,
                    month_key TEXT NOT NULL,
                    day_key TEXT NOT NULL,
                    task TEXT NOT NULL,
                    estimated_cny TEXT NOT NULL,
                    actual_cny TEXT,
                    status TEXT NOT NULL,
                    unknown_cost INTEGER NOT NULL DEFAULT 0,
                    created_utc TEXT NOT NULL,
                    reconciled_utc TEXT
                )
                """
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS token_budget_allocations (
                    day_key TEXT NOT NULL,
                    task TEXT NOT NULL,
                    allocated_cny TEXT NOT NULL,
                    spent_cny TEXT NOT NULL DEFAULT '0',
                    remaining_cny TEXT NOT NULL,
                    basis TEXT NOT NULL,
                    created_utc TEXT NOT NULL,
                    PRIMARY KEY (day_key, task)
                )
                """
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS token_budget_decisions (
                    decision_id TEXT PRIMARY KEY,
                    day_key TEXT NOT NULL,
                    task TEXT NOT NULL,
                    marginal_value TEXT NOT NULL,
                    historical_yield TEXT NOT NULL,
                    urgency TEXT NOT NULL,
                    reliability TEXT NOT NULL,
                    estimated_cost TEXT NOT NULL,
                    allocated_cny TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    created_utc TEXT NOT NULL
                )
                """
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS token_budget_blocks (
                    block_id TEXT PRIMARY KEY,
                    task TEXT NOT NULL,
                    requested_cny TEXT NOT NULL,
                    available_cny TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    created_utc TEXT NOT NULL
                )
                """
            )

    def _ensure_month_state_locked(
        self,
        conn: sqlite3.Connection,
        now: datetime,
    ) -> None:
        mk = month_key(now)
        reserve = qmoney(self.monthly_budget_cny * self.reserve_fraction)
        operational = qmoney(self.monthly_budget_cny - reserve)
        mode = "ENFORCING" if self.enforcement else "SHADOW"

        conn.execute(
            """
            INSERT OR IGNORE INTO token_budget_state (
                month_key,
                monthly_budget_cny,
                reserve_cny,
                operational_budget_cny,
                actual_spend_cny,
                reserved_spend_cny,
                unknown_cost_cny,
                mode,
                updated_utc
            )
            VALUES (?, ?, ?, ?, '0', '0', '0', ?, ?)
            """,
            (
                mk,
                str(self.monthly_budget_cny),
                str(reserve),
                str(operational),
                mode,
                now.isoformat(),
            ),
        )

        conn.execute(
            """
            UPDATE token_budget_state
            SET mode = ?, updated_utc = ?
            WHERE month_key = ?
            """,
            (
                mode,
                now.isoformat(),
                mk,
            ),
        )

    def _state_locked(
        self,
        conn: sqlite3.Connection,
        now: datetime,
    ) -> sqlite3.Row:
        self._ensure_month_state_locked(conn, now)
        row = conn.execute(
            """
            SELECT *
            FROM token_budget_state
            WHERE month_key = ?
            """,
            (month_key(now),),
        ).fetchone()

        if row is None:
            raise BudgetError("Unable to initialize monthly budget state")

        return row

    def status(self, now: Optional[datetime] = None) -> dict[str, Any]:
        now = now or utc_now()
        with self._conn() as conn:
            row = self._state_locked(conn, now)

            monthly = Decimal(row["monthly_budget_cny"])
            reserve = Decimal(row["reserve_cny"])
            operational = Decimal(row["operational_budget_cny"])
            actual = Decimal(row["actual_spend_cny"])
            reserved = Decimal(row["reserved_spend_cny"])
            unknown = Decimal(row["unknown_cost_cny"])

            remaining_hard = qmoney(
                monthly - actual - reserved
            )
            remaining_operational = qmoney(
                operational - actual
            )

            return {
                "month": row["month_key"],
                "monthly_budget_cny": str(monthly),
                "reserve_cny": str(reserve),
                "operational_budget_cny": str(operational),
                "actual_spend_cny": str(actual),
                "reserved_spend_cny": str(reserved),
                "unknown_cost_cny": str(unknown),
                "remaining_hard_cny": str(remaining_hard),
                "remaining_operational_cny": str(remaining_operational),
                "mode": row["mode"],
            }

    def _write_block_locked(
        self,
        conn: sqlite3.Connection,
        *,
        task: str,
        requested: Decimal,
        available: Decimal,
        reason: str,
        now: datetime,
    ) -> None:
        conn.execute(
            """
            INSERT INTO token_budget_blocks (
                block_id,
                task,
                requested_cny,
                available_cny,
                reason,
                created_utc
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                uuid.uuid4().hex,
                task,
                str(qmoney(requested)),
                str(qmoney(available)),
                reason,
                now.isoformat(),
            ),
        )

    def _task_daily_spent_locked(
        self,
        conn: sqlite3.Connection,
        *,
        task: str,
        now: datetime,
    ) -> Decimal:
        row = conn.execute(
            """
            SELECT COALESCE(SUM(CAST(actual_cny AS REAL)), 0)
            FROM token_budget_reservations
            WHERE day_key = ?
              AND task = ?
              AND status = 'RECONCILED'
            """,
            (day_key(now), task),
        ).fetchone()

        # Convert through string to avoid propagating binary float
        # as a control decision. SQLite aggregate is only used as
        # an existing ledger read.
        return qmoney(Decimal(str(row[0] or 0)))

    def reserve(
        self,
        *,
        task: str,
        estimated_cny: Decimal,
        reason: str = "LLM_CALL",
        now: Optional[datetime] = None,
    ) -> "Reservation":
        if task not in TASKS:
            raise UnknownTask(f"Unknown task: {task}")

        if not TASKS[task].enabled:
            raise BudgetBlocked(f"TASK_DISABLED:{task}")

        estimated_cny = qmoney(estimated_cny)

        if estimated_cny <= D0:
            raise ValueError("estimated_cny must be > 0")

        now = now or utc_now()

        with self._lock:
            with self._conn() as conn:
                # Atomic decision. This avoids two parallel tasks both
                # observing the same balance and overspending.
                conn.execute("BEGIN IMMEDIATE")

                try:
                    state = self._state_locked(conn, now)

                    monthly = Decimal(state["monthly_budget_cny"])
                    actual = Decimal(state["actual_spend_cny"])
                    reserved = Decimal(state["reserved_spend_cny"])

                    remaining_hard = qmoney(
                        monthly - actual - reserved
                    )

                    if remaining_hard < estimated_cny:
                        self._write_block_locked(
                            conn,
                            task=task,
                            requested=estimated_cny,
                            available=max(D0, remaining_hard),
                            reason="MONTHLY_HARD_CAP",
                            now=now,
                        )

                        if self.enforcement:
                            conn.execute("ROLLBACK")
                            raise BudgetBlocked(
                                f"MONTHLY_BUDGET_EXHAUSTED:"
                                f" requested={estimated_cny}"
                                f" remaining={remaining_hard}"
                            )

                    daily_spent = self._task_daily_spent_locked(
                        conn,
                        task=task,
                        now=now,
                    )
                    daily_max = TASKS[task].maximum_daily_cny

                    if (
                        daily_spent + estimated_cny
                        > daily_max
                    ):
                        self._write_block_locked(
                            conn,
                            task=task,
                            requested=estimated_cny,
                            available=max(
                                D0,
                                daily_max - daily_spent,
                            ),
                            reason="TASK_DAILY_CAP",
                            now=now,
                        )

                        if self.enforcement:
                            conn.execute("ROLLBACK")
                            raise BudgetBlocked(
                                f"TASK_DAILY_CAP:{task}"
                            )

                    reservation_id = uuid.uuid4().hex

                    conn.execute(
                        """
                        INSERT INTO token_budget_reservations (
                            reservation_id,
                            month_key,
                            day_key,
                            task,
                            estimated_cny,
                            actual_cny,
                            status,
                            unknown_cost,
                            created_utc,
                            reconciled_utc
                        )
                        VALUES (?, ?, ?, ?, ?, NULL, 'RESERVED', 0, ?, NULL)
                        """,
                        (
                            reservation_id,
                            month_key(now),
                            day_key(now),
                            task,
                            str(estimated_cny),
                            now.isoformat(),
                        ),
                    )

                    conn.execute(
                        """
                        UPDATE token_budget_state
                        SET reserved_spend_cny =
                            CAST(reserved_spend_cny AS REAL)
                            + ?,
                            updated_utc = ?
                        WHERE month_key = ?
                        """,
                        (
                            str(estimated_cny),
                            now.isoformat(),
                            month_key(now),
                        ),
                    )

                    conn.execute("COMMIT")

                    return Reservation(
                        gate=self,
                        reservation_id=reservation_id,
                        task=task,
                        estimated_cny=estimated_cny,
                        shadow=(not self.enforcement),
                        reason=reason,
                    )

                except BudgetBlocked:
                    raise
                except Exception:
                    conn.execute("ROLLBACK")
                    raise

    def reconcile(
        self,
        reservation_id: str,
        *,
        usage: Any = None,
        actual_cny: Optional[Decimal] = None,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        now = now or utc_now()

        if actual_cny is None:
            parsed = parse_provider_usage(usage)

            if parsed["unknown_cost"]:
                with self._lock:
                    with self._conn() as conn:
                        conn.execute("BEGIN IMMEDIATE")
                        try:
                            row = conn.execute(
                                """
                                SELECT *
                                FROM token_budget_reservations
                                WHERE reservation_id = ?
                                """,
                                (reservation_id,),
                            ).fetchone()

                            if row is None:
                                raise BudgetError(
                                    "Unknown reservation"
                                )

                            if row["status"] == "RECONCILED":
                                conn.execute("COMMIT")
                                return {
                                    "status": "ALREADY_RECONCILED",
                                    "actual_cny": row["actual_cny"],
                                }

                            estimate = Decimal(
                                row["estimated_cny"]
                            )

                            # Conservative accounting:
                            # actual unknown => hold estimated cost
                            # as unknown-cost exposure. Do not zero it.
                            conn.execute(
                                """
                                UPDATE token_budget_reservations
                                SET actual_cny = ?,
                                    status = 'RECONCILED',
                                    unknown_cost = 1,
                                    reconciled_utc = ?
                                WHERE reservation_id = ?
                                """,
                                (
                                    str(estimate),
                                    now.isoformat(),
                                    reservation_id,
                                ),
                            )

                            conn.execute(
                                """
                                UPDATE token_budget_state
                                SET reserved_spend_cny =
                                      CAST(reserved_spend_cny AS REAL)
                                      - ?,
                                    actual_spend_cny =
                                      CAST(actual_spend_cny AS REAL)
                                      + ?,
                                    unknown_cost_cny =
                                      CAST(unknown_cost_cny AS REAL)
                                      + ?,
                                    updated_utc = ?
                                WHERE month_key = ?
                                """,
                                (
                                    str(estimate),
                                    str(estimate),
                                    str(estimate),
                                    now.isoformat(),
                                    row["month_key"],
                                ),
                            )

                            conn.execute("COMMIT")

                            return {
                                "status": "RECONCILED_UNKNOWN",
                                "actual_cny": str(estimate),
                                "cost_basis": "CONSERVATIVE_ESTIMATE",
                            }
                        except Exception:
                            conn.execute("ROLLBACK")
                            raise

            actual_cny = calculate_cost_cny(
                input_cache_hit_tokens=parsed[
                    "cache_hit_tokens"
                ] or 0,
                input_cache_miss_tokens=parsed[
                    "cache_miss_tokens"
                ] or 0,
                output_tokens=parsed[
                    "output_tokens"
                ] or 0,
                at=now,
                pricing=self.pricing,
            )

        actual_cny = qmoney(Decimal(actual_cny))

        if actual_cny < D0:
            raise ValueError("actual_cny cannot be negative")

        with self._lock:
            with self._conn() as conn:
                conn.execute("BEGIN IMMEDIATE")

                try:
                    row = conn.execute(
                        """
                        SELECT *
                        FROM token_budget_reservations
                        WHERE reservation_id = ?
                        """,
                        (reservation_id,),
                    ).fetchone()

                    if row is None:
                        raise BudgetError(
                            "Unknown reservation"
                        )

                    if row["status"] == "RECONCILED":
                        conn.execute("COMMIT")
                        return {
                            "status": "ALREADY_RECONCILED",
                            "actual_cny": row["actual_cny"],
                        }

                    estimate = Decimal(
                        row["estimated_cny"]
                    )
                    month = row["month_key"]

                    state = conn.execute(
                        """
                        SELECT *
                        FROM token_budget_state
                        WHERE month_key = ?
                        """,
                        (month,),
                    ).fetchone()

                    if state is None:
                        raise BudgetError(
                            "Missing monthly state"
                        )

                    monthly = Decimal(
                        state["monthly_budget_cny"]
                    )
                    actual_spend = Decimal(
                        state["actual_spend_cny"]
                    )
                    reserved_spend = Decimal(
                        state["reserved_spend_cny"]
                    )

                    # Remove reservation first.
                    new_actual = qmoney(
                        actual_spend + actual_cny
                    )
                    new_reserved = qmoney(
                        max(
                            D0,
                            reserved_spend - estimate,
                        )
                    )

                    # Hard cap applies to ACTUAL spend.
                    #
                    # A provider overrun can push a month beyond the
                    # hard cap only when the caller underestimated.
                    # We record it honestly and lock future calls.
                    conn.execute(
                        """
                        UPDATE token_budget_reservations
                        SET actual_cny = ?,
                            status = 'RECONCILED',
                            reconciled_utc = ?
                        WHERE reservation_id = ?
                        """,
                        (
                            str(actual_cny),
                            now.isoformat(),
                            reservation_id,
                        ),
                    )

                    conn.execute(
                        """
                        UPDATE token_budget_state
                        SET actual_spend_cny = ?,
                            reserved_spend_cny = ?,
                            updated_utc = ?
                        WHERE month_key = ?
                        """,
                        (
                            str(new_actual),
                            str(new_reserved),
                            now.isoformat(),
                            month,
                        ),
                    )

                    conn.execute("COMMIT")

                    return {
                        "status": "RECONCILED",
                        "estimated_cny": str(estimate),
                        "actual_cny": str(actual_cny),
                        "overrun_cny": str(
                            qmoney(
                                max(
                                    D0,
                                    actual_cny - estimate,
                                )
                            )
                        ),
                        "hard_cap_exceeded": (
                            new_actual >= monthly
                        ),
                    }

                except Exception:
                    conn.execute("ROLLBACK")
                    raise

    def allocate_daily(
        self,
        *,
        task_metrics: Optional[dict[str, dict[str, Any]]] = None,
        now: Optional[datetime] = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """
        Produce a conservative daily allocation.

        dry_run=True is strictly read-only:
        no month-state creation, no allocation writes, no decision writes.
        """
        now = now or utc_now()
        task_metrics = task_metrics or {}

        with self._conn() as conn:
            if dry_run:
                row = conn.execute(
                    """
                    SELECT *
                    FROM token_budget_state
                    WHERE month_key = ?
                    """,
                    (month_key(now),),
                ).fetchone()

                if row is None:
                    monthly = self.monthly_budget_cny
                    reserve = qmoney(
                        monthly * self.reserve_fraction
                    )
                    operational = qmoney(
                        monthly - reserve
                    )
                    actual = D0
                else:
                    monthly = Decimal(row["monthly_budget_cny"])
                    reserve = Decimal(row["reserve_cny"])
                    operational = Decimal(
                        row["operational_budget_cny"]
                    )
                    actual = Decimal(
                        row["actual_spend_cny"]
                    )

                days_left = self._days_remaining(now)
                remaining_operational = qmoney(
                    max(D0, operational - actual)
                )
                daily_soft = qmoney(
                    remaining_operational
                    / Decimal(days_left)
                )

                # Read-only bootstrap preview.
                allocations = {
                    task: policy.minimum_daily_cny
                    for task, policy in TASKS.items()
                    if policy.enabled
                }

                min_total = qmoney(
                    sum(allocations.values(), D0)
                )

                if min_total > daily_soft and min_total > D0:
                    scale = daily_soft / min_total
                    allocations = {
                        task: qmoney(value * scale)
                        for task, value in allocations.items()
                    }

                return {
                    "date": day_key(now),
                    "month": month_key(now),
                    "monthly_budget_cny": str(monthly),
                    "reserve_cny": str(reserve),
                    "operational_budget_cny": str(operational),
                    "actual_spend_cny": str(actual),
                    "remaining_operational_cny": str(
                        remaining_operational
                    ),
                    "daily_soft_budget_cny": str(
                        daily_soft
                    ),
                    "days_remaining": days_left,
                    "mode": (
                        "ENFORCING"
                        if self.enforcement
                        else "SHADOW"
                    ),
                    "dry_run": True,
                    "write_mode": "NO_WRITE",
                    "tasks": {
                        task: {
                            "allocated_cny": str(
                                allocations[task]
                            ),
                            "basis": "BOOTSTRAP_READ_ONLY",
                        }
                        for task in allocations
                    },
                }

            conn.execute("BEGIN IMMEDIATE")
            try:
                state = self._state_locked(conn, now)

                monthly = Decimal(
                    state["monthly_budget_cny"]
                )
                actual = Decimal(
                    state["actual_spend_cny"]
                )
                reserve = Decimal(
                    state["reserve_cny"]
                )
                operational = Decimal(
                    state["operational_budget_cny"]
                )

                days_left = self._days_remaining(now)

                remaining_operational = qmoney(
                    max(
                        D0,
                        operational - actual,
                    )
                )

                daily_soft = qmoney(
                    remaining_operational
                    / Decimal(days_left)
                )

                allocations = {
                    task: policy.minimum_daily_cny
                    for task, policy in TASKS.items()
                    if policy.enabled
                }

                min_total = qmoney(
                    sum(
                        allocations.values(),
                        D0,
                    )
                )

                if min_total > daily_soft and min_total > D0:
                    scale = daily_soft / min_total
                    allocations = {
                        task: qmoney(
                            value * scale
                        )
                        for task, value in allocations.items()
                    }

                spent_today = {
                    task: self._task_daily_spent_locked(
                        conn,
                        task=task,
                        now=now,
                    )
                    for task in allocations
                }

                remaining_for_allocation = qmoney(
                    max(
                        D0,
                        daily_soft
                        - sum(
                            spent_today.values(),
                            D0,
                        )
                        - sum(
                            allocations.values(),
                            D0,
                        ),
                    )
                )

                scores: dict[str, Decimal] = {}

                for task in allocations:
                    m = task_metrics.get(task, {})

                    useful = Decimal(
                        str(
                            m.get(
                                "useful_outputs",
                                0,
                            )
                            or 0
                        )
                    )
                    cost = Decimal(
                        str(
                            m.get(
                                "actual_cost_cny",
                                0,
                            )
                            or 0
                        )
                    )

                    backlog = Decimal(
                        str(
                            m.get("backlog", 0)
                            or 0
                        )
                    )
                    successful = Decimal(
                        str(
                            m.get(
                                "successful_calls",
                                0,
                            )
                            or 0
                        )
                    )
                    total_calls = Decimal(
                        str(
                            m.get(
                                "total_calls",
                                0,
                            )
                            or 0
                        )
                    )

                    if cost > D0 and useful > D0:
                        historical_yield = (
                            useful / cost
                        )
                        basis = "MEASURED"
                    else:
                        historical_yield = {
                            "A1": Decimal("1.00"),
                            "SNIPER": Decimal("1.20"),
                            "ARBITRATION": Decimal("1.00"),
                            "ENTITY_EXTRACTION": Decimal("0.70"),
                            "REPORT": Decimal("0.40"),
                        }.get(
                            task,
                            Decimal("0.50"),
                        )
                        basis = "BOOTSTRAP"

                    reliability = (
                        successful / total_calls
                        if total_calls > D0
                        else Decimal("0.50")
                    )

                    reliability = max(
                        D0,
                        min(D1, reliability),
                    )

                    urgency = min(
                        D1,
                        max(
                            D0,
                            backlog / Decimal("100"),
                        ),
                    )

                    score = (
                        historical_yield
                        * (
                            Decimal("0.50")
                            + Decimal("0.50")
                            * urgency
                        )
                        * (
                            Decimal("0.50")
                            + Decimal("0.50")
                            * reliability
                        )
                    )

                    scores[task] = score

                    conn.execute(
                        """
                        INSERT INTO token_budget_decisions (
                            decision_id,
                            day_key,
                            task,
                            marginal_value,
                            historical_yield,
                            urgency,
                            reliability,
                            estimated_cost,
                            allocated_cny,
                            reason,
                            created_utc
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, '0', ?, ?, ?)
                        """,
                        (
                            uuid.uuid4().hex,
                            day_key(now),
                            task,
                            str(score),
                            str(historical_yield),
                            str(urgency),
                            str(reliability),
                            str(
                                allocations[task]
                            ),
                            f"basis={basis}",
                            now.isoformat(),
                        ),
                    )

                quantum = Decimal("0.05")

                while (
                    remaining_for_allocation >= quantum
                ):
                    eligible: list[
                        tuple[Decimal, str]
                    ] = []

                    for task, policy in TASKS.items():
                        if not policy.enabled:
                            continue

                        current = allocations[task]

                        if (
                            current
                            >= policy.maximum_daily_cny
                        ):
                            continue

                        fraction = (
                            current
                            / policy.maximum_daily_cny
                            if policy.maximum_daily_cny
                            > D0
                            else D1
                        )

                        score = scores[task] / (
                            D1 + fraction
                        )

                        eligible.append(
                            (score, task)
                        )

                    if not eligible:
                        break

                    eligible.sort(
                        key=lambda item: (
                            -item[0],
                            item[1],
                        )
                    )

                    _, winner = eligible[0]

                    allocations[winner] = qmoney(
                        allocations[winner]
                        + quantum
                    )

                    remaining_for_allocation = qmoney(
                        remaining_for_allocation
                        - quantum
                    )

                for task, allocation in allocations.items():
                    spent = spent_today[task]
                    remaining = qmoney(
                        max(
                            D0,
                            allocation - spent,
                        )
                    )

                    conn.execute(
                        """
                        INSERT OR REPLACE INTO
                        token_budget_allocations (
                            day_key,
                            task,
                            allocated_cny,
                            spent_cny,
                            remaining_cny,
                            basis,
                            created_utc
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            day_key(now),
                            task,
                            str(allocation),
                            str(spent),
                            str(remaining),
                            "MEASURED_OR_BOOTSTRAP",
                            now.isoformat(),
                        ),
                    )

                conn.execute("COMMIT")

                return {
                    "date": day_key(now),
                    "month": month_key(now),
                    "monthly_budget_cny": str(
                        monthly
                    ),
                    "reserve_cny": str(reserve),
                    "operational_budget_cny": str(
                        operational
                    ),
                    "actual_spend_cny": str(
                        actual
                    ),
                    "remaining_operational_cny": str(
                        remaining_operational
                    ),
                    "daily_soft_budget_cny": str(
                        daily_soft
                    ),
                    "days_remaining": days_left,
                    "mode": (
                        "ENFORCING"
                        if self.enforcement
                        else "SHADOW"
                    ),
                    "write_mode": "WRITE",
                    "tasks": {
                        task: {
                            "allocated_cny": str(
                                allocations[task]
                            ),
                            "spent_cny": str(
                                spent_today[task]
                            ),
                            "remaining_cny": str(
                                max(
                                    D0,
                                    allocations[task]
                                    - spent_today[task],
                                )
                            ),
                        }
                        for task in allocations
                    },
                }

            except Exception:
                conn.execute("ROLLBACK")
                raise


class Reservation:
    def __init__(
        self,
        *,
        gate: TokenBudgetGate,
        reservation_id: str,
        task: str,
        estimated_cny: Decimal,
        shadow: bool,
        reason: str,
    ):
        self.gate = gate
        self.reservation_id = reservation_id
        self.task = task
        self.estimated_cny = estimated_cny
        self.shadow = shadow
        self.reason = reason
        self._reconciled = False

    def reconcile_usage(
        self,
        usage: Any,
    ) -> dict[str, Any]:
        if self._reconciled:
            return {
                "status": "ALREADY_RECONCILED",
                "reservation_id": self.reservation_id,
            }

        result = self.gate.reconcile(
            self.reservation_id,
            usage=usage,
        )
        self._reconciled = True
        return result

    def reconcile_cost(
        self,
        actual_cny: Decimal,
    ) -> dict[str, Any]:
        if self._reconciled:
            return {
                "status": "ALREADY_RECONCILED",
                "reservation_id": self.reservation_id,
            }

        result = self.gate.reconcile(
            self.reservation_id,
            actual_cny=actual_cny,
        )
        self._reconciled = True
        return result

    def __enter__(self) -> "Reservation":
        return self

    def __exit__(
        self,
        exc_type,
        exc_value,
        traceback,
    ) -> bool:
        # Do not silently release a reservation after a failed
        # provider call. The caller MUST reconcile if there was any
        # possibility of billable usage.
        return False


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status")
    sub.add_parser("allocate")
    sub.add_parser("dry-run")

    args = parser.parse_args()

    gate = TokenBudgetGate()

    if args.command == "status":
        print(
            json.dumps(
                gate.status(),
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.command in {"allocate", "dry-run"}:
        # No task_metrics passed here: safe bootstrap allocation.
        result = gate.allocate_daily(
            dry_run=(args.command == "dry-run")
        )
        result["write_mode"] = (
            "NO_WRITE"
            if args.command == "dry-run"
            else "WRITE"
        )

        print(
            json.dumps(
                result,
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
