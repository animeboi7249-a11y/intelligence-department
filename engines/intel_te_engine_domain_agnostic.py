#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
intel_te_domain_agnostic.py
===========================

Domain-agnostic temporal-analysis control plane for the Intel Department.

Design goal
-----------
TE is a GENERAL TEMPORAL ENGINE, not a fixed-domain engine.

It accepts any real numeric time series with timestamps:

    energy
    finance
    war/conflict
    politics
    technology
    climate
    shipping
    policy
    historical datasets
    ad-hoc research datasets
    future domains unknown today

The engine separates three concepts:

    1. COMPUTABILITY
       Can we mathematically construct a valid temporal sample?

    2. ESTIMATION
       Can the configured TE estimator return a numeric estimate?

    3. OPERATIONAL CALIBRATION
       Has the estimator accumulated enough outcome-validated
       calibration indicators to authorize predictive use?

The 45-day live cold-start / N>=100 calibration policy is therefore
NOT an input-domain restriction and NOT a computational lock.

Historical research may run immediately when the historical dataset
itself satisfies the TE estimator's mathematical data requirements.

No synthetic history is generated.
No missing values are silently interpolated.
No calibration sample is fabricated.

Persistence
-----------
SQLite:

    te_series_registry
    te_temporal_observations
    te_calibration_state

The observation store survives process restart.

Input contract
--------------
Every observation must be:

    series_id
    timestamp
    value
    source

Example:

    {
        "series_id": "oil_price",
        "timestamp": "2026-09-03T12:00:00Z",
        "value": 74.22,
        "source": "market"
    }

Historical CSV:
    timestamp,value
    2024-01-01T00:00:00Z,74.2
    ...

Optional series_id column is supported.

TE estimator contract
---------------------
Inject the project's actual estimator:

    estimate_fn(
        aligned_window: dict
    ) -> dict

Expected:

    {
        "te": float,
        "confidence": float | None,
        "metadata": dict | None
    }

This module does not invent an estimator.

Readiness
---------
Pair-specific. One sparse series must NOT prevent a different
source-target pair from being usable.

No fixed list of domains exists.

Modes
-----
LIVE
    Current operational intelligence. The 45-day / calibration policy
    controls predictive authorization, not raw TE computation.

HISTORICAL_RESEARCH
    Real historical data supplied by user/system. No requirement to
    wait for the live 45-day clock.

AD_HOC_RESEARCH
    User-selected arbitrary domain dataset.

Report safety
-------------
The module also emits an intelligence state that distinguishes:

    AVAILABLE
    INSUFFICIENT_DATA
    UNCALIBRATED
    UNAVAILABLE

This prevents the report layer from interpreting missing analytical
results as zero or as a negative/causal conclusion.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import sqlite3
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence


# =====================================================================
# CONFIG
# =====================================================================

DEFAULT_DB = Path("data/tactical_audit.db")

CALIBRATION_THRESHOLD = 100

DEFAULT_STEP_HOURS = 24
DEFAULT_LOOKBACK_DAYS = 45

DEFAULT_MIN_OBSERVATIONS = 30
DEFAULT_MIN_COVERAGE = 0.80
DEFAULT_MIN_SPAN_DAYS = 7.0


# =====================================================================
# ENUMS
# =====================================================================

class TEMode(str, Enum):
    LIVE = "LIVE"
    HISTORICAL_RESEARCH = "HISTORICAL_RESEARCH"
    AD_HOC_RESEARCH = "AD_HOC_RESEARCH"


class AnalysisStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    UNAVAILABLE = "UNAVAILABLE"
    UNCALIBRATED = "UNCALIBRATED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class InterpretationStatus(str, Enum):
    NORMAL = "NORMAL"
    CONFOUNDED = "CONFOUNDED"
    BLOCKED = "BLOCKED"


# =====================================================================
# DATA MODELS
# =====================================================================

@dataclass(frozen=True)
class TemporalObservation:
    series_id: str
    timestamp_utc: datetime
    value: float
    source: str
    observation_id: str


@dataclass(frozen=True)
class PairReadiness:
    source_series: str
    target_series: str
    mode: TEMode

    ready: bool
    reason: str

    effective_observations: int
    effective_coverage: float
    effective_span_days: float

    required_observations: int
    required_coverage: float
    required_span_days: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AnalysisResult:
    name: str
    status: AnalysisStatus
    value: Any = None

    sample_size: Optional[int] = None
    required_sample_size: Optional[int] = None

    confidence: Optional[float] = None
    reason: Optional[str] = None

    interpretation: InterpretationStatus = (
        InterpretationStatus.NORMAL
    )

    metadata: Dict[str, Any] = field(
        default_factory=dict
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status.value,
            "value": self.value,
            "sample_size": self.sample_size,
            "required_sample_size": self.required_sample_size,
            "confidence": self.confidence,
            "reason": self.reason,
            "interpretation": self.interpretation.value,
            "metadata": self.metadata,
        }


@dataclass(frozen=True)
class ClaimPermissions:
    descriptive: bool
    correlational: bool
    causal: bool
    forecast: bool
    phase_transition: bool
    hidden_cause: bool

    def to_dict(self) -> Dict[str, bool]:
        return asdict(self)


@dataclass
class IntelligenceState:
    mode: TEMode

    calibration_n: int
    calibration_required: int
    calibration_status: str

    te: AnalysisResult

    permissions: ClaimPermissions

    warnings: List[str] = field(
        default_factory=list
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mode": self.mode.value,
            "calibration": {
                "N_valid": self.calibration_n,
                "required": self.calibration_required,
                "status": self.calibration_status,
            },
            "te": self.te.to_dict(),
            "claim_permissions": self.permissions.to_dict(),
            "warnings": list(self.warnings),
        }


# =====================================================================
# HELPERS
# =====================================================================

def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(
        timezone.utc
    ).isoformat()


def parse_dt(value: Any) -> Optional[datetime]:
    if value is None or value == "":
        return None

    if isinstance(
        value,
        datetime,
    ):
        dt = value
    else:
        text = str(value).strip()

        # Support trailing Z.
        text = text.replace(
            "Z",
            "+00:00",
        )

        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            dt = None

            for fmt in (
                "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d",
                "%Y-%m-%dT%H:%M:%S",
            ):
                try:
                    dt = datetime.strptime(
                        text,
                        fmt,
                    )
                    break
                except ValueError:
                    continue

            if dt is None:
                raise ValueError(
                    f"Invalid datetime: {value!r}"
                )

    if dt.tzinfo is None:
        dt = dt.replace(
            tzinfo=timezone.utc
        )

    return dt.astimezone(
        timezone.utc
    )


