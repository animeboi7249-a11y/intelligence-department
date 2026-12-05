
#!/usr/bin/env python3
"""
wm_signal_convergence.py
========================

Signal convergence / report selection layer for Intel Department.

Purpose
-------
Select a compact set of high-value signals for the daily report when
the upstream system produces thousands of observations but the report
has limited context capacity.

This module is intentionally:
    - deterministic
    - zero-LLM
    - evidence-aware
    - auditable
    - bounded
    - cold-start compatible

IMPORTANT epistemic rules
--------------------------
1. Cross-domain != independent evidence automatically.
2. Market/FRED movements are contextual signals, NOT proof of an event.
3. Convergence raises report priority; it does NOT change truth status.
4. Unverified items remain unverified.
5. No causal or forecasting claims are generated here.
6. If source lineage is unknown, the module uses conservative domain-level
   independence only and marks the basis accordingly.
7. Upstream verification remains authoritative.

Input modes
-----------
A) JSON candidate file:
    --input data/signal_candidates.json

B) SQLite:
    --db data/tactical_audit.db

SQLite mode is deliberately conservative because the exact project-local
schema can evolve. The query attempts common columns and falls back to a
documented candidate query only when those fields exist.

Optional market/FRED/sentinel context:
    --context data/world_state_signals.json

Output:
    data/signal_convergence.json

Recommended execution:
    07:30 daily, before daily report generation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import urlparse


# ---------------------------------------------------------------------
# CONFIG
# ---------------------------------------------------------------------

@dataclass(frozen=True)
class ConvergenceConfig:
    report_slots: int = 30
    candidate_limit: int = 300

    # Event grouping
    event_window_hours: int = 48

    # Score weights
    importance_weight: float = 0.50
    convergence_weight: float = 0.25
    topology_weight: float = 0.15
    freshness_weight: float = 0.10

    # Echo / redundancy
    same_event_same_source_penalty: float = 0.50
    same_event_new_source_bonus: float = 0.25
    same_event_context_bonus: float = 0.10

    # Coverage/diversity
    domain_repetition_penalty: float = 0.08
    domain_coverage_bonus: float = 0.12

    # Diminishing return inside one event
    same_event_depth_decay: float = 0.55

    # Minimum convergence level for CONVERGED class.
    # This counts independent source groups, not raw items.
    converged_source_groups: int = 2

    # ------------------------------------------------------------------
    # Emerging High-Impact Cluster Override (修真 09-08)
    # Blind-spot fix: EC-20260908-FALKLAND-ENFORCEMENT
    # 低-multiplicity 高-impact emerging cluster 被 multiplicity ranking
    # 壓出 top-N。Deterministic override — 唔係刪 ranking, 係 side-channel。
    # 數值由 real-data 校準: Falklands 6 events 跨 09-01..09-05 (G=-7),
    # 72h window 只包 4 個 -> 用 7 日 window (168h) 先反映真實 cluster 量;
    # prev-window check 擋持續高 activity entity (e.g. CHINA 119/7d 唔算 emerging):
    # ------------------------------------------------------------------
    emerging_window_hours: int = 168         # 觀察窗口 (小時 = 7 日)
    emerging_min_degree: int = 5             # 窗口內 entity 最少出現次數
    emerging_max_prev_degree: int = 2        # 前一個 window 最多幾多 events
                                             # (真正 emerging: 之前寂靜 -> 而家爆)
    emerging_max_goldstein: float = -6.0     # tone 門檻 (G <= 此值先算 high-impact)
    emerging_max_promotions: int = 3         # 每輪最多 promotion (防 flood)


# ---------------------------------------------------------------------
# DATA TYPES
# ---------------------------------------------------------------------

@dataclass
class Signal:
    signal_id: str
    source_type: str
    source_group: str
    domain: str

    title: str
    url: str
    content: str

    event_key: str
    fetched_dt: Optional[datetime]
    original_dt: Optional[datetime]

    evidence_status: str

    goldstein: Optional[float] = None

    actor1: Optional[str] = None
    actor2: Optional[str] = None

    centrality_raw: float = 0.0
    topology_change: bool = False

    # Optional context tags
    context_domain: Optional[str] = None

    # 修真 08-31: 候選源類別 (GDELT/europe/asia/STATE_MEDIA...) —
    # composition 用嚟分組 (唔係 7 維度, 係源類別)
    category: Optional[str] = None

    importance_score: float = 0.0
    freshness_score: float = 0.0
    topology_score: float = 0.0
    convergence_score: float = 0.0
    base_score: float = 0.0


@dataclass
class SelectedSignal:
    signal_id: str
    selected_rank: int

    event_key: str
    signal_class: str

    title: str
    url: str

    source_type: str
    source_group: str
    domain: str

    evidence_status: str

    independent_source_groups: int
    domains: list[str]

    importance_score: float
    convergence_score: float
    topology_score: float
    freshness_score: float
    final_selection_score: float

    topology_change: bool
    context_signal_ids: list[str] = field(default_factory=list)

    selection_reason: list[str] = field(default_factory=list)

    # This explicitly records what the convergence system is NOT claiming.
    convergence_does_not_prove_truth: bool = True


# ---------------------------------------------------------------------
# SAFE PARSING
# ---------------------------------------------------------------------

def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_dt(value: Any) -> Optional[datetime]:
    if not value:
        return None

    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip().replace("Z", "+00:00")

        candidates = (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d",
            "%a, %d %b %Y %H:%M:%S %z",
            "%a, %d %b %Y %H:%M:%S GMT",
        )

        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            dt = None
            for fmt in candidates:
                try:
                    dt = datetime.strptime(text, fmt)
                    break
                except ValueError:
                    continue

            if dt is None:
                return None

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)

    return dt.astimezone(timezone.utc)


def safe_float(value: Any) -> Optional[float]:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def clamp01(x: float) -> float:
    return max(0.0, min(1.0, float(x)))


def normalize_text(text: str) -> str:
    text = (text or "").lower()
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"[^\w\u4e00-\u9fff ]+", " ", text)
    return text.strip()


def stable_hash(text: str, length: int = 20) -> str:
    return hashlib.sha256(
        text.encode("utf-8")
    ).hexdigest()[:length]


def domain_from_url(url: str) -> str:
    try:
        host = urlparse(url).hostname
        if not host:
            return "unknown"
        host = host.lower()
        if host.startswith("www."):
            host = host[4:]
        return host
    except Exception:
        return "unknown"


# ---------------------------------------------------------------------
# ACTOR / EVENT KEY
# ---------------------------------------------------------------------

def actor_pair_from_row(
    row: dict[str, Any],
) -> tuple[Optional[str], Optional[str]]:
    a1 = row.get("actor1")
    a2 = row.get("actor2")

    if a1 and a2:
        return str(a1).strip(), str(a2).strip()

    # Conservative fallback only.
    text = f"{row.get('title', '')} {row.get('content', '')}"

    # 修真 09-08: SENTINEL content 有結構化 Actor1=/Actor2= fields
    # (title「 vs GOVERNMENT」冇 actor1 但 content 有) — 高負面 events
    # 唔應該因為 title 缺 actor 而喺 ranking/override 被 miss。
    cm = re.search(
        r"Actor1=([A-Za-z0-9_.\- ]*?)(?:\s+Actor2=|\s+threshold=|\s*$)",
        str(row.get("content") or ""),
    )
    if cm:
        a1 = a1 or cm.group(1).strip() or None
    cm2 = re.search(
        r"Actor2=([A-Za-z0-9_.\- ]*?)(?:\s+threshold=|\s*$)",
        str(row.get("content") or ""),
    )
    if cm2:
        a2 = a2 or cm2.group(1).strip() or None

    if a1 and a2:
        return str(a1).strip(), str(a2).strip()

    patterns = (
        r"\b([A-Z][A-Za-z0-9._-]{2,})\s+vs\.?\s+([A-Z][A-Za-z0-9._-]{2,})\b",
        r"\b([A-Z][A-Za-z0-9._-]{2,})\s+and\s+([A-Z][A-Za-z0-9._-]{2,})\b",
    )

    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            return match.group(1), match.group(2)

    # 淨一個 actor 都好過冇 (單方 actor 仍可做 entity degree check)
    if a1:
        return a1, a2
    if a2:
        return a1, a2
    return None, None


def make_event_key(
    row: dict[str, Any],
    cfg: ConvergenceConfig,
) -> str:
    explicit = row.get("event_key")
    if explicit:
        return str(explicit)

    a1, a2 = actor_pair_from_row(row)

    dt = (
        parse_dt(row.get("original_date"))
        or parse_dt(row.get("fetched_utc"))
    )

    if a1 and a2:
        pair = "|".join(sorted([
            normalize_text(a1),
            normalize_text(a2),
        ]))

        if dt:
            bucket = int(
                dt.timestamp()
                // (cfg.event_window_hours * 3600)
            )
        else:
            bucket = "UNKNOWN"

        return f"PAIR|{pair}|T={bucket}"

    title = normalize_text(str(row.get("title") or ""))

    return "TITLE|" + stable_hash(title or "UNTITLED")


# ---------------------------------------------------------------------
# SOURCE INDEPENDENCE
# ---------------------------------------------------------------------

def source_group_from_row(
    row: dict[str, Any],
    domain: str,
) -> tuple[str, str]:
    """
    Return:
        source_group
        independence_basis

    Priority:
        1. Explicit source lineage/group if present.
        2. Feed/source name if present.
        3. Domain.

    We do NOT infer editorial independence from a URL alone.
    Domain-level grouping is a conservative fallback, not proof that
    two publishers are truly independent.
    """
    for key in (
        "source_group",
        "source_lineage",
        "publisher",
        "feed_name",
        "source",
    ):
        value = row.get(key)
        if value:
            return str(value).strip().lower(), key

    return domain, "domain_fallback"


# ---------------------------------------------------------------------
# SCORE PREPARATION
# ---------------------------------------------------------------------

def normalize_series(
    values: list[float],
    default: float = 0.5,
) -> list[float]:
    if not values:
        return []

    lo = min(values)
    hi = max(values)

    if math.isclose(lo, hi):
        return [default for _ in values]

    return [
        clamp01((v - lo) / (hi - lo))
        for v in values
    ]


def freshness(
    signal: Signal,
    now: datetime,
) -> float:
    dt = signal.original_dt or signal.fetched_dt

    if dt is None:
        return 0.5

    age_hours = max(
        0.0,
        (now - dt).total_seconds() / 3600.0,
    )

    return 1.0 / (1.0 + age_hours)


def importance_from_goldstein(
    goldstein: Optional[float],
) -> float:
    if goldstein is None:
        return 0.5
    return clamp01(abs(goldstein) / 10.0)


def topology_score_from_degree(
    degree: float,
) -> float:
    if degree <= 0:
        return 0.0

    return clamp01(
        math.log1p(degree) / math.log1p(20.0)
    )


# ---------------------------------------------------------------------
# BUILD SIGNALS
# ---------------------------------------------------------------------

def build_signals(
    rows: Iterable[dict[str, Any]],
    cfg: ConvergenceConfig,
) -> list[Signal]:

    rows = list(rows)[:cfg.candidate_limit]

    signals: list[Signal] = []

    for row in rows:
        raw_id = (
            row.get("signal_id")
            or row.get("item_id")
            or row.get("id")
            or row.get("url")
        )

        if not raw_id:
            continue

        signal_id = str(raw_id)

        title = str(
            row.get("title")
            or ""
        ).strip()

        url = str(
            row.get("url")
            or ""
        ).strip()

        if not title or not url:
            continue

        domain = domain_from_url(url)

        source_type = str(
            row.get("source_type")
            or "GDELT"
        ).upper()

        source_group, independence_basis = (
            source_group_from_row(
                row,
                domain,
            )
        )

        actor1, actor2 = actor_pair_from_row(row)

        evidence_status = str(
            row.get("evidence_status")
            or row.get("status")
            or "UNKNOWN"
        ).upper()

        # Do not silently promote.
        if evidence_status not in {
            "VERIFIED",
            "UNVERIFIED",
            "UNKNOWN",
            "FALSIFIED",
        }:
            evidence_status = "UNKNOWN"

        # 修真 09-08: SENTINEL metadata 內嵌 title (G= M=) — 冇 column 時
        # parse title/content, 否則 importance_score 用錯 default 0.5
        _goldstein = safe_float(
            row.get("goldstein")
            or row.get("GoldsteinScale")
            or row.get("goldstein_scale")
        )
        if _goldstein is None:
            _gm = re.search(
                r"G\s*=\s*(-?\d+(?:\.\d+)?)",
                f"{title} {row.get('content', '')}",
            )
            if _gm:
                _goldstein = float(_gm.group(1))

        signals.append(
            Signal(
                signal_id=signal_id,
                source_type=source_type,
                source_group=source_group,
                domain=domain,
                title=title,
                url=url,
                content=str(
                    row.get("content")
                    or ""
                ),
                event_key=make_event_key(
                    row,
                    cfg,
                ),
                fetched_dt=parse_dt(
                    row.get("fetched_utc")
                ),
                original_dt=parse_dt(
                    row.get("original_date")
                ),
                evidence_status=evidence_status,
                goldstein=_goldstein,
                actor1=actor1,
                actor2=actor2,
                centrality_raw=float(
                    row.get("centrality")
                    or row.get("degree")
                    or row.get("degree_sum")
                    or 0.0
                ),
                topology_change=bool(
                    row.get("topology_change")
                    or row.get("new_edge")
                    or False
                ),
                context_domain=str(
                    row.get("context_domain")
                    or ""
                ) or None,
                category=str(row.get("category") or "UNCLASSIFIED").upper()
                or None,  # 修真 08-31
            )
        )

    now = utc_now()

    for s in signals:
        s.importance_score = importance_from_goldstein(
            s.goldstein
        )
        s.freshness_score = freshness(
            s,
            now,
        )
        s.topology_score = topology_score_from_degree(
            s.centrality_raw
        )

        s.base_score = (
            cfg.importance_weight * s.importance_score
            + cfg.freshness_weight * s.freshness_score
            + cfg.topology_weight * s.topology_score
        )

    return signals


# ---------------------------------------------------------------------
# CLUSTER INTELLIGENCE
# ---------------------------------------------------------------------

def cluster_stats(
    signals: list[Signal],
) -> dict[str, dict[str, Any]]:
    clusters: dict[str, list[Signal]] = defaultdict(list)

    for s in signals:
        clusters[s.event_key].append(s)

    stats: dict[str, dict[str, Any]] = {}

    for event_key, items in clusters.items():
        groups = sorted({
            s.source_group
            for s in items
            if s.source_group
        })

        domains = sorted({
            s.domain
            for s in items
            if s.domain
        })

        stats[event_key] = {
            "items": items,
            "independent_source_groups": len(groups),
            "source_groups": groups,
            "domains": domains,
        }

    return stats


# ---------------------------------------------------------------------
# CONTEXT SIGNALS
# ---------------------------------------------------------------------

def load_context_rows(
    path: Optional[Path],
) -> list[dict[str, Any]]:
    if path is None or not path.exists():
        return []

    with path.open(
        "r",
        encoding="utf-8",
    ) as f:
        data = json.load(f)

    if isinstance(data, dict):
        for key in (
            "signals",
            "world_state",
            "context",
            "items",
        ):
            if isinstance(data.get(key), list):
                return data[key]

        return [data]

    if isinstance(data, list):
        return data

    return []


def attach_context(
    selected: list[Signal],
    context_rows: list[dict[str, Any]],
) -> dict[str, list[str]]:
    """
    Conservative context matching.

    Context rows never change the evidence status of the event.
    They are attached as contextual support only.

    Matching basis:
        explicit event_key first
        otherwise actor pair / context_domain where available
    """
    by_event: dict[str, list[str]] = defaultdict(list)

    for row in context_rows:
        sid = str(
            row.get("signal_id")
            or row.get("id")
            or row.get("series")
            or row.get("symbol")
            or ""
        )

        if not sid:
            continue

        explicit = row.get("event_key")
        if explicit:
            by_event[str(explicit)].append(sid)

    linked: dict[str, list[str]] = defaultdict(list)

    for signal in selected:
        linked[signal.signal_id] = (
            list(by_event.get(signal.event_key, []))
        )

    return linked


# ---------------------------------------------------------------------
# SELECTION
# ---------------------------------------------------------------------

def final_selection_score(
    signal: Signal,
    selected: list[Signal],
    cfg: ConvergenceConfig,
    stats: dict[str, dict[str, Any]],
) -> tuple[float, list[str]]:
    """
    Compute marginal selection value.

    This is deliberately NOT a truth score.

    It answers:
        "How valuable is this signal as one more report slot?"
    """
    score = (
        signal.base_score
        + cfg.convergence_weight
        * signal.convergence_score
    )

    reasons: list[str] = []

    if signal.importance_score >= 0.7:
        reasons.append("high_impact")

    if signal.freshness_score >= 0.7:
        reasons.append("fresh")

    if signal.topology_score >= 0.7:
        reasons.append("high_centrality")

    cluster_items = stats[
        signal.event_key
    ]["items"]

    chosen_same_event = [
        x for x in selected
        if x.event_key == signal.event_key
    ]

    if chosen_same_event:
        depth = len(chosen_same_event)

        same_groups = {
            x.source_group
            for x in chosen_same_event
        }

        if signal.source_group in same_groups:
            score -= (
                cfg.same_event_same_source_penalty
                * min(1.0, depth * 0.5)
            )
            reasons.append(
                "same_event_same_source_diminishing_return"
            )
        else:
            score += (
                cfg.same_event_new_source_bonus
                / (1 + 0.25 * depth)
            )
            reasons.append(
                "independent_source_corroboration"
            )

        score *= (
            cfg.same_event_depth_decay ** max(
                0,
                depth - 1,
            )
        )

    chosen_domains = {
        x.domain
        for x in selected
    }

    if signal.domain not in chosen_domains:
        score += cfg.domain_coverage_bonus
        reasons.append("new_domain_coverage")
    else:
        score -= cfg.domain_repetition_penalty

    if signal.topology_change:
        reasons.append("topology_change")

    source_groups = stats[
        signal.event_key
    ]["source_groups"]

    if len(source_groups) >= cfg.converged_source_groups:
        reasons.append(
            "event_has_independent_source_convergence"
        )

    return score, reasons


def classify_signal(
    signal: Signal,
    stats: dict[str, dict[str, Any]],
    cfg: ConvergenceConfig,
) -> str:
    independent_groups = stats[
        signal.event_key
    ]["independent_source_groups"]

    if (
        independent_groups
        >= cfg.converged_source_groups
    ):
        return "CONVERGED"

    if signal.importance_score >= 0.70:
        return "MATERIAL_SINGLE_SOURCE"

    return "WORLD_SIGNAL"


def compute_emerging_overrides(
    signals: list[Signal],
    cfg: ConvergenceConfig,
    event_db: Optional[Path] = None,
    now: Optional[datetime] = None,
) -> dict[str, dict[str, Any]]:
    """
    Emerging High-Impact Cluster Override (修真 09-08).

    Blind spot: 低-multiplicity 高-impact emerging cluster (e.g. Falklands
    enforcement — 單一來源 express.co.uk, G=-7) 被 convergence ranking
    (偏向 independent source groups) 壓出 top-30。

    Deterministic side-channel:
        IF  signal 有 actor + goldstein tone <= emerging_max_goldstein
        AND entity 喺 emerging_window_hours 內出現 >= emerging_min_degree
            (event_registry / evidence_integrity.db — real data)
        THEN 該 signal 標記 MUST_PROMOTE (強制進 top-tier consideration)。

    唔刪除 / 唔繞過 ranking — 只係加一個 evidence trail 嘅 promotion channel。
    每次 override 記錄: trigger_type / entity / degree / tone / window / reason。
    """
    if not signals:
        return {}

    if now is None:
        now = datetime.utcnow()

    overrides: dict[str, dict[str, Any]] = {}

    # 有 actor 嘅 signals (低-multiplicity 候選通常得 actor pair, 冇多源 group)
    candidates = []
    for s in signals:
        # 修真 09-08: SENTINEL metadata 內嵌 title (e.g. "[SENTINEL G=-7.0 M=12]
        # FALKLANDS vs UNITED KINGDOM (GBR/GBR)") — build_signals 唔會 parse,
        # override 自己由 title/content 攞 tone + actor pair。
        tone = s.goldstein
        actor_a = (s.actor1 or "").strip()
        actor_b = (s.actor2 or "").strip()
        text = f"{s.title} {s.content}"

        gm = re.search(r"G\s*=\s*(-?\d+(?:\.\d+)?)", text)
        if tone is None and gm:
            tone = float(gm.group(1))

        if tone is None or tone > cfg.emerging_max_goldstein:
            continue

        # 完整 actor pair — "X vs Y (CC/CC)" (括號前兩個大寫詞)
        vsm = re.search(
            r"([A-Z][A-Z0-9_.-]+(?:\s+[A-Z][A-Z0-9_.-]+)?)\s+vs\.?\s+"
            r"([A-Z][A-Z0-9_.-]+(?:\s+[A-Z][A-Z0-9_.-]+)?)",
            text,
        )
        if vsm:
            actor_a = actor_a or vsm.group(1).strip()
            actor_b = actor_b or vsm.group(2).strip()

        actor = actor_a or actor_b
        if not actor:
            continue
        candidates.append((s, actor, tone))

    if not candidates:
        return {}

    # 查 event_registry: entity 喺 window 內出現次數 (degree)
    degree_map: dict[str, int] = {}
    if event_db is not None and event_db.exists():
        try:
            conn = sqlite3.connect(str(event_db), timeout=10)
            cutoff = (now - timedelta(hours=cfg.emerging_window_hours)).isoformat()
            prev_cutoff = (now - timedelta(hours=2 * cfg.emerging_window_hours)).isoformat()
            for s, actor, tone in candidates:
                # 每個 entity token (拆 underscore / 空格)
                tokens = re.split(r"[_\s]+", actor.upper())
                tokens = [t for t in tokens if len(t) >= 3]
                if not tokens:
                    continue
                # 修真 09-08: entity 名變體 — FALKLANDS vs event 用 FALKLAND_ISLANDS:
                # 主 match + 去尾-S variant (FALKLANDS->FALKLAND 都 match FALKLAND_ISLANDS)
                primary = "%" + "%".join(tokens) + "%"
                stripped = [t.rstrip("S") if t.endswith("S") and len(t) > 4 else t for t in tokens]
                variant = "%" + "%".join(stripped) + "%"
                # 而家 window degree
                row = conn.execute(
                    "SELECT COUNT(*) FROM event_registry "
                    "WHERE time_bucket >= ? AND "
                    "(actor_subject LIKE ? OR actor_object LIKE ? OR location LIKE ? OR "
                    " actor_subject LIKE ? OR actor_object LIKE ? OR location LIKE ?)",
                    (cutoff, primary, primary, primary, variant, variant, variant),
                ).fetchone()
                degree_now = int(row[0]) if row else 0
                # 前一個 window degree (emerging-ness check: 之前寂靜 -> 而家爆)
                row = conn.execute(
                    "SELECT COUNT(*) FROM event_registry "
                    "WHERE time_bucket >= ? AND time_bucket < ? AND "
                    "(actor_subject LIKE ? OR actor_object LIKE ? OR location LIKE ? OR "
                    " actor_subject LIKE ? OR actor_object LIKE ? OR location LIKE ?)",
                    (prev_cutoff, cutoff, primary, primary, primary, variant, variant, variant),
                ).fetchone()
                degree_prev = int(row[0]) if row else 0
                degree_map[s.signal_id] = (degree_now, degree_prev)
            conn.close()
        except Exception as exc:  # DB 唔掂 -> fail-open: 唔 promote (保守)
            logger.warning(f"[CONVERGENCE] emerging override DB 查詢失敗: {exc}")
            return {}

    promoted = 0
    for s, actor, tone in candidates:
        deg = degree_map.get(s.signal_id, (0, 0))
        degree_now = deg[0] if isinstance(deg, tuple) else deg
        degree_prev = deg[1] if isinstance(deg, tuple) else 0
        # Emerging 定義: 而家 window >= min_degree 而 之前 window <= max_prev_degree
        # (Falklands: now=6 prev~1; 持續高 activity e.g. CHINA 119/72h 唔算 emerging)
        if degree_now < cfg.emerging_min_degree:
            continue
        if degree_prev > cfg.emerging_max_prev_degree:
            continue
        if promoted >= cfg.emerging_max_promotions:
            break

        # 唔重複 promote 同一 event_key (同一 cluster 一條就夠)
        if any(
            o["event_key"] == s.event_key
            for o in overrides.values()
        ):
            continue

        overrides[s.signal_id] = {
            "trigger_type": "EMERGING_CLUSTER_OVERRIDE",
            "entity": actor,
            "event_key": s.event_key,
            "goldstein_tone": tone,
            "degree_in_window": degree_now,
            "degree_prev_window": degree_prev,
            "window_hours": cfg.emerging_window_hours,
            "signal_title": s.title[:120],
            "reason": (
                f"low-multiplicity high-impact EMERGING cluster: "
                f"entity degree {degree_now} (prev {degree_prev}) in "
                f"{cfg.emerging_window_hours}h with tone {tone}"
            ),
        }
        promoted += 1

    return overrides


def _override_score(
    signal: Signal,
    cfg: ConvergenceConfig,
) -> float:
    """Override 內部排序用 — 簡化 score (impact/freshness), 唔會同
    greedy ranking 混埋 (override 只影響 promotion 內部次序)。"""
    return (
        cfg.importance_weight * signal.importance_score
        + cfg.freshness_weight * signal.freshness_score
        + cfg.topology_weight * signal.topology_score
    )


def select_convergence_set(
    signals: list[Signal],
    cfg: ConvergenceConfig,
    emerging_overrides: Optional[dict[str, dict[str, Any]]] = None,
) -> list[SelectedSignal]:

    if not signals:
        return []

    stats = cluster_stats(signals)

    # Convergence score is computed at event-cluster level.
    for s in signals:
        groups = stats[
            s.event_key
        ]["independent_source_groups"]

        # 1 group => 0.
        # 2 groups => 0.5.
        # 3+ => asymptotically approaches 1.
        s.convergence_score = clamp01(
            (groups - 1) / 2.0
        )

    remaining = set(
        s.signal_id
        for s in signals
    )

    by_id = {
        s.signal_id: s
        for s in signals
    }

    selected: list[Signal] = []

    # 修真 09-08: Emerging Cluster Override —
    # override signals 先入 (按佢哋自身 score 排, 唔影響 ranking 結構),
    # 令低-multiplicity 高-impact cluster 一定喺 top tier 入面。
    if emerging_overrides:
        promoted_sids = [
            sid
            for sid in emerging_overrides
            if sid in by_id
        ]
        # 內部用 score 排 (唔係隨意插)
        promoted_sids.sort(
            key=lambda sid: _override_score(
                by_id[sid],
                cfg,
            ),
            reverse=True,
        )
        for sid in promoted_sids:
            if len(selected) >= cfg.report_slots:
                break
            selected.append(by_id[sid])
            remaining.discard(sid)

    while (
        remaining
        and len(selected)
        < cfg.report_slots
    ):
        best: Optional[Signal] = None
        best_score = -float("inf")
        best_reasons: list[str] = []

        for sid in remaining:
            signal = by_id[sid]

            score, reasons = final_selection_score(
                signal,
                selected,
                cfg,
                stats,
            )

            # Deterministic tie-break.
            tie = stable_hash(
                signal.signal_id
            )

            if (
                score > best_score
                or (
                    math.isclose(
                        score,
                        best_score,
                        abs_tol=1e-12,
                    )
                    and (
                        best is None
                        or tie
                        < stable_hash(best.signal_id)
                    )
                )
            ):
                best = signal
                best_score = score
                best_reasons = reasons

        if best is None:
            break

        selected.append(best)
        remaining.remove(best.signal_id)

    # --------------------------------------------------------------
    # Minimum world-state slot
    # --------------------------------------------------------------
    #
    # This layer itself does not fabricate a market signal.
    # If no WORLD_SIGNAL was selected, do not synthesize one.
    #
    # The report caller may separately append a real world-state
    # context item from context_rows.
    # --------------------------------------------------------------

    output: list[SelectedSignal] = []

    for rank, signal in enumerate(
        selected,
        start=1,
    ):
        event_stat = stats[
            signal.event_key
        ]

        independent = event_stat[
            "independent_source_groups"
        ]

        output.append(
            SelectedSignal(
                signal_id=signal.signal_id,
                selected_rank=rank,
                event_key=signal.event_key,
                signal_class=classify_signal(
                    signal,
                    stats,
                    cfg,
                ),
                title=signal.title,
                url=signal.url,
                source_type=signal.source_type,
                source_group=signal.source_group,
                domain=signal.domain,
                evidence_status=signal.evidence_status,
                independent_source_groups=independent,
                domains=event_stat["domains"],
                importance_score=round(
                    signal.importance_score,
                    6,
                ),
                convergence_score=round(
                    signal.convergence_score,
                    6,
                ),
                topology_score=round(
                    signal.topology_score,
                    6,
                ),
                freshness_score=round(
                    signal.freshness_score,
                    6,
                ),
                final_selection_score=round(
                    best_score_for_selected(
                        signal,
                        selected,
                        cfg,
                        stats,
                    ),
                    6,
                ),
                topology_change=signal.topology_change,
                selection_reason=[],
            )
        )

    # Fill reasons deterministically after final set exists.
    for item in output:
        signal = by_id[item.signal_id]

        _, reasons = final_selection_score(
            signal,
            [
                x for x in selected
                if x.signal_id != signal.signal_id
            ],
            cfg,
            stats,
        )

        item.selection_reason = reasons

    return output


def best_score_for_selected(
    signal: Signal,
    selected: list[Signal],
    cfg: ConvergenceConfig,
    stats: dict[str, dict[str, Any]],
) -> float:
    score, _ = final_selection_score(
        signal,
        [
            x for x in selected
            if x.signal_id != signal.signal_id
        ],
        cfg,
        stats,
    )
    return score


# ---------------------------------------------------------------------
# OPTIONAL WORLD-STATE INTEGRATION
# ---------------------------------------------------------------------

def add_world_context_metadata(
    selected: list[SelectedSignal],
    context_rows: list[dict[str, Any]],
) -> None:
    """
    Add contextual signal IDs only.

    NEVER changes:
        evidence_status
        independent_source_groups
        signal_class
        importance

    Context remains context.
    """
    by_event: dict[str, list[str]] = defaultdict(list)

    for row in context_rows:
        sid = str(
            row.get("signal_id")
            or row.get("id")
            or row.get("series")
            or row.get("symbol")
            or ""
        )

        event_key = row.get("event_key")

        if sid and event_key:
            by_event[str(event_key)].append(sid)

    for item in selected:
        item.context_signal_ids = sorted(
            set(
                by_event.get(
                    item.event_key,
                    [],
                )
            )
        )


# ---------------------------------------------------------------------
# JSON / SQLITE INPUT
# ---------------------------------------------------------------------

def load_json_rows(
    path: Path,
) -> list[dict[str, Any]]:
    with path.open(
        "r",
        encoding="utf-8",
    ) as f:
        data = json.load(f)

    if isinstance(data, dict):
        for key in (
            "signals",
            "candidates",
            "items",
        ):
            if isinstance(data.get(key), list):
                return data[key]

        return [data]

    if isinstance(data, list):
        return data

    raise ValueError(
        "Input JSON must contain a list or object containing a list"
    )


def sqlite_table_columns(
    conn: sqlite3.Connection,
    table: str,
) -> set[str]:
    rows = conn.execute(
        f"PRAGMA table_info({table})"
    ).fetchall()

    return {
        str(row[1])
        for row in rows
    }


def load_sqlite_candidates(
    db_path: Path,
    cfg: ConvergenceConfig,
) -> list[dict[str, Any]]:
    """
    Conservative SQLite loader.

    Uses wm_archive because that schema is known from the department
    build manual. Only rows that can be mapped to a report candidate
    are returned.

    Verification filtering:
        If wm_archive contains explicit verification fields, use them.
        Otherwise do NOT pretend wm_archive rows are verified.
        The caller must provide a verified signal input instead.

    This is intentional fail-closed behavior.
    """
    conn = sqlite3.connect(
        db_path,
        timeout=30,  # 修真 08-31: 多寫者爭鎖
    )
    conn.execute("PRAGMA busy_timeout=30000")
    conn.row_factory = sqlite3.Row

    try:
        if "wm_archive" not in {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table'"
            ).fetchall()
        }:
            raise RuntimeError(
                "wm_archive table not found"
            )

        cols = sqlite_table_columns(
            conn,
            "wm_archive",
        )

        required = {
            "item_id",
            "title",
            "url",
            "content",
        }

        if not required.issubset(cols):
            raise RuntimeError(
                "wm_archive missing required columns"
            )

        # We only query columns confirmed to exist.
        wanted = [
            c for c in (
                "item_id",
                "title",
                "url",
                "content",
                "fetched_utc",
                "original_date",
                "archival_flags",
            )
            if c in cols
        ]

        query = (
            "SELECT "
            + ", ".join(wanted)
            + " FROM wm_archive "
            + "ORDER BY fetched_utc DESC "
            + "LIMIT ?"
        )

        rows = conn.execute(
            query,
            (cfg.candidate_limit,),
        ).fetchall()

        # IMPORTANT:
        # wm_archive alone is not assumed to mean VERIFIED.
        # The caller should normally feed verified candidates.
        output = []

        for row in rows:
            item = dict(row)
            item["evidence_status"] = (
                "UNKNOWN"
            )
            item["source_type"] = "GDELT"
            output.append(item)

        return output

    finally:
        conn.close()


# ---------------------------------------------------------------------
# SUMMARY / OUTPUT
# ---------------------------------------------------------------------

def build_output(
    selected: list[SelectedSignal],
    *,
    generated_utc: Optional[datetime] = None,
    candidate_count: int = 0,
    config: Optional[ConvergenceConfig] = None,
) -> dict[str, Any]:
    generated_utc = (
        generated_utc
        or utc_now()
    )

    converged = sum(
        1
        for x in selected
        if x.signal_class == "CONVERGED"
    )

    verified = sum(
        1
        for x in selected
        if x.evidence_status == "VERIFIED"
    )

    unverified = sum(
        1
        for x in selected
        if x.evidence_status == "UNVERIFIED"
    )

    return {
        "schema": "SIGNAL_CONVERGENCE_V1",
        "generated_utc": generated_utc.isoformat(),
        "candidate_count": candidate_count,
        "selected_count": len(selected),
        "converged_count": converged,
        "verified_count": verified,
        "unverified_count": unverified,

        "epistemic_rules": {
            "convergence_is_priority_not_truth": True,
            "market_fred_are_context_not_event_proof": True,
            "unverified_never_promoted": True,
            "no_llm": True,
            "no_forecasting": True,
            "no_causal_inference": True,
        },

        "config": asdict(
            config
            or ConvergenceConfig()
        ),

        "signals": [
            asdict(x)
            for x in selected
        ],
    }


def write_json(
    path: Path,
    data: dict[str, Any],
) -> None:
    path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    tmp = path.with_suffix(
        path.suffix + ".tmp"
    )

    with tmp.open(
        "w",
        encoding="utf-8",
    ) as f:
        json.dump(
            data,
            f,
            ensure_ascii=False,
            indent=2,
        )

    tmp.replace(path)


# ---------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(
        description="Deterministic intelligence signal convergence selector"
    )

    source = parser.add_mutually_exclusive_group(
        required=True
    )

    source.add_argument(
        "--input",
        type=Path,
        help="JSON candidate file",
    )

    source.add_argument(
        "--db",
        type=Path,
        help="SQLite tactical_audit.db",
    )

    parser.add_argument(
        "--context",
        type=Path,
        default=None,
        help="Optional world-state context JSON",
    )

    parser.add_argument(
        "--output",
        type=Path,
        default=Path(
            "data/signal_convergence.json"
        ),
    )

    parser.add_argument(
        "--slots",
        type=int,
        default=30,
    )

    parser.add_argument(
        "--candidate-limit",
        type=int,
        default=300,
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Do not write output",
    )

    args = parser.parse_args()

    if args.slots <= 0:
        raise ValueError(
            "--slots must be > 0"
        )

    if args.candidate_limit <= 0:
        raise ValueError(
            "--candidate-limit must be > 0"
        )

    cfg = ConvergenceConfig(
        report_slots=args.slots,
        candidate_limit=args.candidate_limit,
    )

    if args.input:
        rows = load_json_rows(
            args.input
        )
    else:
        rows = load_sqlite_candidates(
            args.db,
            cfg,
        )

    context_rows = load_context_rows(
        args.context
    )

    signals = build_signals(
        rows,
        cfg,
    )

    # 修真 09-08: Emerging Cluster Override — deterministic side-channel
    # (低-multiplicity 高-impact emerging cluster 唔被 multiplicity ranking 壓走)
    event_db = Path(
        os.environ.get(
            "INTEL_EVIDENCE_DB",
            str(Path(__file__).resolve().parent / "data" / "evidence_integrity.db"),
        )
    )
    emerging_overrides = compute_emerging_overrides(
        signals,
        cfg,
        event_db=event_db,
    )

    selected = select_convergence_set(
        signals,
        cfg,
        emerging_overrides=emerging_overrides,
    )

    add_world_context_metadata(
        selected,
        context_rows,
    )

    result = build_output(
        selected,
        candidate_count=len(signals),
        config=cfg,
    )

    if emerging_overrides:
        result["emerging_cluster_overrides"] = {
            sid: record
            for sid, record in emerging_overrides.items()
        }
        for sid in emerging_overrides:
            if sid in {sel.signal_id for sel in selected}:
                result["emerging_cluster_overrides"][sid]["promoted"] = True

    if args.dry_run:
        result["write_mode"] = "NO_WRITE"
        print(
            json.dumps(
                result,
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    result["write_mode"] = "WRITE"

    write_json(
        args.output,
        result,
    )

    print(
        f"SIGNAL_CONVERGENCE_V1: "
        f"{len(signals)} candidates -> "
        f"{len(selected)} selected"
    )

    print(
        f"CONVERGED={result['converged_count']} "
        f"VERIFIED={result['verified_count']} "
        f"UNVERIFIED={result['unverified_count']}"
    )

    print(
        f"OUTPUT={args.output}"
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
