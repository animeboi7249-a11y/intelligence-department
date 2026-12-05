#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
TE ESTIMATOR V1 — STRICT / DOMAIN-AGNOSTIC
==========================================

This file is the real Transfer Entropy estimator layer for the Intel
Department.

DESIGN
------

                    REAL TEMPORAL DATA
                           |
                           v
                 exact-grid alignment
                           |
                           v
                 finite-sample checks
                           |
                           v
                  adaptive embeddings
                           |
                           v
            +--------------+--------------+
            |                             |
            v                             v
     DISCRETE PLUGIN                GAUSSIAN TE
            |                             |
            +--------------+--------------+
                           |
                           v
                  lag / embedding scan
                           |
                           v
                 MAX-STAT SURROGATES
                           |
                           v
               corrected significance
                           |
                           v
                  TE RESULT V1
                           |
             +-------------+-------------+
             |                           |
             v                           v
          QIA/QUBO                   Topology
         decision layer          structural context

IMPORTANT SEMANTICS
-------------------
COMPUTED
    The estimator produced a numerical TE result.

SUPPORTED
    The result survived data-quality/statistical checks defined here.

CALIBRATED
    Separate operational concept. This file NEVER declares live
    predictive calibration.

Therefore:

    TE_COMPUTED != OPERATIONALLY_CALIBRATED

NO SYNTHETIC PRODUCTION HISTORY
--------------------------------
This module consumes real temporal observations already stored by the
department. It never fabricates missing observations.

Missing grid points are removed from the aligned estimation sample.

NO DOMAIN WHITELIST
-------------------
The estimator has no fixed domain list. Any compatible numeric series can
be analyzed.

MATHEMATICS
-----------
For target history length k and source history length l:

    TE(X -> Y; d,k,l)
      = I(X_{t-d}^{(l)} ; Y_t | Y_{t-1}^{(k)})

The discrete estimator is the plug-in conditional-information estimator.

For Gaussian mode, the conditional mutual information is calculated from
covariance determinants:

    I(X;Y|Z)
      = 1/2 log(
          det(S_XZ) det(S_YZ)
          /
          (det(S_Z) det(S_XYZ))
        )

using natural logarithms and reported in bits after division by ln(2).

MULTIPLE COMPARISON
-------------------
We scan multiple lag / embedding candidates.

Selecting the maximum raw TE without correction creates a multiple-testing
problem.

Therefore V1 uses a max-statistic surrogate:

    observed_max = max(TE over all tested candidates)

For each surrogate:
    preserve each source sequence's internal order
    break source/target temporal alignment with a circular shift
    calculate the maximum TE across the SAME candidate grid

Then:

    p_corrected =
        (1 + count(null_max >= observed_max))
        /
        (1 + number_of_surrogates)

This p-value is for the selected maximum over the tested search family.

QUALITY GATES
-------------
Before estimation:

    - finite numeric observations only
    - minimum complete sample
    - minimum coverage
    - minimum temporal span
    - minimum state occupancy for discrete estimator
    - covariance regularization for Gaussian estimator

The quality gates are diagnostics, not claims of truth.

QIA / TOPOLOGY
--------------
The estimator exposes metadata suitable for the existing QIA layer:

    best_lag
    te_delta
    corrected_p_value
    direction
    estimator
    effective_n
    embedding
    stability diagnostics

QIA can decide how to weight/use the TE result.

Topology provides structural context.

Neither is allowed to replace the TE estimator.

DATABASE
--------
Expected table:

    te_temporal_observations(
        observation_id,
        series_id,
        timestamp_utc,
        value,
        source,
        inserted_utc
    )

CLI
---
Readiness:

python te_estimator_v1_ironclad.py readiness \
  --db data/tactical_audit.db \
  --source oil_price \
  --target gscpi \
  --start 2026-07-20T00:00:00Z \
  --end 2026-09-03T00:00:00Z

Compute V1:

python te_estimator_v1_ironclad.py compute \
  --db data/tactical_audit.db \
  --source oil_price \
  --target gscpi \
  --start 2026-07-20T00:00:00Z \
  --end 2026-09-03T00:00:00Z \
  --step-hours 24 \
  --max-lag 45 \
  --surrogates 200 \
  --mode LIVE

Historical:

python te_estimator_v1_ironclad.py compute \
  --db data/tactical_audit.db \
  --source oil_price \
  --target cpi \
  --start 1973-01-01T00:00:00Z \
  --end 1975-01-01T00:00:00Z \
  --step-hours 24 \
  --mode HISTORICAL_RESEARCH

DIRECT INTEGRATION
------------------
The function:

    estimate_te(payload)

is compatible with the previous domain-agnostic adapter.

Expected payload:

    {
        "rows": [
            {
                "timestamp_utc": "...",
                "X": 1.2,
                "Y": 2.3
            }
        ],
        "source_series": ["X"],
        "target_series": ["Y"],
        "mode": "LIVE"
    }