def safe_float(value: Any) -> float:
    try:
        x = float(value)
    except (
        TypeError,
        ValueError,
    ) as exc:
        raise ValueError(
            f"Non-numeric value: {value!r}"
        ) from exc

    if not math.isfinite(x):
        raise ValueError(
            "Temporal value must be finite"
        )

    return x


def normalize_text(
    value: Any,
) -> str:
    return " ".join(
        str(value or "")
        .strip()
        .split()
    )


def sha_id(
    text: str,
    prefix: str,
) -> str:
    return (
        f"{prefix}-"
        + hashlib.sha256(
            text.encode("utf-8")
        ).hexdigest()[:24]
    )


def floor_time(
    dt: datetime,
    step_hours: int,
) -> datetime:
    if step_hours <= 0:
        raise ValueError(
            "step_hours must be > 0"
        )

    dt = dt.astimezone(
        timezone.utc
    )

    seconds = int(
        dt.timestamp()
    )

    bucket = step_hours * 3600

    floored = (
        seconds
        - (
            seconds
            % bucket
        )
    )

    return datetime.fromtimestamp(
        floored,
        tz=timezone.utc,
    )


# =====================================================================
# SQLITE STORE
# =====================================================================

class TemporalStore:

    def __init__(
        self,
        db_path: str | Path = DEFAULT_DB,
    ):
        self.db_path = Path(
            db_path
        )

        self.db_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        self.initialize()

    def connect(
        self,
    ) -> sqlite3.Connection:

        conn = sqlite3.connect(
            self.db_path,
            timeout=30,
        )

        conn.row_factory = sqlite3.Row

        conn.execute(
            "PRAGMA busy_timeout=30000"
        )

        conn.execute(
            "PRAGMA journal_mode=WAL"
        )

        return conn

    def initialize(
        self,
    ) -> None:

        with self.connect() as conn:

            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS te_series_registry (
                    series_id TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    unit TEXT,
                    description TEXT,
                    created_utc TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS te_temporal_observations (
                    observation_id TEXT PRIMARY KEY,
                    series_id TEXT NOT NULL,
                    timestamp_utc TEXT NOT NULL,
                    value REAL NOT NULL,
                    source TEXT NOT NULL,
                    inserted_utc TEXT NOT NULL,

                    UNIQUE(
                        series_id,
                        timestamp_utc
                    ),

                    FOREIGN KEY(
                        series_id
                    )
                    REFERENCES te_series_registry(
                        series_id
                    )
                );

                CREATE INDEX IF NOT EXISTS
                idx_te_obs_series_time
                ON te_temporal_observations(
                    series_id,
                    timestamp_utc
                );

                CREATE TABLE IF NOT EXISTS te_calibration_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_utc TEXT NOT NULL
                );
                """
            )

    def ensure_series(
        self,
        series_id: str,
        source: str,
        unit: Optional[str] = None,
        description: Optional[str] = None,
    ) -> None:

        with self.connect() as conn:

            conn.execute(
                """
                INSERT INTO te_series_registry(
                    series_id,
                    source,
                    unit,
                    description,
                    created_utc
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(series_id)
                DO NOTHING
                """,
                (
                    series_id,
                    source,
                    unit,
                    description,
                    iso(
                        utc_now()
                    ),
                ),
            )

    def insert_observation(
        self,
        observation: TemporalObservation,
        *,
        unit: Optional[str] = None,
        description: Optional[str] = None,
    ) -> bool:

        self.ensure_series(
            observation.series_id,
            observation.source,
            unit,
            description,
        )

        with self.connect() as conn:

            cur = conn.execute(
                """
                INSERT OR IGNORE INTO
                te_temporal_observations(
                    observation_id,
                    series_id,
                    timestamp_utc,
                    value,
                    source,
                    inserted_utc
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    observation.observation_id,
                    observation.series_id,
                    iso(
                        observation.timestamp_utc
                    ),
                    observation.value,
                    observation.source,
                    iso(
                        utc_now()
                    ),
                ),
            )

            return (
                cur.rowcount == 1
            )

    def get_series_observations(
        self,
        series_id: str,
        *,
        start: Optional[datetime] = None,
        end: Optional[datetime] = None,
    ) -> List[TemporalObservation]:

        query = """
            SELECT
                observation_id,
                series_id,
                timestamp_utc,
                value,
                source
            FROM te_temporal_observations
            WHERE series_id=?
        """

        params: List[Any] = [
            series_id
        ]

        if start is not None:
            query += (
                " AND timestamp_utc >= ?"
            )
            params.append(
                iso(start)
            )

        if end is not None:
            query += (
                " AND timestamp_utc <= ?"
            )
            params.append(
                iso(end)
            )

        query += (
            " ORDER BY timestamp_utc ASC"
        )

        with self.connect() as conn:

            rows = conn.execute(
                query,
                params,
            ).fetchall()

        return [
            TemporalObservation(
                series_id=str(
                    row["series_id"]
                ),
                timestamp_utc=(
                    parse_dt(
                        row["timestamp_utc"]
                    )
                    or utc_now()
                ),
                value=float(
                    row["value"]
                ),
                source=str(
                    row["source"]
                ),
                observation_id=str(
                    row["observation_id"]
                ),
            )
            for row in rows
        ]

    def list_series(
        self,
    ) -> List[str]:

        with self.connect() as conn:

            rows = conn.execute(
                """
                SELECT series_id
                FROM te_series_registry
                ORDER BY series_id
                """
            ).fetchall()

        return [
            str(row[0])
            for row in rows
        ]


# =====================================================================
# TEMPORAL PIPELINE
# =====================================================================

class TemporalPipeline:

    def __init__(
        self,
        store: TemporalStore,
    ):
        self.store = store

    def ingest(
        self,
        *,
        series_id: str,
        timestamp: datetime,
        value: Any,
        source: str,
        unit: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Dict[str, Any]:

        series_id = normalize_text(
            series_id
        )

        source = normalize_text(
            source
        )

        if not series_id:
            raise ValueError(
                "series_id is required"
            )

        if not source:
            raise ValueError(
                "source is required"
            )

        timestamp = timestamp.astimezone(
            timezone.utc
        )

        numeric_value = safe_float(
            value
        )

        observation_id = sha_id(
            "|".join(
                (
                    series_id,
                    iso(timestamp),
                    str(numeric_value),
                    source,
                )
            ),
            "OBS",
        )

        observation = TemporalObservation(
            series_id=series_id,
            timestamp_utc=timestamp,
            value=numeric_value,
            source=source,
            observation_id=observation_id,
        )

        inserted = self.store.insert_observation(
            observation,
            unit=unit,
            description=description,
        )

        return {
            "inserted": inserted,
            "observation_id": observation_id,
            "series_id": series_id,
            "timestamp_utc": iso(timestamp),
            "value": numeric_value,
            "source": source,
        }

    def ingest_many(
        self,
        observations: Iterable[
            Dict[str, Any]
        ],
    ) -> Dict[str, Any]:

        inserted = 0
        duplicates = 0
        errors: List[Dict[str, Any]] = []

        for index, row in enumerate(
            observations
        ):

            try:

                dt = parse_dt(
                    row.get(
                        "timestamp"
                    )
                )

                if dt is None:
                    raise ValueError(
                        "Missing timestamp"
                    )

                result = self.ingest(
                    series_id=str(
                        row.get(
                            "series_id"
                            or row.get("series")
                            or ""
                        )
                    ),
                    timestamp=dt,
                    value=row.get(
                        "value"
                    ),
                    source=str(
                        row.get(
                            "source"
                        )
                        or "unknown"
                    ),
                    unit=row.get(
                        "unit"
                    ),
                    description=row.get(
                        "description"
                    ),
                )

                if result["inserted"]:
                    inserted += 1
                else:
                    duplicates += 1

            except Exception as exc:

                errors.append(
                    {
                        "index": index,
                        "error": str(exc),
                    }
                )

        return {
            "inserted": inserted,
            "duplicates": duplicates,
            "errors": errors,
        }

    def ingest_csv(
        self,
        path: str | Path,
        *,
        series_id: Optional[str] = None,
        timestamp_column: str = "timestamp",
        value_column: str = "value",
        source: str = "historical_dataset",
        unit: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Dict[str, Any]:

        path = Path(path)

        if not path.exists():
            raise FileNotFoundError(
                path
            )

        inserted = 0
        duplicates = 0
        errors: List[Dict[str, Any]] = []

        with path.open(
            "r",
            encoding="utf-8-sig",
            newline="",
        ) as handle:

            reader = csv.DictReader(
                handle
            )

            if not reader.fieldnames:
                raise ValueError(
                    "CSV contains no header"
                )

            if (
                timestamp_column
                not in reader.fieldnames
            ):
                raise ValueError(
                    f"Missing timestamp column: "
                    f"{timestamp_column}"
                )

            if (
                value_column
                not in reader.fieldnames
            ):
                raise ValueError(
                    f"Missing value column: "
                    f"{value_column}"
                )

            for row_number, row in enumerate(
                reader,
                start=2,
            ):

                try:

                    sid = (
                        str(
                            row.get(
                                "series_id"
                            )
                            or series_id
                            or ""
                        ).strip()
                    )

                    if not sid:
                        raise ValueError(
                            "series_id required"
                        )

                    dt = parse_dt(
                        row.get(
                            timestamp_column
                        )
                    )

                    if dt is None:
                        raise ValueError(
                            "invalid timestamp"
                        )

                    result = self.ingest(
                        series_id=sid,
                        timestamp=dt,
                        value=row.get(
                            value_column
                        ),
                        source=(
                            row.get(
                                "source"
                            )
                            or source
                        ),
                        unit=(
                            row.get(
                                "unit"
                            )
                            or unit
                        ),
                        description=(
                            row.get(
                                "description"
                            )
                            or description
                        ),
                    )

                    if result[
                        "inserted"
                    ]:
                        inserted += 1
                    else:
                        duplicates += 1

                except Exception as exc:

                    errors.append(
                        {
                            "row": row_number,
                            "error": str(exc),
                        }
                    )

        return {
            "inserted": inserted,
            "duplicates": duplicates,
            "errors": errors,
            "file": str(path),
        }

    def history_stats(
        self,
        series_id: str,
        *,
        start: datetime,
        end: datetime,
        step_hours: int,
    ) -> Dict[str, Any]:

        observations = (
            self.store.get_series_observations(
                series_id,
                start=start,
                end=end,
            )
        )

        if not observations:

            return {
                "series_id": series_id,
                "raw_observations": 0,
                "grid_points": 0,
                "occupied_grid_points": 0,
                "coverage": 0.0,
                "span_days": 0.0,
                "start": None,
                "end": None,
            }

        start_grid = floor_time(
            observations[
                0
            ].timestamp_utc,
            step_hours,
        )

        end_grid = floor_time(
            observations[
                -1
            ].timestamp_utc,
            step_hours,
        )

        total_seconds = (
            end_grid
            - start_grid
        ).total_seconds()

        expected = (
            int(
                total_seconds
                / (
                    step_hours
                    * 3600
                )
            )
            + 1
        )

        occupied = {
            floor_time(
                observation.timestamp_utc,
                step_hours,
            )
            for observation
            in observations
        }

        coverage = (
            len(occupied)
            / expected
            if expected > 0
            else 0.0
        )

        span_days = (
            total_seconds
            / 86400.0
        )

        return {
            "series_id": series_id,
            "raw_observations": len(
                observations
            ),
            "grid_points": expected,
            "occupied_grid_points": len(
                occupied
            ),
            "coverage": round(
                coverage,
                6,
            ),
            "span_days": round(
                span_days,
                6,
            ),
            "start": iso(
                start_grid
            ),
            "end": iso(
                end_grid
            ),
        }

    def build_aligned_window(
        self,
        series_ids: Sequence[str],
        *,
        start: datetime,
        end: datetime,
        step_hours: int,
        aggregation: str = "last",
    ) -> Dict[str, Any]:

        if start >= end:
            raise ValueError(
                "start must be earlier than end"
            )

        if step_hours <= 0:
            raise ValueError(
                "step_hours must be > 0"
            )

        if aggregation not in {
            "last",
            "mean",
            "min",
            "max",
        }:
            raise ValueError(
                f"Unsupported aggregation: {aggregation}"
            )

        unique_series = list(
            dict.fromkeys(
                series_ids
            )
        )

        if not unique_series:
            raise ValueError(
                "At least one series is required"
            )

        start_grid = floor_time(
            start,
            step_hours,
        )

        end_grid = floor_time(
            end,
            step_hours,
        )

        timestamps = []

        current = start_grid

        while current <= end_grid:

            timestamps.append(
                current
            )

            current += timedelta(
                hours=step_hours
            )

        bucketed: Dict[
            str,
            Dict[
                datetime,
                List[
                    tuple[
                        datetime,
                        float,
                    ]
                ],
            ],
        ] = {}

        for sid in unique_series:

            observations = (
                self.store.get_series_observations(
                    sid,
                    start=(
                        start
                        - timedelta(
                            hours=step_hours
                        )
                    ),
                    end=(
                        end
                        + timedelta(
                            hours=step_hours
                        )
                    ),
                )
            )

            buckets: Dict[
                datetime,
                List[
                    tuple[
                        datetime,
                        float,
                    ]
                ],
            ] = {}

            for observation in observations:

                bucket = floor_time(
                    observation.timestamp_utc,
                    step_hours,
                )

                buckets.setdefault(
                    bucket,
                    [],
                ).append(
                    (
                        observation.timestamp_utc,
                        observation.value,
                    )
                )

            bucketed[sid] = buckets

        rows = []

        missing_counts = {
            sid: 0
            for sid in unique_series
        }

        for timestamp in timestamps:

            row = {
                "timestamp_utc": iso(
                    timestamp
                )
            }

            for sid in unique_series:

                bucket = (
                    bucketed[sid]
                    .get(
                        timestamp,
                        [],
                    )
                )

                if not bucket:

                    row[sid] = None

                    missing_counts[
                        sid
                    ] += 1

                    continue

                values = [
                    value
                    for _, value
                    in bucket
                ]

                if aggregation == "last":

                    value = sorted(
                        bucket,
                        key=lambda item: item[0],
                    )[-1][1]

                elif aggregation == "mean":

                    value = (
                        sum(values)
                        / len(values)
                    )

                elif aggregation == "min":

                    value = min(
                        values
                    )

                else:

                    value = max(
                        values
                    )

                row[sid] = float(
                    value
                )

            rows.append(row)

        total_cells = (
            len(rows)
            * len(unique_series)
        )

        missing_cells = sum(
            missing_counts.values()
        )

        coverage = (
            1.0
            - (
                missing_cells
                / total_cells
            )
            if total_cells
            else 0.0
        )

        return {
            "series_ids": unique_series,
            "start": iso(
                start_grid
            ),
            "end": iso(
                end_grid
            ),
            "step_hours": step_hours,
            "aggregation": aggregation,
            "rows": rows,
            "coverage": round(
                coverage,
                6,
            ),
            "missing_counts":
                missing_counts,
        }


# =====================================================================
# TE ENGINE
# =====================================================================

class TEEngine:

    def __init__(
        self,
        pipeline: TemporalPipeline,
        estimator: Optional[
            Callable[
                [Dict[str, Any]],
                Dict[str, Any],
            ]
        ] = None,
        *,
        min_observations: int = (
            DEFAULT_MIN_OBSERVATIONS
        ),
        min_coverage: float = (
            DEFAULT_MIN_COVERAGE
        ),
        min_span_days: float = (
            DEFAULT_MIN_SPAN_DAYS
        ),
    ):

        self.pipeline = pipeline
        self.estimator = estimator

        self.min_observations = int(
            min_observations
        )
        self.min_coverage = float(
            min_coverage
        )
        self.min_span_days = float(
            min_span_days
        )

    def pair_readiness(
        self,
        source_series: str,
        target_series: str,
        *,
        start: datetime,
        end: datetime,
        step_hours: int,
        mode: TEMode,
    ) -> PairReadiness:

        if source_series == target_series:

            return PairReadiness(
                source_series=source_series,
                target_series=target_series,
                mode=mode,
                ready=False,
                reason="SOURCE_EQUALS_TARGET",
                effective_observations=0,
                effective_coverage=0.0,
                effective_span_days=0.0,
                required_observations=(
                    self.min_observations
                ),
                required_coverage=(
                    self.min_coverage
                ),
                required_span_days=(
                    self.min_span_days
                ),
            )

        stats = [
            self.pipeline.history_stats(
                source_series,
                start=start,
                end=end,
                step_hours=step_hours,
            ),
            self.pipeline.history_stats(
                target_series,
                start=start,
                end=end,
                step_hours=step_hours,
            ),
        ]

        effective_observations = min(
            int(
                item[
                    "raw_observations"
                ]
            )
            for item in stats
        )

        effective_coverage = min(
            float(
                item[
                    "coverage"
                ]
            )
            for item in stats
        )

        effective_span_days = min(
            float(
                item[
                    "span_days"
                ]
            )
            for item in stats
        )

        if (
            effective_observations
            < self.min_observations
        ):

            ready = False
            reason = (
                "INSUFFICIENT_OBSERVATIONS"
            )

        elif (
            effective_coverage
            < self.min_coverage
        ):

            ready = False
            reason = (
                "INSUFFICIENT_COVERAGE"
            )

        elif (
            effective_span_days
            < self.min_span_days
        ):

            ready = False
            reason = (
                "INSUFFICIENT_TIME_SPAN"
            )

        else:

            ready = True
            reason = "READY"

        return PairReadiness(
            source_series=source_series,
            target_series=target_series,
            mode=mode,
            ready=ready,
            reason=reason,
            effective_observations=(
                effective_observations
            ),
            effective_coverage=round(
                effective_coverage,
                6,
            ),
            effective_span_days=round(
                effective_span_days,
                6,
            ),
            required_observations=(
                self.min_observations
            ),
            required_coverage=(
                self.min_coverage
            ),
            required_span_days=(
                self.min_span_days
            ),
        )

    def readiness(
        self,
        source_series: Sequence[str],
        target_series: Sequence[str],
        *,
        start: datetime,
        end: datetime,
        step_hours: int,
        mode: TEMode,
    ) -> Dict[str, Any]:

        pairs = []

        for source in source_series:

            for target in target_series:

                if source == target:
                    continue

                pair = self.pair_readiness(
                    source,
                    target,
                    start=start,
                    end=end,
                    step_hours=step_hours,
                    mode=mode,
                )

                pairs.append(
                    pair.to_dict()
                )

        ready_pairs = [
            pair
            for pair in pairs
            if pair["ready"]
        ]

        return {
            "mode": mode.value,
            "ready": bool(
                ready_pairs
            ),
            "pair_count": len(
                pairs
            ),
            "ready_pair_count": len(
                ready_pairs
            ),
            "pairs": pairs,
        }

    def compute(
        self,
        source_series: Sequence[str],
        target_series: Sequence[str],
        *,
        start: datetime,
        end: datetime,
        step_hours: int,
        aggregation: str = "last",
        mode: TEMode = TEMode.LIVE,
    ) -> AnalysisResult:

        pairs: List[
            Dict[str, Any]
        ] = []

        for source in source_series:

            for target in target_series:

                if source == target:
                    continue

                readiness = (
                    self.pair_readiness(
                        source,
                        target,
                        start=start,
                        end=end,
                        step_hours=step_hours,
                        mode=mode,
                    )
                )

                if not readiness.ready:

                    pairs.append(
                        {
                            "source": source,
                            "target": target,
                            "status": "NOT_READY",
                            "reason": readiness.reason,
                            "readiness":
                                readiness.to_dict(),
                        }
                    )

                    continue

                if self.estimator is None:

                    pairs.append(
                        {
                            "source": source,
                            "target": target,
                            "status":
                                "ESTIMATOR_UNAVAILABLE",
                            "readiness":
                                readiness.to_dict(),
                        }
                    )

                    continue

                aligned = (
                    self.pipeline.build_aligned_window(
                        [source, target],
                        start=start,
                        end=end,
                        step_hours=step_hours,
                        aggregation=aggregation,
                    )
                )

                result = self.estimator(
                    {
                        **aligned,
                        # 修真 09-03: build_aligned_window 冇 span_days —
                        # estimator 嘅 span check 收到 0 會 REJECT
                        "span_days":
                            readiness.effective_span_days,
                        "source_series":
                            [source],
                        "target_series":
                            [target],
                        "mode":
                            mode.value,
                    }
                )

                if not isinstance(
                    result,
                    dict,
                ):
                    raise TypeError(
                        "TE estimator must return dict"
                    )

                raw_te = result.get(
                    "te"
                )

                if raw_te is None:

                    pairs.append(
                        {
                            "source": source,
                            "target": target,
                            "status": "NO_VALUE",
                            "readiness":
                                readiness.to_dict(),
                            "metadata":
                                result.get(
                                    "metadata",
                                    {},
                                ),
                        }
                    )

                    continue

                pairs.append(
                    {
                        "source": source,
                        "target": target,
                        "status": "AVAILABLE",
                        "te": safe_float(
                            raw_te
                        ),
                        "confidence": (
                            safe_float(
                                result["confidence"]
                            )
                            if result.get(
                                "confidence"
                            ) is not None
                            else None
                        ),
                        "readiness":
                            readiness.to_dict(),
                        "metadata":
                            result.get(
                                "metadata",
                                {},
                            ),
                    }
                )

        available = [
            pair
            for pair in pairs
            if pair.get(
                "status"
            ) == "AVAILABLE"
        ]

        if not available:

            if self.estimator is None:

                return AnalysisResult(
                    name="TE",
                    status=(
                        AnalysisStatus.UNAVAILABLE
                    ),
                    value=None,
                    reason=(
                        "NO_TE_ESTIMATOR_CONFIGURED"
                    ),
                    interpretation=(
                        InterpretationStatus.BLOCKED
                    ),
                    metadata={
                        "mode":
                            mode.value,
                        "pairs":
                            pairs,
                    },
                )

            return AnalysisResult(
                name="TE",
                status=(
                    AnalysisStatus.INSUFFICIENT_DATA
                ),
                value=None,
                reason=(
                    "NO_READY_TE_PAIR"
                ),
                interpretation=(
                    InterpretationStatus.BLOCKED
                ),
                metadata={
                    "mode":
                        mode.value,
                    "pairs":
                        pairs,
                },
            )

        if len(available) == 1:

            pair = available[0]

            return AnalysisResult(
                name="TE",
                status=(
                    AnalysisStatus.AVAILABLE
                ),
                value=pair["te"],
                sample_size=(
                    pair[
                        "readiness"
                    ][
                        "effective_observations"
                    ]
                ),
                required_sample_size=(
                    self.min_observations
                ),
                confidence=pair.get(
                    "confidence"
                ),
                reason=(
                    "HISTORICAL_TE_AVAILABLE"
                    if (
                        mode
                        == TEMode.HISTORICAL_RESEARCH
                    )
                    else (
                        "TE_ESTIMATE_AVAILABLE"
                    )
                ),
                metadata={
                    "mode":
                        mode.value,
                    "pair":
                        {
                            "source":
                                pair["source"],
                            "target":
                                pair["target"],
                        },
                    "all_pairs":
                        pairs,
                    "operational_calibration":
                        "SEPARATE",
                },
            )

        matrix = {
            (
                f"{pair['source']}"
                f"->{pair['target']}"
            ):
                pair["te"]
            for pair in available
        }

        return AnalysisResult(
            name="TE",
            status=(
                AnalysisStatus.AVAILABLE
            ),
            value=matrix,
            sample_size=min(
                pair[
                    "readiness"
                ][
                    "effective_observations"
                ]
                for pair in available
            ),
            required_sample_size=(
                self.min_observations
            ),
            reason=(
                "MULTI_PAIR_TE_AVAILABLE"
            ),
            metadata={
                "mode":
                    mode.value,
                "all_pairs":
                    pairs,
                "operational_calibration":
                    "SEPARATE",
            },
        )


# =====================================================================
# CALIBRATION STATE
# =====================================================================

class CalibrationTracker:

    def __init__(
        self,
        store: TemporalStore,
        threshold: int = CALIBRATION_THRESHOLD,
    ):
        self.store = store
        self.threshold = int(
            threshold
        )

    def set_n(
        self,
        n: int,
    ) -> None:

        if n < 0:
            raise ValueError(
                "Calibration N cannot be negative"
            )

        with self.store.connect() as conn:

            conn.execute(
                """
                INSERT INTO te_calibration_state(
                    key,
                    value,
                    updated_utc
                )
                VALUES ('N_VALID', ?, ?)
                ON CONFLICT(key)
                DO UPDATE SET
                    value=excluded.value,
                    updated_utc=excluded.updated_utc
                """,
                (
                    str(int(n)),
                    iso(utc_now()),
                ),
            )

    def get_n(
        self,
    ) -> int:

        # 修真 09-03 (Commander GO — N 統一鐵則):
        # N 嘅單一真源 = calibration.db 嘅 calibration_candidates
        # (RESOLVED_VALID/INVALID — 機械裁決完成). watcher_adjudications
        # (int_09 路徑) 做 fallback. te_calibration_state 唔開第三個 N.
        import pathlib
        cal_db = (
            pathlib.Path(self.store.db_path).parent
            / "calibration.db"
        )

        try:

            conn2 = sqlite3.connect(
                str(cal_db),
                timeout=15,
            )

            row2 = conn2.execute(
                """
                SELECT COUNT(*)
                FROM calibration_candidates
                WHERE state IN
                    ('RESOLVED_VALID',
                     'RESOLVED_INVALID')
                """
            ).fetchone()

            conn2.close()

            if row2 is not None and int(row2[0]) > 0:
                return int(row2[0])

        except Exception:
            pass

        with self.store.connect() as conn:

            try:

                row = conn.execute(
                    """
                    SELECT COUNT(*)
                    FROM watcher_adjudications
                    WHERE status IN
                        ('CONFIRMED', 'REFUTED')
                    """
                ).fetchone()

                if row is not None:
                    return int(row[0])

            except Exception:
                pass

        # Fallback: 舊 state (如果表未存在/空)
        with self.store.connect() as conn:

            row = conn.execute(
                """
                SELECT value
                FROM te_calibration_state
                WHERE key='N_VALID'
                """
            ).fetchone()

        if row is None:
            return 0

        try:
            return int(
                row[0]
            )
        except (
            TypeError,
            ValueError,
        ):
            return 0

    def status(
        self,
    ) -> Dict[str, Any]:

        n = self.get_n()

        return {
            "N_VALID": n,
            "threshold":
                self.threshold,
            "ratio":
                round(
                    min(
                        1.0,
                        n
                        / self.threshold,
                    ),
                    6,
                ),
            "calibrated":
                n >= self.threshold,
        }


# =====================================================================
# INTELLIGENCE STATE
# =====================================================================

def build_intelligence_state(
    *,
    calibration_n: int,
    te_result: AnalysisResult,
    mode: TEMode,
    calibration_required: int = CALIBRATION_THRESHOLD,
) -> IntelligenceState:

    calibrated = (
        calibration_n
        >= calibration_required
    )

    warnings: List[str] = []

    # TE computation can be AVAILABLE before operational calibration.
    if (
        te_result.status
        == AnalysisStatus.AVAILABLE
        and not calibrated
    ):
        warnings.append(
            "TE is computationally available, "
            "but operational predictive calibration "
            "has not reached its threshold."
        )

    if (
        te_result.status
        in {
            AnalysisStatus.UNAVAILABLE,
            AnalysisStatus.INSUFFICIENT_DATA,
        }
    ):
        warnings.append(
            "No usable TE result is currently available "
            "for this selected domain pair."
        )

    # Historical/ad-hoc TE is allowed to compute without live
    # calibration. Predictive claims remain separately controlled.
    permissions = ClaimPermissions(
        descriptive=True,

        correlational=(
            te_result.status
            == AnalysisStatus.AVAILABLE
        ),

        causal=False,

        forecast=(
            mode == TEMode.LIVE
            and calibrated
            and te_result.status
            == AnalysisStatus.AVAILABLE
        ),

        phase_transition=(
            mode == TEMode.LIVE
            and calibrated
            and te_result.status
            == AnalysisStatus.AVAILABLE
        ),

        hidden_cause=False,
    )

    return IntelligenceState(
        mode=mode,
        calibration_n=calibration_n,
        calibration_required=(
            calibration_required
        ),
        calibration_status=(
            "CALIBRATED"
            if calibrated
            else "UNCALIBRATED"
        ),
        te=te_result,
        permissions=permissions,
        warnings=warnings,
    )


# =====================================================================
# SAFE REPORT SERIALIZATION
# =====================================================================

def build_report_payload(
    state: IntelligenceState,
) -> Dict[str, Any]:

    return {
        "machine_state":
            state.to_dict(),

        "hard_rules": [
            (
                "NULL/UNAVAILABLE/INSUFFICIENT_DATA/"
                "UNCALIBRATED are not numeric zero."
            ),
            (
                "Historical TE availability does not "
                "imply operational predictive calibration."
            ),
            (
                "Do not infer causality from TE alone."
            ),
            (
                "Do not infer hidden causes from missing "
                "or sparse topology/data."
            ),
            (
                "A category/domain name does not restrict "
                "the TE engine."
            ),
        ],
    }


# =====================================================================
# NULL-SENTINEL GUARD
# =====================================================================

def reject_fake_zero(
    result: AnalysisResult,
) -> None:
    """
    Sanity check.

    If an unavailable analysis somehow carries a value of 0,
    reject it. Real measured zero remains valid only when status
    is AVAILABLE.
    """
    if (
        result.status
        != AnalysisStatus.AVAILABLE
        and result.value == 0
    ):
        raise RuntimeError(
            f"INVALID_STATE: {result.name} "
            f"is {result.status.value} but value=0. "
            "Use None for unavailable/insufficient results."
        )


# =====================================================================
# REAL ESTIMATOR ADAPTER (注入 te_estimator_v1_ironclad)
# =====================================================================

def make_real_estimator(
    *,
    min_effective_samples: int = 60,
    min_coverage: float = 0.65,
    min_span_days: float = 7.0,
    max_lag: int = 45,
    surrogates: int = 200,
    seed: int = 4279008,
) -> Callable[[Dict[str, Any]], Dict[str, Any]]:
    """V1 estimator adapter — thresholds 同 v2 引擎對齊。

    修真 09-03 (Commander GO): 真 estimator 注入 — coverage 預設 0.65
    (市場交易日數據); 0.80 只適合連續數據。
    """

    def _estimate(payload: Dict[str, Any]) -> Dict[str, Any]:
        from te_estimator_v1_ironclad import (  # noqa: E402
            TEConfig as EstTEConfig,
            estimate_te,
        )
        cfg = EstTEConfig(
            min_effective_samples=int(
                min_effective_samples
            ),
            min_coverage=float(
                min_coverage
            ),
            min_span_days=float(
                min_span_days
            ),
            max_lag=int(max_lag),
            surrogates=int(surrogates),
            random_seed=int(seed),
        )
        return estimate_te(
            payload,
            config=cfg,
        )

    return _estimate


# =====================================================================
# DEMO / NO-OP ESTIMATOR
# =====================================================================

def no_op_estimator(
    _: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Safe default.

    It intentionally returns NO TE estimate.

    This is not synthetic data.
    It exists only so the infrastructure can be run before the actual
    project's TE estimator is injected.
    """
    return {
        "te": None,
        "metadata": {
            "adapter":
                "NO_OP",
        },
    }


# =====================================================================
# CLI
# =====================================================================

def cmd_ingest(
    args: argparse.Namespace,
) -> int:

    store = TemporalStore(
        args.db
    )

    pipeline = TemporalPipeline(
        store
    )

    result = pipeline.ingest(
        series_id=args.series,
        timestamp=(
            parse_dt(
                args.timestamp
            )
            or utc_now()
        ),
        value=args.value,
        source=args.source,
        unit=args.unit,
        description=args.description,
    )

    print(
        json.dumps(
            result,
            ensure_ascii=False,
            indent=2,
        )
    )

    return 0


def cmd_ingest_csv(
    args: argparse.Namespace,
) -> int:

    store = TemporalStore(
        args.db
    )

    pipeline = TemporalPipeline(
        store
    )

    result = pipeline.ingest_csv(
        args.input,
        series_id=args.series,
        timestamp_column=args.timestamp_column,
        value_column=args.value_column,
        source=args.source,
        unit=args.unit,
        description=args.description,
    )

    print(
        json.dumps(
            result,
            ensure_ascii=False,
            indent=2,
        )
    )

    return 0


def cmd_history(
    args: argparse.Namespace,
) -> int:

    store = TemporalStore(
        args.db
    )

    pipeline = TemporalPipeline(
        store
    )

    end = (
        parse_dt(
            args.end
        )
        if args.end
        else utc_now()
    )

    start = (
        parse_dt(
            args.start
        )
        if args.start
        else (
            end
            - timedelta(
                days=args.days
            )
        )
    )

    if start is None:
        raise ValueError(
            "start unavailable"
        )

    result = pipeline.history_stats(
        args.series,
        start=start,
        end=end,
        step_hours=args.step_hours,
    )

    print(
        json.dumps(
            result,
            ensure_ascii=False,
            indent=2,
        )
    )

    return 0


def cmd_te_status(
    args: argparse.Namespace,
) -> int:

    store = TemporalStore(
        args.db
    )

    pipeline = TemporalPipeline(
        store
    )

    engine = TEEngine(
        pipeline,
        make_real_estimator(
            min_effective_samples=(
                args.min_observations
            ),
            min_coverage=(
                args.min_coverage
            ),
            min_span_days=(
                args.min_span_days
            ),
        ),
        min_observations=args.min_observations,
        min_coverage=args.min_coverage,
        min_span_days=args.min_span_days,
    )

    end = (
        parse_dt(
            args.end
        )
        if args.end
        else utc_now()
    )

    start = (
        parse_dt(
            args.start
        )
        if args.start
        else (
            end
            - timedelta(
                days=args.days
            )
        )
    )

    if start is None:
        raise ValueError(
            "start unavailable"
        )

    mode = TEMode(
        args.mode
    )

    result = engine.readiness(
        [
            x
            for x in
            args.source.split(",")
            if x
        ],
        [
            x
            for x in
            args.target.split(",")
            if x
        ],
        start=start,
        end=end,
        step_hours=args.step_hours,
        mode=mode,
    )

    print(
        json.dumps(
            result,
            ensure_ascii=False,
            indent=2,
        )
    )

    return 0


def cmd_historical_te(
    args: argparse.Namespace,
) -> int:

    store = TemporalStore(
        args.db
    )

    pipeline = TemporalPipeline(
        store
    )

    engine = TEEngine(
        pipeline,
        make_real_estimator(
            min_effective_samples=(
                args.min_observations
            ),
            min_coverage=(
                args.min_coverage
            ),
            min_span_days=(
                args.min_span_days
            ),
        ),
        min_observations=args.min_observations,
        min_coverage=args.min_coverage,
        min_span_days=args.min_span_days,
    )

    start = parse_dt(
        args.start
    )

    end = parse_dt(
        args.end
    )

    if start is None or end is None:
        raise ValueError(
            "--start and --end are required"
        )

    result = engine.compute(
        [
            x
            for x in
            args.source.split(",")
            if x
        ],
        [
            x
            for x in
            args.target.split(",")
            if x
        ],
        start=start,
        end=end,
        step_hours=args.step_hours,
        aggregation=args.aggregation,
        mode=TEMode.HISTORICAL_RESEARCH,
    )

    reject_fake_zero(
        result
    )

    print(
        json.dumps(
            result.to_dict(),
            ensure_ascii=False,
            indent=2,
        )
    )

    return 0


def cmd_calibration_status(
    args: argparse.Namespace,
) -> int:

    store = TemporalStore(
        args.db
    )

    tracker = CalibrationTracker(
        store
    )

    print(
        json.dumps(
            tracker.status(),
            ensure_ascii=False,
            indent=2,
        )
    )

    return 0


def cmd_report_state(
    args: argparse.Namespace,
) -> int:

    store = TemporalStore(
        args.db
    )

    tracker = CalibrationTracker(
        store
    )

    n = tracker.get_n()

    result = AnalysisResult(
        name="TE",
        status=AnalysisStatus.UNAVAILABLE,
        value=None,
        reason="NO_TE_PAIR_REQUESTED",
        interpretation=(
            InterpretationStatus.BLOCKED
        ),
    )

    state = build_intelligence_state(
        calibration_n=n,
        te_result=result,
        mode=TEMode.LIVE,
    )

    print(
        json.dumps(
            build_report_payload(
                state
            ),
            ensure_ascii=False,
            indent=2,
        )
    )

    return 0


def cmd_self_test(
    args: argparse.Namespace,
) -> int:

    checks = {}

    # Real zero is valid.
    real_zero = AnalysisResult(
        name="REAL_ZERO",
        status=AnalysisStatus.AVAILABLE,
        value=0,
    )

    reject_fake_zero(
        real_zero
    )

    checks[
        "real_zero_preserved"
    ] = (
        real_zero.value == 0
        and real_zero.status
        == AnalysisStatus.AVAILABLE
    )

    unavailable = AnalysisResult(
        name="MISSING",
        status=AnalysisStatus.UNAVAILABLE,
        value=None,
    )

    reject_fake_zero(
        unavailable
    )

    checks[
        "unavailable_uses_null"
    ] = (
        unavailable.value is None
        and unavailable.status
        == AnalysisStatus.UNAVAILABLE
    )

    store = TemporalStore(
        args.db
    )

    pipeline = TemporalPipeline(
        store
    )

    now = utc_now()

    # Only one sample is inserted. This must NOT become TE=0.
    pipeline.ingest(
        series_id="SELFTEST_A",
        timestamp=now,
        value=1.0,
        source="selftest",
    )

    stats = pipeline.history_stats(
        "SELFTEST_A",
        start=(
            now
            - timedelta(
                days=2
            )
        ),
        end=now,
        step_hours=24,
    )

    checks[
        "real_observation_persisted"
    ] = (
        stats[
            "raw_observations"
        ] >= 1
    )

    result = {
        "passed": all(
            checks.values()
        ),
        "checks": checks,
    }

    print(
        json.dumps(
            result,
            ensure_ascii=False,
            indent=2,
        )
    )

    return (
        0
        if result["passed"]
        else 3
    )


def build_parser() -> argparse.ArgumentParser:

    parser = argparse.ArgumentParser(
        description=(
            "Domain-agnostic TE temporal data/control plane"
        )
    )

    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB,
    )

    sub = parser.add_subparsers(
        dest="command",
        required=True,
    )

    ingest = sub.add_parser(
        "ingest"
    )

    ingest.add_argument(
        "--series",
        required=True,
    )

    ingest.add_argument(
        "--timestamp",
        required=True,
    )

    ingest.add_argument(
        "--value",
        type=float,
        required=True,
    )

    ingest.add_argument(
        "--source",
        required=True,
    )

    ingest.add_argument(
        "--unit",
    )

    ingest.add_argument(
        "--description",
    )

    ingest.set_defaults(
        func=cmd_ingest
    )

    csv_cmd = sub.add_parser(
        "ingest-csv"
    )

    csv_cmd.add_argument(
        "input",
        type=Path,
    )

    csv_cmd.add_argument(
        "--series",
    )

    csv_cmd.add_argument(
        "--timestamp-column",
        default="timestamp",
    )

    csv_cmd.add_argument(
        "--value-column",
        default="value",
    )

    csv_cmd.add_argument(
        "--source",
        default="historical_dataset",
    )

    csv_cmd.add_argument(
        "--unit",
    )

    csv_cmd.add_argument(
        "--description",
    )

    csv_cmd.set_defaults(
        func=cmd_ingest_csv
    )

    history = sub.add_parser(
        "history"
    )

    history.add_argument(
        "--series",
        required=True,
    )

    history.add_argument(
        "--start",
    )

    history.add_argument(
        "--end",
    )

    history.add_argument(
        "--days",
        type=int,
        default=45,
    )

    history.add_argument(
        "--step-hours",
        type=int,
        default=24,
    )

    history.set_defaults(
        func=cmd_history
    )

    status = sub.add_parser(
        "te-status"
    )

    status.add_argument(
        "--source",
        required=True,
    )

    status.add_argument(
        "--target",
        required=True,
    )

    status.add_argument(
        "--start",
    )

    status.add_argument(
        "--end",
    )

    status.add_argument(
        "--days",
        type=int,
        default=45,
    )

    status.add_argument(
        "--step-hours",
        type=int,
        default=24,
    )

    status.add_argument(
        "--min-observations",
        type=int,
        default=30,
    )

    status.add_argument(
        "--min-coverage",
        type=float,
        default=0.80,
    )

    status.add_argument(
        "--min-span-days",
        type=float,
        default=7.0,
    )

    status.add_argument(
        "--mode",
        choices=[
            mode.value
            for mode
            in TEMode
        ],
        default=TEMode.LIVE.value,
    )

    status.set_defaults(
        func=cmd_te_status
    )

    historical = sub.add_parser(
        "historical-te"
    )

    historical.add_argument(
        "--source",
        required=True,
    )

    historical.add_argument(
        "--target",
        required=True,
    )

    historical.add_argument(
        "--start",
        required=True,
    )

    historical.add_argument(
        "--end",
        required=True,
    )

    historical.add_argument(
        "--step-hours",
        type=int,
        default=24,
    )

    historical.add_argument(
        "--aggregation",
        choices=[
            "last",
            "mean",
            "min",
            "max",
        ],
        default="last",
    )

    historical.add_argument(
        "--min-observations",
        type=int,
        default=30,
    )

    historical.add_argument(
        "--min-coverage",
        type=float,
        default=0.80,
    )

    historical.add_argument(
        "--min-span-days",
        type=float,
        default=7.0,
    )

    historical.set_defaults(
        func=cmd_historical_te
    )

    cal_status = sub.add_parser(
        "calibration-status"
    )

    cal_status.set_defaults(
        func=cmd_calibration_status
    )

    report_state = sub.add_parser(
        "report-state"
    )

    report_state.set_defaults(
        func=cmd_report_state
    )

    self_test = sub.add_parser(
        "self-test"
    )

    self_test.set_defaults(
        func=cmd_self_test
    )

    return parser


def main() -> int:

    parser = build_parser()
    args = parser.parse_args()

    try:
        return int(
            args.func(
                args
            )
        )
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(
            f"ERROR: {exc}",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(
        main()
    )