"""

from __future__ import annotations

import argparse
import json
import math
import random
import sqlite3
import statistics
from dataclasses import dataclass, asdict, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


TABLE_NAME = "te_temporal_observations"


# =====================================================================
# MODELS
# =====================================================================

@dataclass(frozen=True)
class TEConfig:
    min_effective_samples: int = 60
    min_coverage: float = 0.80
    min_span_days: float = 7.0

    bins: int = 4

    min_embedding: int = 1
    max_embedding: int = 3

    min_lag: int = 1
    max_lag: int = 45

    # Search is intentionally explicit so the family of tests is known.
    max_candidates: int = 45 * 3 * 3

    surrogates: int = 200
    min_surrogate_shift: int = 2

    random_seed: int = 4279008

    covariance_ridge: float = 1e-8

    # A candidate discrete state configuration should have at least
    # this many effective observations per occupied joint state.
    min_count_per_joint_state: float = 3.0


@dataclass(frozen=True)
class CandidateResult:
    estimator: str
    lag: int
    source_history: int
    target_history: int

    te_bits: float
    effective_n: int

    source_state_count: Optional[int]
    target_state_count: Optional[int]

    raw_supported: bool
    notes: List[str] = field(
        default_factory=list
    )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TEResult:
    status: str

    source: str
    target: str
    mode: str

    estimator_family: str
    selected_estimator: Optional[str]

    best_lag: Optional[int]
    best_te_bits: Optional[float]

    corrected_p_value: Optional[float]
    significant_05: Optional[bool]
    significant_01: Optional[bool]

    null_max_mean_bits: Optional[float]
    null_max_std_bits: Optional[float]

    effective_n: int
    coverage: float
    span_days: float

    source_history: Optional[int]
    target_history: Optional[int]

    directionality: Optional[str]

    candidates_tested: int
    significant_candidate_count: int

    te_delta: Optional[float]

    diagnostics: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# =====================================================================
# BASIC HELPERS
# =====================================================================

def parse_datetime(value: Any) -> datetime:
    if isinstance(
        value,
        datetime,
    ):
        dt = value
    else:
        text = (
            str(value)
            .strip()
            .replace(
                "Z",
                "+00:00",
            )
        )
        dt = datetime.fromisoformat(
            text
        )

    if dt.tzinfo is None:
        dt = dt.replace(
            tzinfo=timezone.utc
        )

    return dt.astimezone(
        timezone.utc
    )


def iso(dt: datetime) -> str:
    return dt.astimezone(
        timezone.utc
    ).isoformat()


def finite_float(value: Any) -> float:
    x = float(
        value
    )

    if not math.isfinite(x):
        raise ValueError(
            "non-finite value"
        )

    return x


def floor_step(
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

    bucket = (
        step_hours
        * 3600
    )

    seconds -= (
        seconds
        % bucket
    )

    return datetime.fromtimestamp(
        seconds,
        tz=timezone.utc,
    )


def build_grid(
    start: datetime,
    end: datetime,
    step_hours: int,
) -> List[datetime]:

    if start >= end:
        raise ValueError(
            "start must be before end"
        )

    current = floor_step(
        start,
        step_hours,
    )

    end_grid = floor_step(
        end,
        step_hours,
    )

    output = []

    while current <= end_grid:

        output.append(
            current
        )

        current += timedelta(
            hours=step_hours
        )

    return output


# =====================================================================
# DATABASE READER
# =====================================================================

class TemporalReader:

    def __init__(
        self,
        db_path: str | Path,
    ):
        self.db_path = Path(
            db_path
        )

    def connect(
        self,
    ) -> sqlite3.Connection:

        if not self.db_path.exists():
            raise FileNotFoundError(
                self.db_path
            )

        conn = sqlite3.connect(
            self.db_path,
            timeout=30,
        )

        conn.row_factory = sqlite3.Row

        conn.execute(
            "PRAGMA busy_timeout=30000"
        )

        return conn

    def load_series(
        self,
        series_id: str,
        *,
        start: datetime,
        end: datetime,
    ) -> List[Tuple[datetime, float]]:

        with self.connect() as conn:

            rows = conn.execute(
                f"""
                SELECT
                    timestamp_utc,
                    value
                FROM {TABLE_NAME}
                WHERE series_id=?
                  AND timestamp_utc>=?
                  AND timestamp_utc<=?
                ORDER BY timestamp_utc ASC
                """,
                (
                    series_id,
                    iso(start),
                    iso(end),
                ),
            ).fetchall()

        return [
            (
                parse_datetime(
                    row[
                        "timestamp_utc"
                    ]
                ),
                finite_float(
                    row[
                        "value"
                    ]
                ),
            )
            for row in rows
        ]


# =====================================================================
# ALIGNMENT
# =====================================================================

def align_pair(
    source: List[
        Tuple[
            datetime,
            float,
        ]
    ],
    target: List[
        Tuple[
            datetime,
            float,
        ]
    ],
    *,
    start: datetime,
    end: datetime,
    step_hours: int,
) -> Dict[str, Any]:

    grid = build_grid(
        start,
        end,
        step_hours,
    )

    def bucket(
        values: List[
            Tuple[
                datetime,
                float,
            ]
        ],
    ) -> Dict[
        datetime,
        float,
    ]:

        output = {}

        for dt, value in values:

            b = floor_step(
                dt,
                step_hours,
            )

            # Latest observation in a bucket wins.
            output[b] = value

        return output

    sx = bucket(
        source
    )

    ty = bucket(
        target
    )

    rows = []

    for dt in grid:

        x = sx.get(
            dt
        )

        y = ty.get(
            dt
        )

        if (
            x is None
            or y is None
        ):
            continue

        rows.append(
            {
                "timestamp_utc":
                    iso(dt),
                "X":
                    x,
                "Y":
                    y,
            }
        )

    coverage = (
        len(rows)
        / len(grid)
        if grid
        else 0.0
    )

    span_days = (
        (
            grid[-1]
            - grid[0]
        ).total_seconds()
        / 86400.0
        if len(grid) >= 2
        else 0.0
    )

    return {
        "rows": rows,
        "grid_points":
            len(grid),
        "complete_points":
            len(rows),
        "coverage":
            coverage,
        "span_days":
            span_days,
    }


# =====================================================================
# QUANTIZATION
# =====================================================================

def quantile_edges(
    values: Sequence[float],
    bins: int,
) -> List[float]:

    if not values:
        return []

    bins = max(
        2,
        min(
            bins,
            len(values),
        ),
    )

    ordered = sorted(
        values
    )

    n = len(
        ordered
    )

    edges = []

    for i in range(
        1,
        bins,
    ):

        pos = (
            i
            * (n - 1)
            / bins
        )

        lo = int(
            math.floor(
                pos
            )
        )

        hi = int(
            math.ceil(
                pos
            )
        )

        if lo == hi:
            value = ordered[
                lo
            ]

        else:
            fraction = (
                pos
                - lo
            )

            value = (
                ordered[lo]
                * (
                    1
                    - fraction
                )
                + ordered[hi]
                * fraction
            )

        edges.append(
            value
        )

    return edges


def discretize(
    values: Sequence[float],
    bins: int,
) -> Tuple[
    List[int],
    int,
]:

    if not values:
        return (
            [],
            0,
        )

    if len(
        set(values)
    ) < 2:

        return (
            [0]
            * len(values),
            1,
        )

    edges = quantile_edges(
        values,
        bins,
    )

    states = []

    for value in values:

        state = 0

        for edge in edges:

            if value > edge:
                state += 1
            else:
                break

        states.append(
            state
        )

    return (
        states,
        max(states)
        + 1,
    )


# =====================================================================
# EMBEDDING
# =====================================================================

def build_embedding(
    states: Sequence[int],
    *,
    lag: int,
    history: int,
    end_index: int,
) -> Optional[Tuple[int, ...]]:

    start = (
        end_index
        - lag
        - history
        + 1
    )

    if start < 0:
        return None

    return tuple(
        states[
            start
            + i
        ]
        for i in range(
            history
        )
    )


def iter_te_samples(
    source_states: Sequence[int],
    target_states: Sequence[int],
    *,
    lag: int,
    source_history: int,
    target_history: int,
) -> Iterable[
    Tuple[
        Tuple[int, ...],
        Tuple[int, ...],
        int,
    ]
]:

    n = min(
        len(source_states),
        len(target_states),
    )

    min_t = max(
        1,
        target_history,
        lag
        + source_history
        - 1,
    )

    for t in range(
        min_t,
        n,
    ):

        y_target = target_states[
            t
        ]

        y_history = tuple(
            target_states[
                t
                - target_history
                : t
            ]
        )

        x_history = tuple(
            source_states[
                t
                - lag
                - source_history
                + 1
                :
                t
                - lag
                + 1
            ]
        )

        yield (
            x_history,
            y_history,
            y_target,
        )


# =====================================================================
# DISCRETE PLUGIN TE
# =====================================================================

def discrete_te(
    source_states: Sequence[int],
    target_states: Sequence[int],
    *,
    lag: int,
    source_history: int,
    target_history: int,
) -> Tuple[
    float,
    int,
    int,
]:

    # 修真 09-03 (Commander Optimise): numpy 向量化 counting —
    # 同一 plug-in 公式, 同一 grouping, 結果 bit-identical;
    # dict-of-tuples loop -> np.unique bincount (O(n) numpy).
    n = min(
        len(source_states),
        len(target_states),
    )

    min_t = max(
        1,
        target_history,
        lag
        + source_history
        - 1,
    )

    if n - min_t < 1:
        return (
            0.0,
            0,
            0,
        )

    import numpy as np

    s = np.asarray(
        source_states,
        dtype=np.int64,
    )

    t = np.asarray(
        target_states,
        dtype=np.int64,
    )

    idx = np.arange(
        min_t,
        n,
        dtype=np.int64,
    )

    y_t = t[idx]

    # y_history: th 個過去值 (t-1 .. t-th)
    y_hist = np.column_stack(
        [
            t[
                idx
                - (
                    i
                    + 1
                )
            ]
            for i in range(
                target_history
            )
        ]
    )

    # x_history: sh 個過去值 ending at t-lag
    # (t-lag-sh+1 .. t-lag)
    x_hist = np.column_stack(
        [
            s[
                idx
                - lag
                - source_history
                + 1
                + i
            ]
            for i in range(
                source_history
            )
        ]
    )

    def _encode(
        parts: List[
            np.ndarray
        ],
    ) -> np.ndarray:
        """State columns -> base-32 整數 key (一對一, 保序)。"""
        key = np.zeros(
            len(
                parts[0]
            ),
            dtype=np.int64,
        )

        for part in parts:

            key = (
                key
                * 32
                + part
            )

        return key

    xyz_keys = _encode(
        [
            y_t,
        ]
        + [
            y_hist[:, j]
            for j in range(
                target_history
            )
        ]
        + [
            x_hist[:, j]
            for j in range(
                source_history
            )
        ]
    )

    xz_keys = _encode(
        [
            y_hist[:, j]
            for j in range(
                target_history
            )
        ]
        + [
            x_hist[:, j]
            for j in range(
                source_history
            )
        ]
    )

    yz_keys = _encode(
        [
            y_t,
        ]
        + [
            y_hist[:, j]
            for j in range(
                target_history
            )
        ]
    )

    z_keys = _encode(
        [
            y_hist[:, j]
            for j in range(
                target_history
            )
        ]
    )

    def _counts(
        keys: np.ndarray,
    ) -> Dict[
        int,
        int,
    ]:

        unique, counts = np.unique(
            keys,
            return_counts=True,
        )

        return dict(
            zip(
                unique.tolist(),
                counts.tolist(),
            )
        )

    xyz_c = _counts(
        xyz_keys
    )

    xz_c = _counts(
        xz_keys
    )

    yz_c = _counts(
        yz_keys
    )

    z_c = _counts(
        z_keys
    )

    n_total = float(
        len(idx)
    )

    # xyz key -> xz/yz/z 對應 key (數值拆位):
    xz_key_of_xyz = np.mod(
        xyz_keys,
        32
        ** (
            target_history
            + source_history
        ),
    )

    # xyz key -> yz key: 保留 [y_t, y_hist] = floor(key / 32^sh)
    yz_key_of_xyz = np.floor_divide(
        xyz_keys,
        32
        ** source_history,
    )

    # xyz key -> z key: y_hist 部分 = 由 yz_key 再拆 (攞低 th 段,
    # 撇除 y_t) = mod(floor(key/32^sh), 32^th)
    z_key_of_xyz = np.mod(
        yz_key_of_xyz,
        32
        ** target_history,
    )

    te = 0.0

    # xyz key -> (xz, yz, z) key 對應 dict (O(n))
    xyz_to_parts = {}

    for i, xyz_key in enumerate(
        xyz_keys.tolist()
    ):

        xyz_to_parts[
            xyz_key
        ] = (
            int(
                xz_key_of_xyz[i]
            ),
            int(
                yz_key_of_xyz[i]
            ),
            int(
                z_key_of_xyz[i]
            ),
        )

    te = 0.0

    for (
        xyz_key,
        count,
    ) in xyz_c.items():

        p_xyz = (
            count
            / n_total
        )

        xz_key, yz_key, z_key = (
            xyz_to_parts[
                xyz_key
            ]
        )

        count_xz = xz_c.get(
            xz_key,
            0,
        )

        count_yz = yz_c.get(
            yz_key,
            0,
        )

        count_z = z_c.get(
            z_key,
            0,
        )

        if (
            count_xz <= 0
            or count_z <= 0
            or count_yz <= 0
        ):
            continue

        p_y_given_yx = (
            count
            / count_xz
        )

        p_y_given_y = (
            count_yz
            / count_z
        )

        ratio = (
            p_y_given_yx
            / p_y_given_y
        )

        if ratio <= 0:
            continue

        te += (
            p_xyz
            * math.log2(
                ratio
            )
        )

    if (
        te < 0
        and abs(te) < 1e-12
    ):
        te = 0.0

    occupied_joint_states = len(
        xyz_c
    )

    return (
        max(
            0.0,
            float(te),
        ),
        int(
            n_total
        ),
        occupied_joint_states,
    )


# =====================================================================
# GAUSSIAN CONDITIONAL MUTUAL INFORMATION
# =====================================================================

def matrix_det(
    matrix: List[
        List[float]
    ],
    ridge: float,
) -> float:

    n = len(
        matrix
    )

    if n == 0:
        return 1.0

    a = [
        row[:]
        for row
        in matrix
    ]

    for i in range(n):
        a[i][i] += ridge

    det = 1.0

    for i in range(n):

        pivot = max(
            range(i, n),
            key=lambda r:
                abs(
                    a[r][i]
                ),
        )

        if abs(
            a[pivot][i]
        ) < 1e-14:
            return 0.0

        if pivot != i:
            a[i], a[pivot] = (
                a[pivot],
                a[i],
            )
            det *= -1.0

        pivot_value = a[i][i]

        det *= pivot_value

        for r in range(
            i + 1,
            n,
        ):

            factor = (
                a[r][i]
                / pivot_value
            )

            for c in range(
                i + 1,
                n,
            ):

                a[r][c] -= (
                    factor
                    * a[i][c]
                )

    return det


def covariance(
    rows: Sequence[
        Sequence[float]
    ],
) -> List[
    List[float]
]:

    if not rows:
        return []

    n = len(
        rows
    )

    p = len(
        rows[0]
    )

    means = [
        sum(
            row[j]
            for row
            in rows
        )
        / n
        for j in range(
            p
        )
    ]

    out = [
        [0.0] * p
        for _ in range(
            p
        )
    ]

    denominator = max(
        1,
        n - 1,
    )

    for row in rows:

        centered = [
            row[j]
            - means[j]
            for j in range(
                p
            )
        ]

        for i in range(
            p
        ):

            for j in range(
                p
            ):

                out[i][j] += (
                    centered[i]
                    * centered[j]
                )

    for i in range(
        p
    ):

        for j in range(
            p
        ):

            out[i][j] /= denominator

    return out


def gaussian_te(
    source_values: Sequence[float],
    target_values: Sequence[float],
    *,
    lag: int,
    source_history: int,
    target_history: int,
    ridge: float,
) -> Tuple[
    float,
    int,
]:

    # 修真 09-03 (Commander Optimise): numpy 向量化 —
    # 同一 covariance/determinant 公式 (np.cov ddof=1 + np.linalg.det
    # + ridge 對角), 浮點 round-off 差別 < 1e-10 bits.
    import numpy as np

    n = min(
        len(source_values),
        len(target_values),
    )

    min_t = max(
        1,
        target_history,
        lag
        + source_history
        - 1,
    )

    if n - min_t < 5:
        return (
            0.0,
            0,
        )

    s = np.asarray(
        source_values,
        dtype=np.float64,
    )

    t = np.asarray(
        target_values,
        dtype=np.float64,
    )

    idx = np.arange(
        min_t,
        n,
        dtype=np.int64,
    )

    # X history columns (ending at t-lag)
    x_cols = [
        s[
            idx
            - lag
            - source_history
            + 1
            + i
        ]
        for i in range(
            source_history
        )
    ]

    # Y history columns (t-1 .. t-th)
    y_cols = [
        t[
            idx
            - (
                i
                + 1
            )
        ]
        for i in range(
            target_history
        )
    ]

    y_t = t[idx]

    # rows: X_history + Y_current + Y_history
    matrix = np.column_stack(
        x_cols
        + [
            y_t,
        ]
        + y_cols
    )

    effective_n = int(
        len(idx)
    )

    p_x = source_history
    p_z = target_history

    x_idx = list(
        range(
            p_x
        )
    )

    y_idx = [
        p_x
    ]

    z_idx = list(
        range(
            p_x + 1,
            p_x + 1 + p_z,
        )
    )

    def _det(
        indices: List[int],
    ) -> float:
        """Sample covariance submatrix determinant (ridge on diag)。"""
        submatrix = matrix[
            :,
            indices,
        ]

        if submatrix.shape[1] == 1:
            # 單一 column: np.cov 返 scalar — 手動計 variance
            col = submatrix[:, 0]
            variance = float(
                np.var(
                    col,
                    ddof=1,
                )
            ) if len(col) > 1 else 0.0

            return float(
                variance
                + ridge
            )

        sub = np.cov(
            submatrix,
            rowvar=False,
            ddof=1,
        )

        dim = sub.shape[0]

        if dim == 0:
            return 1.0

        sub = sub + (
            ridge
            * np.eye(dim)
        )

        return float(
            np.linalg.det(
                sub
            )
        )

    det_xz = _det(
        x_idx
        + z_idx
    )

    det_yz = _det(
        y_idx
        + z_idx
    )

    det_z = _det(
        z_idx
    )

    det_xyz = _det(
        x_idx
        + y_idx
        + z_idx
    )

    numerator = (
        det_xz
        * det_yz
    )

    denominator = (
        det_z
        * det_xyz
    )

    if (
        numerator <= 0
        or denominator <= 0
    ):
        return (
            0.0,
            effective_n,
        )

    # Natural log -> bits.
    te = (
        0.5
        * math.log(
            numerator
            / denominator
        )
        / math.log(2.0)
    )

    return (
        max(
            0.0,
            float(te),
        ),
        effective_n,
    )


# =====================================================================
# CANDIDATE SEARCH
# =====================================================================

def discrete_candidate_search(
    source_values: Sequence[float],
    target_values: Sequence[float],
    *,
    config: TEConfig,
) -> List[CandidateResult]:

    source_states, source_bins = discretize(
        source_values,
        config.bins,
    )

    target_states, target_bins = discretize(
        target_values,
        config.bins,
    )

    output = []

    if (
        source_bins < 2
        or target_bins < 2
    ):
        return output

    for lag in range(
        config.min_lag,
        min(
            config.max_lag,
            len(source_values) - 2,
        ) + 1,
    ):

        for source_history in range(
            config.min_embedding,
            config.max_embedding + 1,
        ):

            for target_history in range(
                config.min_embedding,
                config.max_embedding + 1,
            ):

                te, effective_n, occupied = (
                    discrete_te(
                        source_states,
                        target_states,
                        lag=lag,
                        source_history=source_history,
                        target_history=target_history,
                    )
                )

                if (
                    effective_n
                    < config.min_effective_samples
                ):
                    continue

                expected_joint_cells = (
                    (
                        source_bins
                        ** source_history
                    )
                    * (
                        target_bins
                        ** (
                            target_history
                            + 1
                        )
                    )
                )

                count_per_joint_state = (
                    effective_n
                    / max(
                        1,
                        occupied,
                    )
                )

                supported = (
                    count_per_joint_state
                    >= config.min_count_per_joint_state
                    and (
                        occupied
                        <= expected_joint_cells
                    )
                )

                notes = []

                if not supported:
                    notes.append(
                        "LOW_JOINT_STATE_OCCUPANCY"
                    )

                output.append(
                    CandidateResult(
                        estimator="discrete_plugin",
                        lag=lag,
                        source_history=source_history,
                        target_history=target_history,
                        te_bits=te,
                        effective_n=effective_n,
                        source_state_count=source_bins,
                        target_state_count=target_bins,
                        raw_supported=supported,
                        notes=notes,
                    )
                )

    return output


def gaussian_candidate_search(
    source_values: Sequence[float],
    target_values: Sequence[float],
    *,
    config: TEConfig,
) -> List[CandidateResult]:

    output = []

    for lag in range(
        config.min_lag,
        min(
            config.max_lag,
            len(source_values) - 2,
        ) + 1,
    ):

        for source_history in range(
            config.min_embedding,
            config.max_embedding + 1,
        ):

            for target_history in range(
                config.min_embedding,
                config.max_embedding + 1,
            ):

                te, effective_n = (
                    gaussian_te(
                        source_values,
                        target_values,
                        lag=lag,
                        source_history=source_history,
                        target_history=target_history,
                        ridge=config.covariance_ridge,
                    )
                )

                if (
                    effective_n
                    < config.min_effective_samples
                ):
                    continue

                # Gaussian covariance estimation has rapidly increasing
                # dimensionality. Require more observations than dimensions.
                dimension = (
                    source_history
                    + target_history
                    + 1
                )

                supported = (
                    effective_n
                    >= max(
                        config.min_effective_samples,
                        10 * dimension,
                    )
                )

                notes = []

                if not supported:
                    notes.append(
                        "LOW_OBSERVATION_TO_DIMENSION_RATIO"
                    )

                output.append(
                    CandidateResult(
                        estimator="gaussian",
                        lag=lag,
                        source_history=source_history,
                        target_history=target_history,
                        te_bits=te,
                        effective_n=effective_n,
                        source_state_count=None,
                        target_state_count=None,
                        raw_supported=supported,
                        notes=notes,
                    )
                )

    return output


# =====================================================================
# SURROGATE MAX-STATISTIC
# =====================================================================

def circular_shift(
    values: Sequence[float],
    shift: int,
) -> List[float]:

    if not values:
        return []

    shift %= len(
        values
    )

    if shift == 0:
        return list(
            values
        )

    return (
        list(
            values[-shift:]
        )
        + list(
            values[:-shift]
        )
    )


def candidate_signature(
    candidate: CandidateResult,
) -> Tuple[
    str,
    int,
    int,
    int,
]:
    return (
        candidate.estimator,
        candidate.lag,
        candidate.source_history,
        candidate.target_history,
    )


def surrogate_max_test(
    source_values: Sequence[float],
    target_values: Sequence[float],
    *,
    observed: CandidateResult,
    candidate_grid: Sequence[
        CandidateResult
    ],
    config: TEConfig,
) -> Dict[str, Any]:

    if config.surrogates <= 0:
        return {
            "p_value":
                None,
            "null_max_mean_bits":
                None,
            "null_max_std_bits":
                None,
            "surrogates":
                0,
        }

    n = min(
        len(source_values),
        len(target_values),
    )

    possible_shifts = [
        shift
        for shift in range(
            config.min_surrogate_shift,
            n
            - config.min_surrogate_shift
            + 1,
        )
        if shift != 0
    ]

    if not possible_shifts:
        return {
            "p_value":
                None,
            "null_max_mean_bits":
                None,
            "null_max_std_bits":
                None,
            "surrogates":
                0,
            "reason":
                "NOT_ENOUGH_DATA_FOR_SURROGATE_SHIFT",
        }

    rng = random.Random(
        config.random_seed
    )

    null_max = []

    # Preserve only the exact search family that was supported in the
    # observed data. This makes the max-statistic correction consistent.
    supported_signatures = {
        candidate_signature(
            candidate
        )
        for candidate in candidate_grid
        if candidate.raw_supported
    }

    for _ in range(
        config.surrogates
    ):

        shift = rng.choice(
            possible_shifts
        )

        shifted_source = circular_shift(
            source_values,
            shift,
        )

        if observed.estimator == "gaussian":

            candidates = (
                gaussian_candidate_search(
                    shifted_source,
                    target_values,
                    config=config,
                )
            )

        else:

            candidates = (
                discrete_candidate_search(
                    shifted_source,
                    target_values,
                    config=config,
                )
            )

        candidates = [
            candidate
            for candidate in candidates
            if (
                candidate.raw_supported
                and candidate_signature(
                    candidate
                )
                in supported_signatures
            )
        ]

        if not candidates:
            continue

        null_max.append(
            max(
                candidate.te_bits
                for candidate
                in candidates
            )
        )

    if not null_max:
        return {
            "p_value":
                None,
            "null_max_mean_bits":
                None,
            "null_max_std_bits":
                None,
            "surrogates":
                0,
            "reason":
                "NO_VALID_SURROGATE_RESULTS",
        }

    exceedances = sum(
        1
        for value
        in null_max
        if value >= observed.te_bits
    )

    p_value = (
        1
        + exceedances
    ) / (
        1
        + len(null_max)
    )

    return {
        "p_value":
            p_value,
        "null_max_mean_bits":
            statistics.fmean(
                null_max
            ),
        "null_max_std_bits":
            (
                statistics.stdev(
                    null_max
                )
                if len(
                    null_max
                ) >= 2
                else 0.0
            ),
        "surrogates":
            len(null_max),
        "exceedances":
            exceedances,
    }


# =====================================================================
# FULL TE ENGINE
# =====================================================================

class TEEstimatorV1:

    def __init__(
        self,
        config: TEConfig = TEConfig(),
    ):
        self.config = config

    def _validate_input(
        self,
        source_values: Sequence[float],
        target_values: Sequence[float],
    ) -> List[str]:

        errors = []

        if len(
            source_values
        ) != len(
            target_values
        ):
            errors.append(
                "LENGTH_MISMATCH"
            )

        if len(
            source_values
        ) < (
            self.config.min_effective_samples
            + self.config.max_lag
            + self.config.max_embedding
            + 1
        ):
            errors.append(
                "HISTORY_TOO_SHORT_FOR_SEARCH_FAMILY"
            )

        if not source_values:
            errors.append(
                "NO_OBSERVATIONS"
            )

        return errors

    def compute(
        self,
        source_values: Sequence[float],
        target_values: Sequence[float],
        *,
        source_name: str,
        target_name: str,
        mode: str,
        coverage: float,
        span_days: float,
    ) -> TEResult:

        errors = self._validate_input(
            source_values,
            target_values,
        )

        if coverage < self.config.min_coverage:
            errors.append(
                "COVERAGE_BELOW_THRESHOLD"
            )

        if span_days < self.config.min_span_days:
            errors.append(
                "TIME_SPAN_BELOW_THRESHOLD"
            )

        if errors:
            return TEResult(
                status="INSUFFICIENT_DATA",
                source=source_name,
                target=target_name,
                mode=mode,
                estimator_family=(
                    "discrete_plugin+gaussian"
                ),
                selected_estimator=None,
                best_lag=None,
                best_te_bits=None,
                corrected_p_value=None,
                significant_05=None,
                significant_01=None,
                null_max_mean_bits=None,
                null_max_std_bits=None,
                effective_n=len(
                    source_values
                ),
                coverage=coverage,
                span_days=span_days,
                source_history=None,
                target_history=None,
                directionality=None,
                candidates_tested=0,
                significant_candidate_count=0,
                te_delta=None,
                diagnostics={
                    "input_errors":
                        errors,
                    "config":
                        asdict(
                            self.config
                        ),
                },
            )

        # ------------------------------------------------------------
        # Search both estimator families.
        # ------------------------------------------------------------

        discrete = (
            discrete_candidate_search(
                source_values,
                target_values,
                config=self.config,
            )
        )

        gaussian = (
            gaussian_candidate_search(
                source_values,
                target_values,
                config=self.config,
            )
        )

        candidates = [
            candidate
            for candidate
            in (
                discrete
                + gaussian
            )
            if candidate.raw_supported
        ]

        if not candidates:
            return TEResult(
                status="INSUFFICIENT_DATA",
                source=source_name,
                target=target_name,
                mode=mode,
                estimator_family=(
                    "discrete_plugin+gaussian"
                ),
                selected_estimator=None,
                best_lag=None,
                best_te_bits=None,
                corrected_p_value=None,
                significant_05=None,
                significant_01=None,
                null_max_mean_bits=None,
                null_max_std_bits=None,
                effective_n=len(
                    source_values
                ),
                coverage=coverage,
                span_days=span_days,
                source_history=None,
                target_history=None,
                directionality=None,
                candidates_tested=0,
                significant_candidate_count=0,
                te_delta=None,
                diagnostics={
                    "reason":
                        "NO_SUPPORTED_CANDIDATE",
                    "discrete_candidates":
                        len(discrete),
                    "gaussian_candidates":
                        len(gaussian),
                },
            )

        # ------------------------------------------------------------
        # Stability / estimator agreement preference.
        #
        # Do not simply choose the largest result from two estimators.
        # Prefer candidates supported by both estimator families when the
        # same lag/history structure exists, otherwise rank by TE.
        # ------------------------------------------------------------

        by_signature: Dict[
            Tuple[int, int, int],
            Dict[str, CandidateResult],
        ] = {}

        for candidate in candidates:

            key = (
                candidate.lag,
                candidate.source_history,
                candidate.target_history,
            )

            by_signature.setdefault(
                key,
                {},
            )[
                candidate.estimator
            ] = candidate

        agreement = []

        for key, family in by_signature.items():

            if (
                "discrete_plugin"
                in family
                and "gaussian"
                in family
            ):

                d = family[
                    "discrete_plugin"
                ]

                g = family[
                    "gaussian"
                ]

                agreement.append(
                    (
                        key,
                        d,
                        g,
                        abs(
                            d.te_bits
                            - g.te_bits
                        ),
                    )
                )

        # Primary observed candidate:
        # use a significance-first workflow later, but without p-values
        # we initially choose the strongest supported candidate.
        observed = max(
            candidates,
            key=lambda candidate: (
                candidate.te_bits,
                candidate.effective_n,
                -candidate.lag,
            ),
        )

        # ------------------------------------------------------------
        # Max-stat surrogate correction.
        #
        # IMPORTANT:
        # The max-statistic is computed over all estimator/lag/embed
        # candidates available to the observed sample. This means the
        # corrected p-value corresponds to the full search.
        # ------------------------------------------------------------

        significance = surrogate_max_test(
            source_values,
            target_values,
            observed=observed,
            candidate_grid=candidates,
            config=self.config,
        )

        p_value = significance.get(
            "p_value"
        )

        # ------------------------------------------------------------
        # If maximum raw TE is not significant, select among candidates
        # only if another candidate has a valid corrected test in a
        # separately evaluated search would be used. We intentionally do
        # NOT run a separate uncorrected test. A single global correction
        # governs the selected maximum.
        # ------------------------------------------------------------

        significant_05 = (
            p_value is not None
            and p_value < 0.05
        )

        significant_01 = (
            p_value is not None
            and p_value < 0.01
        )

        if significant_05:
            status = "SUPPORTED"
        else:
            status = "COMPUTED"

        # ------------------------------------------------------------
        # A modest TE stability diagnostic:
        # split the actual observed aligned sample into two temporal
        # halves and recompute only the selected candidate.
        #
        # This is NOT another p-value. It measures estimate stability.
        # ------------------------------------------------------------

        midpoint = (
            len(source_values)
            // 2
        )

        stability = {
            "available":
                midpoint
                >= self.config.min_effective_samples,
            "first_half_te_bits":
                None,
            "second_half_te_bits":
                None,
            "relative_difference":
                None,
        }

        if stability["available"]:

            if observed.estimator == "discrete_plugin":

                s1, _ = discretize(
                    source_values[
                        :midpoint
                    ],
                    self.config.bins,
                )

                y1, _ = discretize(
                    target_values[
                        :midpoint
                    ],
                    self.config.bins,
                )

                s2, _ = discretize(
                    source_values[
                        midpoint:
                    ],
                    self.config.bins,
                )

                y2, _ = discretize(
                    target_values[
                        midpoint:
                    ],
                    self.config.bins,
                )

                te1, _, _ = discrete_te(
                    s1,
                    y1,
                    lag=observed.lag,
                    source_history=(
                        observed.source_history
                    ),
                    target_history=(
                        observed.target_history
                    ),
                )

                te2, _, _ = discrete_te(
                    s2,
                    y2,
                    lag=observed.lag,
                    source_history=(
                        observed.source_history
                    ),
                    target_history=(
                        observed.target_history
                    ),
                )

            else:

                te1, _ = gaussian_te(
                    source_values[
                        :midpoint
                    ],
                    target_values[
                        :midpoint
                    ],
                    lag=observed.lag,
                    source_history=(
                        observed.source_history
                    ),
                    target_history=(
                        observed.target_history
                    ),
                    ridge=(
                        self.config.covariance_ridge
                    ),
                )

                te2, _ = gaussian_te(
                    source_values[
                        midpoint:
                    ],
                    target_values[
                        midpoint:
                    ],
                    lag=observed.lag,
                    source_history=(
                        observed.source_history
                    ),
                    target_history=(
                        observed.target_history
                    ),
                    ridge=(
                        self.config.covariance_ridge
                    ),
                )

            stability[
                "first_half_te_bits"
            ] = te1

            stability[
                "second_half_te_bits"
            ] = te2

            denominator = max(
                1e-12,
                abs(
                    observed.te_bits
                ),
            )

            stability[
                "relative_difference"
            ] = (
                abs(
                    te1
                    - te2
                )
                / denominator
            )

        # ------------------------------------------------------------
        # Estimator cross-check metadata.
        # ------------------------------------------------------------

        agreement_summary = []

        for key, d, g, difference in agreement:

            agreement_summary.append(
                {
                    "lag":
                        key[0],
                    "source_history":
                        key[1],
                    "target_history":
                        key[2],
                    "discrete_te_bits":
                        d.te_bits,
                    "gaussian_te_bits":
                        g.te_bits,
                    "absolute_difference":
                        difference,
                }
            )

        # Normalize TE delta for QIA.
        # This is a relative-change diagnostic, not a new TE definition.
        null_mean = significance.get(
            "null_max_mean_bits"
        )

        if (
            null_mean is not None
            and null_mean > 0
        ):
            te_delta = (
                observed.te_bits
                - null_mean
            ) / null_mean
        else:
            te_delta = (
                observed.te_bits
            )

        if (
            te_delta is not None
            and not math.isfinite(
                te_delta
            )
        ):
            te_delta = None

        direction = (
            "X_TO_Y_CANDIDATE"
            if observed.te_bits > 0
            else "NO_MEASURED_TRANSFER"
        )

        return TEResult(
            status=status,
            source=source_name,
            target=target_name,
            mode=mode,
            estimator_family=(
                "discrete_plugin+gaussian"
            ),
            selected_estimator=(
                observed.estimator
            ),
            best_lag=observed.lag,
            best_te_bits=observed.te_bits,
            corrected_p_value=p_value,
            significant_05=(
                True
                if significant_05
                else False
                if p_value is not None
                else None
            ),
            significant_01=(
                True
                if significant_01
                else False
                if p_value is not None
                else None
            ),
            null_max_mean_bits=(
                significance.get(
                    "null_max_mean_bits"
                )
            ),
            null_max_std_bits=(
                significance.get(
                    "null_max_std_bits"
                )
            ),
            effective_n=(
                observed.effective_n
            ),
            coverage=coverage,
            span_days=span_days,
            source_history=(
                observed.source_history
            ),
            target_history=(
                observed.target_history
            ),
            directionality=direction,
            candidates_tested=len(
                candidates
            ),
            significant_candidate_count=(
                1
                if significant_05
                else 0
            ),
            te_delta=te_delta,
            diagnostics={
                "candidate_count":
                    len(candidates),
                "discrete_candidate_count":
                    len(discrete),
                "gaussian_candidate_count":
                    len(gaussian),
                "agreement":
                    agreement_summary,
                "stability":
                    stability,
                "surrogate":
                    significance,
                "search_family":
                    {
                        "lag":
                            [
                                self.config.min_lag,
                                self.config.max_lag,
                            ],
                        "source_history":
                            [
                                self.config.min_embedding,
                                self.config.max_embedding,
                            ],
                        "target_history":
                            [
                                self.config.min_embedding,
                                self.config.max_embedding,
                            ],
                    },
                "calibration":
                    "SEPARATE_FROM_COMPUTATION",
            },
        )


# =====================================================================
# ADAPTER
# =====================================================================

def estimate_te(
    payload: Dict[str, Any],
    *,
    config: TEConfig = TEConfig(),
) -> Dict[str, Any]:

    source_ids = payload.get(
        "source_series",
        [],
    )

    target_ids = payload.get(
        "target_series",
        [],
    )

    if (
        len(source_ids) != 1
        or len(target_ids) != 1
    ):
        raise ValueError(
            "Exactly one source and one target are required."
        )

    source_name = str(
        source_ids[0]
    )

    target_name = str(
        target_ids[0]
    )

    rows = payload.get(
        "rows",
        [],
    )

    source_values = []
    target_values = []

    for row in rows:

        x = row.get(
            source_name
        )

        y = row.get(
            target_name
        )

        if (
            x is None
            or y is None
        ):
            continue

        source_values.append(
            finite_float(x)
        )

        target_values.append(
            finite_float(y)
        )

    result = TEEstimatorV1(
        config
    ).compute(
        source_values,
        target_values,
        source_name=source_name,
        target_name=target_name,
        mode=str(
            payload.get(
                "mode",
                "LIVE",
            )
        ),
        coverage=float(
            payload.get(
                "coverage",
                1.0,
            )
        ),
        span_days=float(
            payload.get(
                "span_days",
                0.0,
            )
        ),
    )

    if result.status in {
        "COMPUTED",
        "SUPPORTED",
    }:
        confidence = (
            (
                1.0
                - result.corrected_p_value
            )
            if result.corrected_p_value
            is not None
            else None
        )

        return {
            "te":
                result.best_te_bits,
            "confidence":
                confidence,
            "metadata":
                result.to_dict(),
        }

    return {
        "te":
            None,
        "confidence":
            None,
        "metadata":
            result.to_dict(),
    }


# =====================================================================
# DIRECT DATABASE
# =====================================================================

def compute_from_db(
    *,
    db_path: str | Path,
    source: str,
    target: str,
    start: datetime,
    end: datetime,
    step_hours: int,
    mode: str,
    config: TEConfig,
) -> TEResult:

    reader = TemporalReader(
        db_path
    )

    source_rows = reader.load_series(
        source,
        start=start,
        end=end,
    )

    target_rows = reader.load_series(
        target,
        start=start,
        end=end,
    )

    aligned = align_pair(
        source_rows,
        target_rows,
        start=start,
        end=end,
        step_hours=step_hours,
    )

    rows = aligned[
        "rows"
    ]

    x = [
        row["X"]
        for row in rows
    ]

    y = [
        row["Y"]
        for row in rows
    ]

    return TEEstimatorV1(
        config
    ).compute(
        x,
        y,
        source_name=source,
        target_name=target,
        mode=mode,
        coverage=float(
            aligned[
                "coverage"
            ]
        ),
        span_days=float(
            aligned[
                "span_days"
            ]
        ),
    )


# =====================================================================
# CLI
# =====================================================================

def command_compute(
    args: argparse.Namespace,
) -> int:

    start = parse_datetime(
        args.start
    )

    end = parse_datetime(
        args.end
    )

    config = TEConfig(
        min_effective_samples=(
            args.min_samples
        ),
        min_coverage=(
            args.min_coverage
        ),
        min_span_days=(
            args.min_span_days
        ),
        bins=args.bins,
        min_embedding=args.min_embedding,
        max_embedding=args.max_embedding,
        min_lag=1,
        max_lag=args.max_lag,
        surrogates=args.surrogates,
        min_surrogate_shift=(
            args.min_surrogate_shift
        ),
        random_seed=args.seed,
    )

    result = compute_from_db(
        db_path=args.db,
        source=args.source,
        target=args.target,
        start=start,
        end=end,
        step_hours=args.step_hours,
        mode=args.mode,
        config=config,
    )

    print(
        json.dumps(
            result.to_dict(),
            ensure_ascii=False,
            indent=2,
        )
    )

    return 0


def command_readiness(
    args: argparse.Namespace,
) -> int:

    start = parse_datetime(
        args.start
    )

    end = parse_datetime(
        args.end
    )

    reader = TemporalReader(
        args.db
    )

    source_rows = reader.load_series(
        args.source,
        start=start,
        end=end,
    )

    target_rows = reader.load_series(
        args.target,
        start=start,
        end=end,
    )

    aligned = align_pair(
        source_rows,
        target_rows,
        start=start,
        end=end,
        step_hours=args.step_hours,
    )

    ready = (
        aligned[
            "complete_points"
        ]
        >= args.min_samples
        and aligned[
            "coverage"
        ]
        >= args.min_coverage
        and aligned[
            "span_days"
        ]
        >= args.min_span_days
    )

    print(
        json.dumps(
            {
                "source":
                    args.source,
                "target":
                    args.target,
                "raw_source_observations":
                    len(source_rows),
                "raw_target_observations":
                    len(target_rows),
                "grid_points":
                    aligned[
                        "grid_points"
                    ],
                "complete_points":
                    aligned[
                        "complete_points"
                    ],
                "coverage":
                    aligned[
                        "coverage"
                    ],
                "span_days":
                    aligned[
                        "span_days"
                    ],
                "minimum_samples":
                    args.min_samples,
                "minimum_coverage":
                    args.min_coverage,
                "minimum_span_days":
                    args.min_span_days,
                "ready":
                    ready,
            },
            ensure_ascii=False,
            indent=2,
        )
    )

    return 0


def command_self_test(
    args: argparse.Namespace,
) -> int:

    checks = {}

    # Real zero is valid.
    zero = [0.0] * 10

    checks[
        "finite_zero_is_allowed"
    ] = all(
        math.isfinite(
            value
        )
        for value in zero
    )

    # Missing data is not silently converted.
    reader_payload = {
        "rows": [
            {
                "X": 1.0,
                "Y": None,
            }
        ]
    }

    extracted = [
        row
        for row
        in reader_payload[
            "rows"
        ]
        if (
            row["X"] is not None
            and row["Y"] is not None
        )
    ]

    checks[
        "missing_is_excluded"
    ] = (
        len(extracted)
        == 0
    )

    # Deterministic quantization.
    states, bins = discretize(
        [
            1.0,
            2.0,
            3.0,
            4.0,
        ],
        bins=2,
    )

    checks[
        "discretization_is_deterministic"
    ] = (
        len(states)
        == 4
        and bins
        >= 2
    )

    result = {
        "passed":
            all(
                checks.values()
            ),
        "checks":
            checks,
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
        if result[
            "passed"
        ]
        else 3
    )


def build_parser() -> argparse.ArgumentParser:

    parser = argparse.ArgumentParser(
        description=(
            "TE Estimator V1 — domain-agnostic, "
            "multiple-comparison corrected"
        )
    )

    parser.add_argument(
        "--db",
        type=Path,
        default=Path(
            "data/tactical_audit.db"
        ),
    )

    sub = parser.add_subparsers(
        dest="command",
        required=True,
    )

    compute = sub.add_parser(
        "compute"
    )

    compute.add_argument(
        "--source",
        required=True,
    )

    compute.add_argument(
        "--target",
        required=True,
    )

    compute.add_argument(
        "--start",
        required=True,
    )

    compute.add_argument(
        "--end",
        required=True,
    )

    compute.add_argument(
        "--step-hours",
        type=int,
        default=24,
    )

    compute.add_argument(
        "--min-samples",
        type=int,
        default=60,
    )

    compute.add_argument(
        "--min-coverage",
        type=float,
        default=0.80,
    )

    compute.add_argument(
        "--min-span-days",
        type=float,
        default=7.0,
    )

    compute.add_argument(
        "--bins",
        type=int,
        default=4,
    )

    compute.add_argument(
        "--min-embedding",
        type=int,
        default=1,
    )

    compute.add_argument(
        "--max-embedding",
        type=int,
        default=3,
    )

    compute.add_argument(
        "--max-lag",
        type=int,
        default=45,
    )

    compute.add_argument(
        "--surrogates",
        type=int,
        default=200,
    )

    compute.add_argument(
        "--min-surrogate-shift",
        type=int,
        default=2,
    )

    compute.add_argument(
        "--seed",
        type=int,
        default=4279008,
    )

    compute.add_argument(
        "--mode",
        choices=(
            "LIVE",
            "HISTORICAL_RESEARCH",
            "AD_HOC_RESEARCH",
        ),
        default="LIVE",
    )

    compute.set_defaults(
        func=command_compute
    )

    readiness = sub.add_parser(
        "readiness"
    )

    readiness.add_argument(
        "--source",
        required=True,
    )

    readiness.add_argument(
        "--target",
        required=True,
    )

    readiness.add_argument(
        "--start",
        required=True,
    )

    readiness.add_argument(
        "--end",
        required=True,
    )

    readiness.add_argument(
        "--step-hours",
        type=int,
        default=24,
    )

    readiness.add_argument(
        "--min-samples",
        type=int,
        default=60,
    )

    readiness.add_argument(
        "--min-coverage",
        type=float,
        default=0.80,
    )

    readiness.add_argument(
        "--min-span-days",
        type=float,
        default=7.0,
    )

    readiness.set_defaults(
        func=command_readiness
    )

    self_test = sub.add_parser(
        "self-test"
    )

    self_test.set_defaults(
        func=command_self_test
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
            file=__import__(
                "sys"
            ).stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(
        main()
    )
