#!/usr/bin/env python3
"""
ID FINAL SPARK v2
=================

Purpose
-------
A conservative integration layer for the existing multi-agent ID department.

This version improves the first scaffold in six areas:

1. Capability-aware engine activation
   - TE/TDA/QUBO/QIA are NOT permanently disabled.
   - Existing engine readiness/status is respected.
   - NOT_READY today can become ACTIVE later without changing Final Spark code.

2. Minimal shared Intelligence State
   - Merges existing CommanderBriefing, id_ng payload, signal_convergence,
     and engine outputs without inventing missing fields.

3. Real fusion bookkeeping
   - Agent contribution trace.
   - Engine contribution trace.
   - Pre/post Red Team state deltas.
   - Downstream-use tracking.

4. Conservative Intelligence Value Gate
   - Rejects correct-but-obvious material from main intelligence.
   - Does not manufacture novelty scores.
   - Supports "NO MATERIAL NEW INTELLIGENCE".

5. Auditable analytical trace
   - Exposes a provenance-oriented reasoning chain.
   - NEVER exposes private model chain-of-thought.

6. LLM boundary protection
   - LLM is disabled by default.
   - When enabled, it receives structured state only.
   - It is not allowed to invent evidence, engine outputs, sources, watchers,
     falsifiers, numbers, or relationships.

Design constraints
------------------
- No architecture replacement.
- No new scheduler.
- No new watcher architecture.
- No modification of Evidence Gate semantics.
- No fake engine results.
- No fake readiness.
- No infinite retries.
- No "success" state without actual evidence.
- Existing repository APIs must be inspected before wiring exact call sites.

Expected real current system (from Phase 1 discovery)
-----------------------------------------------------
- Intel Manager is the only formal ID interface to the Commander.
- Intel Manager may COMMAND, CHECK, REPORT.
- Functional ID modules execute the work.
- Existing paths include:
    PIR: 00A -> 03 -> 03b/QUBO -> topology -> 05 -> 07 -> 08 -> 10
    Continuous: ingest -> A1 -> Evidence Gate -> Next-Gen -> calibration/watcher
- Existing contracts include:
    AnalyticHypothesis
    StressTestReport
    CommanderBriefing
    FalsificationQuery
    INT07GatekeeperOutput
- Existing data includes:
    evidence_registry
    event_registry
    id_ng_* tables
    indicator_registry
    signal_convergence
    CommanderBriefing / PIR JSON

IMPORTANT
---------
This file is intentionally a safe integration layer, not a repository-specific
drop-in replacement for your production modules. Run --discover first, inspect
real signatures, then have 001 wire the adapters into the existing path.

"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import importlib
import inspect
import json
import os
import sys
import traceback
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional


UTC = timezone.utc

LLM_ENABLED = os.getenv("INTEL_LLM_ENABLED", "0") == "1"
FINAL_SPARK_ENABLED = os.getenv("ID_FINAL_SPARK_ENABLED", "0") == "1"

DEFAULT_STATE_PATH = Path(
    os.getenv(
        "ID_FINAL_SPARK_STATE",
        "data/id_final_spark_state.json",
    )
)

DEFAULT_REPORT_DIR = Path(
    os.getenv(
        "ID_FINAL_SPARK_REPORT_DIR",
        "data/final_spark_reports",
    )
)


# ============================================================================
# STATUS
# ============================================================================

NOT_READY = "NOT_READY"
NOT_AVAILABLE = "NOT_AVAILABLE"
NOT_IMPLEMENTED = "NOT_IMPLEMENTED"
DEGRADED = "DEGRADED"
AVAILABLE = "AVAILABLE"


# ============================================================================
# BASIC UTILITIES
# ============================================================================

def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def normalize_text(value: Any) -> str:
    return " ".join(
        str(value or "").strip().lower().split()
    )


def ensure_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, set):
        return list(value)
    return [value]


def safe_json(value: Any) -> Any:
    if value is None:
        return None

    if isinstance(value, (str, int, float, bool)):
        return value

    if dataclasses.is_dataclass(value):
        return safe_json(
            asdict(value)
        )

    if hasattr(value, "model_dump"):
        try:
            return safe_json(
                value.model_dump()
            )
        except Exception:
            pass

    if isinstance(value, dict):
        return {
            str(k): safe_json(v)
            for k, v in value.items()
        }

    if isinstance(value, (list, tuple, set)):
        return [
            safe_json(v)
            for v in value
        ]

    if hasattr(value, "__dict__"):
        try:
            return safe_json(
                vars(value)
            )
        except Exception:
            pass

    return str(value)


def object_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value

    if dataclasses.is_dataclass(value):
        return asdict(value)

    if hasattr(value, "model_dump"):
        try:
            result = value.model_dump()
            if isinstance(result, dict):
                return result
        except Exception:
            pass

    if hasattr(value, "__dict__"):
        try:
            return dict(vars(value))
        except Exception:
            pass

    return {
        "value": safe_json(value)
    }


def first_present(
    mapping: dict[str, Any],
    keys: Iterable[str],
) -> Any:
    for key in keys:
        value = mapping.get(key)
        if value not in (
            None,
            "",
            [],
            {},
        ):
            return value
    return None


def deep_merge_preserve(
    left: dict[str, Any],
    right: dict[str, Any],
) -> dict[str, Any]:
    """
    Conservative merge:
    - nested dicts recurse
    - lists append
    - scalar conflicts prefer right only when right is non-empty
    """
    result = dict(left)

    for key, value in right.items():
        if value in (
            None,
            "",
            [],
            {},
        ):
            continue

        if (
            key in result
            and isinstance(result[key], dict)
            and isinstance(value, dict)
        ):
            result[key] = deep_merge_preserve(
                result[key],
                value,
            )
        elif (
            key in result
            and isinstance(result[key], list)
            and isinstance(value, list)
        ):
            result[key] = result[key] + value
        else:
            result[key] = value

    return result


# ============================================================================
# DISCOVERY
# ============================================================================

@dataclass
class FunctionRef:
    logical_name: str
    module: str
    attribute: str
    function: Callable[..., Any] | None = None
    status: str = "FOUND"
    error: str | None = None


def optional_module(
    module_name: str,
) -> Any | None:
    try:
        return importlib.import_module(
            module_name
        )
    except Exception:
        return None


def discover_function(
    logical_name: str,
    candidates: list[tuple[str, str]],
) -> FunctionRef:
    for module_name, attr_name in candidates:
        module = optional_module(
            module_name
        )

        if module is None:
            continue

        candidate = getattr(
            module,
            attr_name,
            None,
        )

        if callable(candidate):
            return FunctionRef(
                logical_name=logical_name,
                module=module_name,
                attribute=attr_name,
                function=candidate,
            )

    return FunctionRef(
        logical_name=logical_name,
        module="",
        attribute="",
        status=NOT_IMPLEMENTED,
        error="No discovered callable matched.",
    )


def discover_functions() -> dict[str, FunctionRef]:
    candidate_map = {
        "prepare_briefing": [
            ("int_07_gatekeeper", "prepare_briefing"),
            ("int_07", "prepare_briefing"),
        ],
        "build_judgment": [
            ("int_08_analyst", "build_judgment"),
            ("int_08", "build_judgment"),
        ],
        "synthesize_master_report": [
            ("int_08_analyst", "synthesize_master_report"),
            ("int_08", "synthesize_master_report"),
        ],
        "stress_test_hypothesis": [
            ("int_05_red_team", "stress_test_hypothesis"),
            ("int_05", "stress_test_hypothesis"),
        ],
        "nli_redteam_falsifier": [
            ("int_05b_nli_falsifier", "nli_redteam_falsifier"),
            ("int_05_red_team", "nli_redteam_falsifier"),
            ("int_05b", "nli_redteam_falsifier"),
        ],
        "solve_ach_qubo_vectorized": [
            ("int_03b_ach", "solve_ach_qubo_vectorized"),
            ("int_03b_ach_qubo", "solve_ach_qubo_vectorized"),
            ("int_03b", "solve_ach_qubo_vectorized"),
        ],
        "run_watcher_once": [
            ("int_10_watcher", "run_watcher_once"),
        ],
        "check_indicator": [
            ("int_10_watcher", "check_indicator"),
        ],
        "register_judgment": [
            ("int_10_watcher", "register_judgment"),
        ],
        "qia_wrap": [
            ("qia_core", "qia_wrap"),
            ("qia_memory_v1", "qia_wrap"),
            # NOTE: 真實 qia_wrap 喺 scripts/qia-core/qia_wrap.py (not intel_dept) —
            # adapter 接線時要 sys.path 指向 qia-core 或者 import 該 file
        ],
        "qia_run": [
            ("qia_core", "run"),
            ("qia_memory_v1", "run"),
        ],
    }

    return {
        name: discover_function(
            name,
            candidates,
        )
        for name, candidates in candidate_map.items()
    }


# ============================================================================
# SAFE INVOCATION
# ============================================================================

def invoke(
    function: Callable[..., Any],
    *args: Any,
    **kwargs: Any,
) -> Any:
    result = function(
        *args,
        **kwargs,
    )

    if inspect.isawaitable(result):
        try:
            return asyncio.run(result)
        except RuntimeError as exc:
            raise RuntimeError(
                f"Could not safely execute async repository function: {exc}"
            ) from exc

    return result


# ============================================================================
# DATA OBJECTS
# ============================================================================

@dataclass
class EvidenceRef:
    evidence_id: str | None = None
    source_url: str | None = None
    publisher: str | None = None
    independence_group: str | None = None
    confidence: Any = None
    statement: str | None = None
    source_type: str | None = None


@dataclass
class RelationRef:
    relation_id: str
    relation_type: str
    subject: Any = None
    object: Any = None
    direction: Any = None
    strength: Any = None
    lag: Any = None
    persistence: Any = None
    engine: str | None = None
    provenance: list[str] = field(
        default_factory=list
    )


@dataclass
class EngineSignal:
    engine: str
    signal_type: str
    status: str = AVAILABLE
    readiness: str = AVAILABLE
    value: Any = None
    provenance: list[str] = field(
        default_factory=list
    )
    interpretation_boundary: str | None = None
    downstream_used: bool | None = None


@dataclass
class HypothesisState:
    hypothesis_id: str
    statement: str
    confidence: Any = None

    supporting_evidence: list[str] = field(
        default_factory=list
    )
    contradicting_evidence: list[str] = field(
        default_factory=list
    )
    uncertainties: list[str] = field(
        default_factory=list
    )

    falsifiable_observable: str | None = None
    observable_window_days: Any = None


@dataclass
class RedTeamFinding:
    finding_id: str
    hypothesis_id: str | None
    target: str | None
    attack_type: str

    evidence_used: list[str] = field(
        default_factory=list
    )

    result: str = "UNDETERMINED"
    finding: str = ""
    impact: str | None = None

    confidence_before: Any = None
    confidence_after: Any = None


@dataclass
class ReFusionChange:
    field: str
    before: Any
    after: Any
    reason: str
    source_attack_id: str | None = None


@dataclass
class ForecastState:
    prediction: str
    time_horizon: str | None = None
    confidence: Any = None
    supporting_state: list[str] = field(
        default_factory=list
    )
    leading_indicators: list[str] = field(
        default_factory=list
    )
    alternative_scenario: str | None = None
    provenance: list[str] = field(
        default_factory=list
    )


@dataclass
class CandidateInsight:
    insight_id: str
    claim: str

    observation: str | None = None
    change: str | None = None

    relations: list[str] = field(
        default_factory=list
    )
    evidence: list[str] = field(
        default_factory=list
    )

    interpretation: str | None = None

    uncertainty: list[str] = field(
        default_factory=list
    )

    supporting_hypotheses: list[str] = field(
        default_factory=list
    )

    engine_contributions: list[str] = field(
        default_factory=list
    )

    # Evidence-based gate dimensions.
    correctness: str = "UNASSESSED"
    evidence_support: str = "UNASSESSED"
    novelty: str = "UNASSESSED"
    non_obviousness: str = "UNASSESSED"
    relation_strength: str = "UNASSESSED"
    change_significance: str = "UNASSESSED"
    decision_relevance: str = "UNASSESSED"

    main_intelligence: bool = False

    id_added_value: str = "NONE"
    id_added_value_reason: str | None = None


@dataclass
class IntelligenceState:
    schema_version: str = "FINAL_SPARK_V2"
    state_id: str | None = None
    created_at_utc: str = field(
        default_factory=utc_now
    )

    mission: dict[str, Any] = field(
        default_factory=dict
    )
    time_scope: dict[str, Any] = field(
        default_factory=dict
    )

    world_state: dict[str, Any] = field(
        default_factory=dict
    )
    previous_state: dict[str, Any] = field(
        default_factory=dict
    )
    state_changes: list[dict[str, Any]] = field(
        default_factory=list
    )

    evidence: list[EvidenceRef] = field(
        default_factory=list
    )
    relations: list[RelationRef] = field(
        default_factory=list
    )
    engine_signals: list[EngineSignal] = field(
        default_factory=list
    )

    hypotheses: list[HypothesisState] = field(
        default_factory=list
    )

    red_team_findings: list[RedTeamFinding] = field(
        default_factory=list
    )
    refusion_changes: list[ReFusionChange] = field(
        default_factory=list
    )

    uncertainties: list[str] = field(
        default_factory=list
    )
    unknowns: list[str] = field(
        default_factory=list
    )

    forecasts: list[ForecastState] = field(
        default_factory=list
    )

    falsifiers: list[dict[str, Any]] = field(
        default_factory=list
    )

    watch_targets: list[dict[str, Any]] = field(
        default_factory=list
    )

    candidate_insights: list[CandidateInsight] = field(
        default_factory=list
    )
    selected_insights: list[CandidateInsight] = field(
        default_factory=list
    )

    analytical_trace: list[dict[str, Any]] = field(
        default_factory=list
    )

    agent_contributions: list[dict[str, Any]] = field(
        default_factory=list
    )

    engine_usage: list[dict[str, Any]] = field(
        default_factory=list
    )

    degradation: list[dict[str, Any]] = field(
        default_factory=list
    )


# ============================================================================
# CAPABILITY / READINESS
# ============================================================================

def detect_status(
    payload: Any,
    default: str = AVAILABLE,
) -> str:
    data = object_dict(
        payload
    )

    status = str(
        first_present(
            data,
            [
                "status",
                "state",
                "readiness",
                "readiness_state",
            ],
        )
        or default
    ).upper()

    if status in {
        NOT_READY,
        NOT_AVAILABLE,
        NOT_IMPLEMENTED,
        DEGRADED,
        AVAILABLE,
        "READY",
        "ACTIVE",
        "COLD_START",
    }:
        return (
            AVAILABLE
            if status in {
                "READY",
                "ACTIVE",
            }
            else status
        )

    return default


def engine_can_participate(
    signal: EngineSignal,
) -> bool:
    """
    Capability is decided by the existing engine status.

    NOT_READY:
        preserve it, do not infer.

    AVAILABLE:
        may contribute.

    DEGRADED:
        may contribute only as degraded evidence.

    NOT_AVAILABLE / NOT_IMPLEMENTED:
        cannot contribute.
    """
    return signal.status in {
        AVAILABLE,
        DEGRADED,
    }


# ============================================================================
# SOURCE MERGERS
# ============================================================================

def merge_commander_briefing(
    state: IntelligenceState,
    briefing: Any,
) -> None:
    data = object_dict(
        briefing
    )

    state.mission = deep_merge_preserve(
        state.mission,
        {
            "pir_reference": first_present(
                data,
                [
                    "pir_reference",
                    "pir_id",
                    "reference",
                ],
            ),
            "question": first_present(
                data,
                [
                    "question",
                    "pir_query",
                    "commander_question",
                ],
            ),
        },
    )

    for key in (
        "leading_indicators",
        "lagging_indicators",
        "evidence_spread",
        "key_judgments",
        "coverage_blind_spots",
        "milstd_synthesis",
    ):
        value = data.get(
            key
        )

        if value not in (
            None,
            "",
            [],
            {},
        ):
            state.world_state[key] = safe_json(
                value
            )

    raw_hypotheses = first_present(
        data,
        [
            "surviving_hypotheses",
            "hypotheses",
        ],
    )

    for item in ensure_list(
        raw_hypotheses
    ):
        d = object_dict(
            item
        )

        hid = first_present(
            d,
            [
                "hypothesis_id",
                "id",
            ],
        )

        statement = first_present(
            d,
            [
                "statement",
                "hypothesis",
                "title",
            ],
        )

        if not hid or not statement:
            continue

        state.hypotheses.append(
            HypothesisState(
                hypothesis_id=str(
                    hid
                ),
                statement=str(
                    statement
                ),
                confidence=first_present(
                    d,
                    [
                        "confidence",
                        "adjusted_confidence",
                    ],
                ),
                supporting_evidence=[
                    str(x)
                    for x in ensure_list(
                        d.get(
                            "supporting_evidence"
                        )
                    )
                ],
                contradicting_evidence=[
                    str(x)
                    for x in ensure_list(
                        d.get(
                            "contradicting_evidence"
                        )
                    )
                ],
                uncertainties=[
                    str(x)
                    for x in ensure_list(
                        d.get(
                            "uncertainties"
                        )
                    )
                ],
                falsifiable_observable=first_present(
                    d,
                    [
                        "falsifiable_observable",
                        "reversal_condition",
                        "invalidating_condition",
                    ],
                ),
                observable_window_days=first_present(
                    d,
                    [
                        "observable_window_days",
                        "window_days",
                        "ttl_days",
                    ],
                ),
            )
        )

    state.agent_contributions.append(
        {
            "agent": "CommanderBriefing",
            "type": "state_ingestion",
            "timestamp_utc": utc_now(),
            "source": "existing CommanderBriefing contract",
        }
    )


def merge_id_ng_payload(
    state: IntelligenceState,
    payload: Any,
) -> None:
    data = object_dict(
        payload
    )

    state.world_state[
        "id_ng_payload"
    ] = deep_merge_preserve(
        state.world_state.get(
            "id_ng_payload",
            {},
        ),
        safe_json(data),
    )

    for key in (
        "qia",
        "assessment",
        "revisions",
        "errors",
        "world_state",
        "developments",
        "hypotheses",
        "information_targets",
    ):
        if key in data:
            state.world_state[key] = safe_json(
                data[key]
            )

    state.agent_contributions.append(
        {
            "agent": "Next-Gen",
            "type": "state_ingestion",
            "timestamp_utc": utc_now(),
            "source": "existing id_ng payload",
        }
    )


def merge_signal_convergence(
    state: IntelligenceState,
    payload: Any,
) -> None:
    state.world_state[
        "signal_convergence"
    ] = safe_json(
        object_dict(payload)
    )

    state.agent_contributions.append(
        {
            "agent": "Signal",
            "type": "state_ingestion",
            "timestamp_utc": utc_now(),
            "source": "signal_convergence payload",
        }
    )


def merge_previous_state(
    state: IntelligenceState,
    payload: Any,
) -> None:
    state.previous_state = safe_json(
        object_dict(payload)
    )


# ============================================================================
# ENGINE ADAPTERS
# ============================================================================

def record_engine_usage(
    state: IntelligenceState,
    engine: str,
    input_ref: Any,
    output_ref: Any,
    downstream_used: bool | None,
) -> None:
    state.engine_usage.append(
        {
            "engine": engine,
            "timestamp_utc": utc_now(),
            "input_reference": safe_json(
                input_ref
            ),
            "output_reference": safe_json(
                output_ref
            ),
            "downstream_used": downstream_used,
        }
    )


def adapt_engine_output(
    state: IntelligenceState,
    engine: str,
    output: Any,
) -> None:
    """
    Generic engine adapter for already-existing outputs.

    This DOES NOT run an engine.
    It only normalizes a real output payload.
    """

    if output is None:
        state.engine_signals.append(
            EngineSignal(
                engine=engine,
                signal_type="unknown",
                status=NOT_AVAILABLE,
                readiness=NOT_AVAILABLE,
                interpretation_boundary=(
                    "No real output supplied."
                ),
            )
        )

        record_engine_usage(
            state,
            engine,
            None,
            None,
            False,
        )
        return

    data = object_dict(
        output
    )

    status = detect_status(
        output
    )

    # Explicit cold-start signal.
    if status in {
        NOT_READY,
        "COLD_START",
    }:
        state.engine_signals.append(
            EngineSignal(
                engine=engine,
                signal_type="engine_status",
                status=NOT_READY,
                readiness=NOT_READY,
                value=safe_json(data),
                interpretation_boundary=(
                    "Engine is not ready; no inference may be derived."
                ),
            )
        )

        record_engine_usage(
            state,
            engine,
            "existing_output",
            data,
            False,
        )
        return

    state.engine_signals.append(
        EngineSignal(
            engine=engine,
            signal_type="engine_output",
            status=status,
            readiness=status,
            value=safe_json(data),
            interpretation_boundary=(
                "Use only what is explicitly contained in the existing output."
            ),
        )
    )

    # Generic relation extraction only from explicit structures.
    explicit_relations = first_present(
        data,
        [
            "relations",
            "edges",
            "relationships",
        ],
    )

    for index, item in enumerate(
        ensure_list(
            explicit_relations
        )
    ):
        d = object_dict(
            item
        )

        relation_id = str(
            first_present(
                d,
                [
                    "relation_id",
                    "edge_id",
                    "id",
                ],
            )
            or f"{engine.upper()}-REL-{index+1}"
        )

        state.relations.append(
            RelationRef(
                relation_id=relation_id,
                relation_type=str(
                    first_present(
                        d,
                        [
                            "relation_type",
                            "type",
                        ],
                    )
                    or engine
                ),
                subject=first_present(
                    d,
                    [
                        "subject",
                        "source",
                        "from",
                    ],
                ),
                object=first_present(
                    d,
                    [
                        "object",
                        "target",
                        "to",
                    ],
                ),
                direction=first_present(
                    d,
                    [
                        "direction",
                    ],
                ),
                strength=first_present(
                    d,
                    [
                        "strength",
                        "score",
                    ],
                ),
                lag=first_present(
                    d,
                    [
                        "lag",
                        "lag_days",
                        "lag_hours",
                    ],
                ),
                persistence=first_present(
                    d,
                    [
                        "persistence",
                    ],
                ),
                engine=engine,
                provenance=[
                    str(
                        first_present(
                            d,
                            [
                                "run_id",
                                "source",
                            ],
                        )
                        or f"{engine}_output"
                    )
                ],
            )
        )

    record_engine_usage(
        state,
        engine,
        "existing_output",
        data,
        None,
    )

    state.agent_contributions.append(
        {
            "agent": engine,
            "type": "engine_output",
            "timestamp_utc": utc_now(),
            "output_reference": safe_json(
                first_present(
                    data,
                    [
                        "run_id",
                        "id",
                    ],
                )
            ),
        }
    )


# ============================================================================
# HYPOTHESIS / FALSIFIER
# ============================================================================

def dedupe_hypotheses(
    hypotheses: list[HypothesisState],
) -> list[HypothesisState]:
    seen: set[str] = set()
    result: list[HypothesisState] = []

    for hypothesis in hypotheses:
        if hypothesis.hypothesis_id in seen:
            continue

        seen.add(
            hypothesis.hypothesis_id
        )
        result.append(
            hypothesis
        )

    return result


def populate_falsifiers(
    state: IntelligenceState,
) -> None:
    state.falsifiers = []
    state.watch_targets = []

    for hypothesis in state.hypotheses:
        if not hypothesis.falsifiable_observable:
            continue

        record = {
            "hypothesis_id": hypothesis.hypothesis_id,
            "falsifiable_observable": hypothesis.falsifiable_observable,
            "window_days": hypothesis.observable_window_days,
        }

        state.falsifiers.append(
            record
        )

        state.watch_targets.append(
            {
                "hypothesis_id": hypothesis.hypothesis_id,
                "observable": hypothesis.falsifiable_observable,
                "window_days": hypothesis.observable_window_days,
                "status": "READY_FOR_WATCHER",
            }
        )


# ============================================================================
# RED TEAM
# ============================================================================

def normalize_red_team_output(
    output: Any,
) -> list[RedTeamFinding]:
    if output is None:
        return []

    data = object_dict(
        output
    )

    rows = first_present(
        data,
        [
            "attacks",
            "findings",
            "results",
        ],
    )

    if rows is None:
        rows = [
            data
        ]

    result: list[RedTeamFinding] = []

    for index, item in enumerate(
        ensure_list(rows)
    ):
        d = object_dict(
            item
        )

        result.append(
            RedTeamFinding(
                finding_id=str(
                    first_present(
                        d,
                        [
                            "finding_id",
                            "attack_id",
                            "id",
                        ],
                    )
                    or f"RT-{index+1}"
                ),
                hypothesis_id=(
                    str(
                        first_present(
                            d,
                            [
                                "hypothesis_id",
                                "judgment_id",
                            ],
                        )
                    )
                    if first_present(
                        d,
                        [
                            "hypothesis_id",
                            "judgment_id",
                        ],
                    ) is not None
                    else None
                ),
                target=first_present(
                    d,
                    [
                        "target",
                    ],
                ),
                attack_type=str(
                    first_present(
                        d,
                        [
                            "attack_type",
                            "type",
                        ],
                    )
                    or "EXISTING_STRESS_TEST"
                ),
                evidence_used=[
                    str(x)
                    for x in ensure_list(
                        first_present(
                            d,
                            [
                                "evidence_used",
                                "counter_evidence_hashes",
                            ],
                        )
                    )
                ],
                result=str(
                    first_present(
                        d,
                        [
                            "result",
                            "verdict",
                            "status",
                        ],
                    )
                    or "UNDETERMINED"
                ),
                finding=str(
                    first_present(
                        d,
                        [
                            "finding",
                            "attack_summary",
                            "summary",
                        ]
                    )
                    or ""
                ),
                impact=first_present(
                    d,
                    [
                        "impact",
                    ],
                ),
                confidence_before=first_present(
                    d,
                    [
                        "confidence_before",
                        "original_confidence",
                    ],
                ),
                confidence_after=first_present(
                    d,
                    [
                        "confidence_after",
                        "adjusted_confidence",
                    ],
                ),
            )
        )

    return result


def apply_red_team_refusion(
    state: IntelligenceState,
) -> None:
    by_id = {
        hypothesis.hypothesis_id: hypothesis
        for hypothesis in state.hypotheses
    }

    for finding in state.red_team_findings:
        if not finding.hypothesis_id:
            continue

        hypothesis = by_id.get(
            finding.hypothesis_id
        )

        if hypothesis is None:
            continue

        before = hypothesis.confidence
        after = finding.confidence_after

        if after is None:
            continue

        hypothesis.confidence = after

        state.refusion_changes.append(
            ReFusionChange(
                field=(
                    "hypothesis."
                    + finding.hypothesis_id
                    + ".confidence"
                ),
                before=before,
                after=after,
                reason=(
                    "Explicit adjusted confidence supplied by Red Team."
                ),
                source_attack_id=finding.finding_id,
            )
        )


# ============================================================================
# FORECAST
# ============================================================================

def extract_existing_forecasts(
    state: IntelligenceState,
) -> None:
    candidates = [
        state.world_state.get(
            "forecast"
        ),
        state.world_state.get(
            "forecasts"
        ),
        state.world_state.get(
            "prediction"
        ),
        state.world_state.get(
            "predictions"
        ),
    ]

    source = next(
        (
            value
            for value in candidates
            if value not in (
                None,
                "",
                [],
                {},
            )
        ),
        None,
    )

    if source is None:
        return

    for item in ensure_list(
        source
    ):
        data = object_dict(
            item
        )

        prediction = first_present(
            data,
            [
                "prediction",
                "forecast",
                "statement",
            ],
        )

        if not prediction:
            continue

        state.forecasts.append(
            ForecastState(
                prediction=str(
                    prediction
                ),
                time_horizon=first_present(
                    data,
                    [
                        "time_horizon",
                        "horizon",
                    ],
                ),
                confidence=first_present(
                    data,
                    [
                        "confidence",
                    ],
                ),
                supporting_state=[
                    str(x)
                    for x in ensure_list(
                        data.get(
                            "supporting_state"
                        )
                    )
                ],
                leading_indicators=[
                    str(x)
                    for x in ensure_list(
                        data.get(
                            "leading_indicators"
                        )
                    )
                ],
                alternative_scenario=first_present(
                    data,
                    [
                        "alternative_scenario",
                    ],
                ),
                provenance=[
                    str(
                        first_present(
                            data,
                            [
                                "forecast_id",
                                "source",
                                "run_id",
                            ],
                        )
                        or "existing_forecast"
                    )
                ],
            )
        )


# ============================================================================
# CANDIDATE INSIGHTS
# ============================================================================

def validate_dimension(
    value: Any,
) -> str:
    text = str(
        value or ""
    ).strip().upper()

    if text in {
        "LOW",
        "MEDIUM",
        "HIGH",
    }:
        return text

    return "UNASSESSED"


def gate_candidate_insight(
    insight: CandidateInsight,
) -> CandidateInsight:
    insight.correctness = validate_dimension(
        insight.correctness
    )
    insight.evidence_support = validate_dimension(
        insight.evidence_support
    )
    insight.novelty = validate_dimension(
        insight.novelty
    )
    insight.non_obviousness = validate_dimension(
        insight.non_obviousness
    )
    insight.relation_strength = validate_dimension(
        insight.relation_strength
    )
    insight.change_significance = validate_dimension(
        insight.change_significance
    )
    insight.decision_relevance = validate_dimension(
        insight.decision_relevance
    )

    # IMPORTANT:
    # Mechanical gate only promotes candidates when the state already contains
    # enough positive evidence. It does not invent novelty.
    strong_evidence = (
        insight.evidence_support == "HIGH"
        or len(
            insight.evidence
        ) >= 2
    )

    meaningful_structure = (
        insight.relations
        or insight.engine_contributions
    )

    meaningful_novelty = (
        insight.novelty in {
            "MEDIUM",
            "HIGH",
        }
        or insight.non_obviousness in {
            "MEDIUM",
            "HIGH",
        }
    )

    meaningful_change = (
        insight.change_significance in {
            "MEDIUM",
            "HIGH",
        }
    )

    if (
        strong_evidence
        and meaningful_structure
        and (
            meaningful_novelty
            or meaningful_change
        )
    ):
        insight.main_intelligence = True

        if (
            insight.novelty == "HIGH"
            or insight.non_obviousness == "HIGH"
        ):
            insight.id_added_value = "HIGH"
        else:
            insight.id_added_value = "MEDIUM"

        insight.id_added_value_reason = (
            "Supported by structured evidence plus explicit relation, "
            "novelty/non-obviousness, or material change."
        )
    else:
        insight.main_intelligence = False
        insight.id_added_value = "NONE"
        insight.id_added_value_reason = (
            "Not enough evidence-backed novelty, non-obviousness, relation, "
            "or change significance to qualify for main intelligence."
        )

    return insight


# ============================================================================
# AUDITABLE TRACE
# ============================================================================

def build_trace(
    state: IntelligenceState,
) -> None:
    state.analytical_trace = [
        {
            "step": 1,
            "name": "Evidence",
            "status": (
                AVAILABLE
                if state.evidence
                else NOT_AVAILABLE
            ),
            "references": [
                x.evidence_id
                for x in state.evidence
                if x.evidence_id
            ],
        },
        {
            "step": 2,
            "name": "Relationship",
            "status": (
                AVAILABLE
                if state.relations
                else NOT_AVAILABLE
            ),
            "references": [
                x.relation_id
                for x in state.relations
            ],
        },
        {
            "step": 3,
            "name": "Change",
            "status": (
                AVAILABLE
                if state.state_changes
                else NOT_AVAILABLE
            ),
            "references": state.state_changes,
        },
        {
            "step": 4,
            "name": "Hypothesis",
            "status": (
                AVAILABLE
                if state.hypotheses
                else NOT_AVAILABLE
            ),
            "references": [
                x.hypothesis_id
                for x in state.hypotheses
            ],
        },
        {
            "step": 5,
            "name": "Red Team",
            "status": (
                AVAILABLE
                if state.red_team_findings
                else NOT_AVAILABLE
            ),
            "references": [
                x.finding_id
                for x in state.red_team_findings
            ],
        },
        {
            "step": 6,
            "name": "Red Team Findings",
            "status": (
                AVAILABLE
                if state.red_team_findings
                else NOT_AVAILABLE
            ),
            "references": [
                {
                    "finding_id": x.finding_id,
                    "result": x.result,
                    "impact": x.impact,
                    "confidence_before": x.confidence_before,
                    "confidence_after": x.confidence_after,
                }
                for x in state.red_team_findings
            ],
        },
        {
            "step": 7,
            "name": "Re-fusion",
            "status": (
                AVAILABLE
                if state.refusion_changes
                else NOT_AVAILABLE
            ),
            "references": [
                asdict(x)
                for x in state.refusion_changes
            ],
        },
        {
            "step": 8,
            "name": "Judgment",
            "status": (
                AVAILABLE
                if state.hypotheses
                else NOT_AVAILABLE
            ),
            "references": [
                {
                    "hypothesis_id": x.hypothesis_id,
                    "confidence": x.confidence,
                }
                for x in state.hypotheses
            ],
        },
        {
            "step": 9,
            "name": "Forecast",
            "status": (
                AVAILABLE
                if state.forecasts
                else NOT_AVAILABLE
            ),
            "references": [
                asdict(x)
                for x in state.forecasts
            ],
        },
        {
            "step": 10,
            "name": "Falsifier",
            "status": (
                AVAILABLE
                if state.falsifiers
                else NOT_AVAILABLE
            ),
            "references": state.falsifiers,
        },
    ]


# ============================================================================
# REPORT
# ============================================================================

def bullet_lines(
    items: Iterable[Any],
    empty: str = "- None identified.",
) -> str:
    values = [
        str(x)
        for x in items
        if x not in (
            None,
            "",
        )
    ]

    if not values:
        return empty

    return "\n".join(
        f"- {value}"
        for value in values
    )


def render_report(
    state: IntelligenceState,
) -> str:
    main = [
        x
        for x in state.selected_insights
        if x.main_intelligence
    ]

    main_text = "\n\n".join(
        [
            "\n".join(
                [
                    f"### {x.insight_id}",
                    f"**Claim:** {x.claim}",
                    f"**Observation:** {x.observation or 'Not supplied.'}",
                    f"**Change:** {x.change or 'Not supplied.'}",
                    f"**Why it matters:** {x.interpretation or 'Not supplied.'}",
                    f"**ID added value:** {x.id_added_value}",
                    f"**Reason:** {x.id_added_value_reason or 'Not supplied.'}",
                ]
            )
            for x in main
        ]
    )

    if not main_text:
        main_text = (
            "No material new intelligence identified by the current "
            "mechanical gate."
        )

    hypothesis_text = "\n\n".join(
        [
            "\n".join(
                [
                    f"### {x.hypothesis_id}",
                    x.statement,
                    f"- Confidence: {x.confidence}",
                    f"- Supporting evidence: {', '.join(x.supporting_evidence) or 'None listed'}",
                    f"- Contradicting evidence: {', '.join(x.contradicting_evidence) or 'None listed'}",
                    f"- Uncertainty: {', '.join(x.uncertainties) or 'None listed'}",
                ]
                + (
                    [
                        f"- Falsifiable observable: {x.falsifiable_observable}",
                        f"- Observable window: {x.observable_window_days}",
                    ]
                    if x.falsifiable_observable
                    else [
                        "- Falsification condition: NOT AVAILABLE"
                    ]
                )
            )
            for x in state.hypotheses
        ]
    ) or "No structured hypotheses available."

    red_text = "\n\n".join(
        [
            "\n".join(
                [
                    f"### {x.finding_id}",
                    f"- Target: {x.target or 'UNKNOWN'}",
                    f"- Attack: {x.attack_type}",
                    f"- Result: {x.result}",
                    f"- Evidence: {', '.join(x.evidence_used) or 'None listed'}",
                    f"- Finding: {x.finding or 'None supplied.'}",
                    f"- Impact: {x.impact or 'Not supplied.'}",
                    f"- Confidence: {x.confidence_before} → {x.confidence_after}",
                ]
            )
            for x in state.red_team_findings
        ]
    ) or "No structured Red Team finding available."

    engine_text = "\n\n".join(
        [
            "\n".join(
                [
                    f"### {x.engine}",
                    f"- Type: {x.signal_type}",
                    f"- Status: {x.status}",
                    f"- Readiness: {x.readiness}",
                    f"- Boundary: {x.interpretation_boundary or 'Not supplied.'}",
                    f"- Provenance: {', '.join(x.provenance) or 'None listed'}",
                ]
            )
            for x in state.engine_signals
        ]
    ) or "No structured engine signals available."

    forecast_text = "\n\n".join(
        [
            "\n".join(
                [
                    f"### Forecast {index}",
                    f"- Prediction: {x.prediction}",
                    f"- Horizon: {x.time_horizon or 'Not supplied.'}",
                    f"- Confidence: {x.confidence}",
                    f"- Leading indicators: {', '.join(x.leading_indicators) or 'None listed'}",
                    f"- Alternative scenario: {x.alternative_scenario or 'None listed'}",
                ]
            )
            for index, x in enumerate(
                state.forecasts,
                start=1,
            )
        ]
    ) or "No structured forecast is currently available."

    trace_text = "\n\n".join(
        [
            "\n".join(
                [
                    f"### Step {x.get('step')}: {x.get('name')}",
                    f"- Status: {x.get('status')}",
                    f"- References: "
                    + json.dumps(
                        x.get("references"),
                        ensure_ascii=False,
                    ),
                ]
            )
            for x in state.analytical_trace
        ]
    )

    degradation_text = (
        "\n".join(
            [
                "- "
                + str(item.get("component"))
                + ": "
                + str(item.get("status"))
                + " — "
                + str(item.get("impact"))
                for item in state.degradation
            ]
        )
        if state.degradation
        else "- None recorded."
    )

    return "\n\n".join(
        [
            "# INTELLIGENCE BRIEF",
            f"Generated: {utc_now()}",
            "",
            "## 1. COMMANDER QUESTION",
            str(
                state.mission.get(
                    "question"
                )
                or "Not supplied."
            ),
            "",
            "## 2. EXECUTIVE INTELLIGENCE",
            main_text,
            "",
            "## 3. WHAT CHANGED",
            bullet_lines(
                state.state_changes,
                "- No structured state change available.",
            ),
            "",
            "## 4. WHY IT MATTERS",
            bullet_lines(
                [
                    x.interpretation
                    for x in main
                    if x.interpretation
                ],
                "- No separate interpretation supplied.",
            ),
            "",
            "## 5. CURRENT INTELLIGENCE STATE",
            json.dumps(
                safe_json(
                    state.world_state
                ),
                ensure_ascii=False,
                indent=2,
            ),
            "",
            "## 6. EVIDENCE PICTURE",
            (
                "\n".join(
                    [
                        f"- `{x.evidence_id or 'UNKNOWN-ID'}`"
                        + (
                            f" — {x.statement}"
                            if x.statement
                            else ""
                        )
                        for x in state.evidence[:50]
                    ]
                )
                or "No structured evidence available."
            ),
            "",
            "## 7. ANALYTICAL SYNTHESIS",
            engine_text,
            "",
            "## 8. HYPOTHESES",
            hypothesis_text,
            "",
            "## 9. RED TEAM",
            red_text,
            "",
            "## 10. UPDATED JUDGMENT",
            hypothesis_text,
            "",
            "## 11. FORECAST",
            forecast_text,
            "",
            "## 12. UNCERTAINTY / UNKNOWN",
            "### Uncertainty",
            bullet_lines(
                state.uncertainties
            ),
            "",
            "### Unknowns",
            bullet_lines(
                state.unknowns
            ),
            "",
            "## 13. KILL-SWITCH",
            (
                "\n\n".join(
                    [
                        "\n".join(
                            [
                                f"### {x.get('hypothesis_id', 'UNKNOWN')}",
                                f"- Observable: {x.get('falsifiable_observable')}",
                                f"- Window: {x.get('window_days')}",
                                "- Action: Re-open / revise associated judgment when triggered.",
                            ]
                        )
                        for x in state.falsifiers
                    ]
                )
                if state.falsifiers
                else "No falsifiable observable exists in the current hypothesis state."
            ),
            "",
            "## 14. WATCH",
            bullet_lines(
                [
                    json.dumps(
                        x,
                        ensure_ascii=False,
                    )
                    for x in state.watch_targets
                ],
                "- No watcher target available.",
            ),
            "",
            "## 15. ID ADDED VALUE",
            bullet_lines(
                [
                    (
                        f"{x.insight_id}: "
                        f"{x.id_added_value} — "
                        f"{x.id_added_value_reason}"
                    )
                    for x in state.selected_insights
                ],
                "- No candidate insight passed the current gate.",
            ),
            "",
            "## APPENDIX",
            "### Analytical Trace",
            trace_text or "No trace available.",
            "",
            "### Agent Contributions",
            json.dumps(
                safe_json(
                    state.agent_contributions
                ),
                ensure_ascii=False,
                indent=2,
            ),
            "",
            "### Engine Usage",
            json.dumps(
                safe_json(
                    state.engine_usage
                ),
                ensure_ascii=False,
                indent=2,
            ),
            "",
            "### Degradation",
            degradation_text,
        ]
    )


# ============================================================================
# LLM BOUNDARY
# ============================================================================

SYNTHESIS_PROMPT = r"""
You are the synthesis layer of a real multi-agent intelligence department.

You are receiving an existing, structured INTELLIGENCE_STATE produced by
real system components.

DO NOT invent anything.

You may:
- explain relationships already present;
- compare current state with previous state;
- identify the most relevant findings;
- synthesize multiple existing domain signals;
- clearly label inference vs fact;
- produce a forecast only when supported by existing structured state.

You must NOT:
- invent sources;
- invent numbers;
- invent evidence;
- invent engine outputs;
- invent relationships;
- invent watcher conditions;
- invent falsifiers;
- invent confidence values;
- claim causal proof from TE alone;
- claim truth from QUBO optimization alone;
- hide degraded or unavailable components.

Never output private chain-of-thought.

Return only a compact structured result describing:
- selected insights;
- interpretation;
- explicit uncertainty;
- forecast wording if a real structured forecast exists or can be safely
  derived from the supplied state;
- ID-added-value explanation.

If the state contains no material new intelligence, return:
NO_MATERIAL_NEW_INTELLIGENCE
"""


def build_llm_context(
    state: IntelligenceState,
) -> dict[str, Any]:
    return {
        "system_instruction": SYNTHESIS_PROMPT,
        "intelligence_state": safe_json(
            state
        ),
    }


def optional_llm_synthesis(
    state: IntelligenceState,
) -> dict[str, Any]:
    """
    LLM is OFF by default.

    If enabled, this function still requires an existing repository-side
    JSON generation function. It does not import or create a new paid API
    client by itself.
    """

    if not LLM_ENABLED:
        return {
            "status": "LLM_DISABLED",
        }

    discovered = discover_function(
        "generate_json",
        [
            ("intel_llm_client", "generate_json"),
            ("intel_llm", "generate_json"),
            ("llm_client", "generate_json"),
        ],
    )

    if discovered.function is None:
        return {
            "status": NOT_IMPLEMENTED,
            "reason": (
                "No real repository JSON synthesis interface was discovered."
            ),
        }

    context = build_llm_context(
        state
    )

    try:
        result = invoke(
            discovered.function,
            prompt=context[
                "system_instruction"
            ],
            context=context[
                "intelligence_state"
            ],
        )

        return {
            "status": AVAILABLE,
            "result": safe_json(
                result
            ),
        }

    except Exception as exc:
        return {
            "status": DEGRADED,
            "error": (
                f"{type(exc).__name__}: {exc}"
            ),
        }


# ============================================================================
# FINALIZATION
# ============================================================================

def finalize_state(
    state: IntelligenceState,
) -> IntelligenceState:
    state.hypotheses = dedupe_hypotheses(
        state.hypotheses
    )

    populate_falsifiers(
        state
    )

    extract_existing_forecasts(
        state
    )

    build_trace(
        state
    )

    return state


# ============================================================================
# DETERMINISTIC TEST FIXTURE
# ============================================================================

def synthetic_state() -> IntelligenceState:
    state = IntelligenceState(
        state_id="TEST-FS-V2",
        mission={
            "question": (
                "Synthetic test: does a structural relationship "
                "change matter?"
            )
        },
    )

    state.evidence = [
        EvidenceRef(
            evidence_id="E1",
            source_url="synthetic://E1",
            publisher="Synthetic-A",
            statement="A changed.",
        ),
        EvidenceRef(
            evidence_id="E2",
            source_url="synthetic://E2",
            publisher="Synthetic-B",
            statement="B changed independently.",
        ),
    ]

    state.relations = [
        RelationRef(
            relation_id="R1",
            relation_type="new_bridge",
            subject="A",
            object="B",
            engine="topology",
            provenance=[
                "synthetic-topology",
            ],
        )
    ]

    state.engine_signals = [
        EngineSignal(
            engine="TE",
            signal_type="temporal",
            status=NOT_READY,
            readiness=NOT_READY,
            interpretation_boundary=(
                "Cold-start: do not infer temporal direction."
            ),
        ),
        EngineSignal(
            engine="QUBO",
            signal_type="optimization",
            status=AVAILABLE,
            readiness=AVAILABLE,
            value={
                "selected_by_optimization": True
            },
            interpretation_boundary=(
                "Optimization selection does not prove truth."
            ),
        ),
    ]

    state.hypotheses = [
        HypothesisState(
            hypothesis_id="H1",
            statement=(
                "A and B are entering a new coupled state."
            ),
            confidence=0.70,
            supporting_evidence=[
                "E1",
                "E2",
            ],
            falsifiable_observable=(
                "An independent observation shows that the "
                "A-B relationship is absent."
            ),
            observable_window_days=7,
        )
    ]

    state.state_changes = [
        {
            "type": "synthetic_change",
            "from": "baseline",
            "to": "current",
            "reference": "E1",
        }
    ]

    state.candidate_insights = [
        CandidateInsight(
            insight_id="I1",
            claim=(
                "A-B relationship is newly structural rather than "
                "a simple co-occurrence."
            ),
            observation="A and B both changed.",
            change="A-B bridge is new.",
            relations=[
                "R1"
            ],
            evidence=[
                "E1",
                "E2",
            ],
            interpretation=(
                "The combined evidence is more informative than "
                "either observation alone."
            ),
            novelty="HIGH",
            non_obviousness="HIGH",
            evidence_support="HIGH",
            relation_strength="HIGH",
            change_significance="HIGH",
            decision_relevance="MEDIUM",
            engine_contributions=[
                "topology:R1",
            ],
        ),
        CandidateInsight(
            insight_id="I2",
            claim=(
                "The price may increase if supply falls."
            ),
            novelty="LOW",
            non_obviousness="LOW",
            evidence_support="LOW",
            relation_strength="LOW",
            change_significance="LOW",
            decision_relevance="LOW",
        ),
    ]

    return state


# ============================================================================
# SELF TESTS
# ============================================================================

def run_self_tests() -> dict[str, Any]:
    tests: list[tuple[str, Callable[[], None]]] = []

    def test_falsifier_generation() -> None:
        state = synthetic_state()
        finalize_state(
            state
        )
        assert len(
            state.falsifiers
        ) == 1
        assert state.falsifiers[0][
            "hypothesis_id"
        ] == "H1"

    def test_not_ready_blocks_inference() -> None:
        state = synthetic_state()
        signal = next(
            x
            for x in state.engine_signals
            if x.engine == "TE"
        )
        assert signal.status == NOT_READY
        assert engine_can_participate(
            signal
        ) is False

    def test_ready_engine_can_participate() -> None:
        state = synthetic_state()
        signal = next(
            x
            for x in state.engine_signals
            if x.engine == "QUBO"
        )
        assert signal.status == AVAILABLE
        assert engine_can_participate(
            signal
        ) is True

    def test_value_gate_rejects_obvious() -> None:
        state = synthetic_state()
        insight = state.candidate_insights[1]

        gate_candidate_insight(
            insight
        )

        assert insight.main_intelligence is False
        assert insight.id_added_value == "NONE"

    def test_value_gate_accepts_structured_non_obvious() -> None:
        state = synthetic_state()
        insight = state.candidate_insights[0]

        gate_candidate_insight(
            insight
        )

        assert insight.main_intelligence is True
        assert insight.id_added_value in {
            "HIGH",
            "MEDIUM",
        }

    def test_trace_has_ten_steps() -> None:
        state = synthetic_state()
        finalize_state(
            state
        )
        assert [
            x["step"]
            for x in state.analytical_trace
        ] == list(
            range(
                1,
                11,
            )
        )

    def test_report_contains_core_sections() -> None:
        state = synthetic_state()

        finalize_state(
            state
        )

        for insight in state.candidate_insights:
            gate_candidate_insight(
                insight
            )

        state.selected_insights = list(
            state.candidate_insights
        )

        report = render_report(
            state
        )

        required = [
            "## 2. EXECUTIVE INTELLIGENCE",
            "## 8. HYPOTHESES",
            "## 9. RED TEAM",
            "## 13. KILL-SWITCH",
            "## 15. ID ADDED VALUE",
            "### Analytical Trace",
        ]

        for section in required:
            assert section in report

    def test_llm_disabled_by_default() -> None:
        # Environment should normally keep this false.
        # Test boundary shape rather than making a call.
        if not LLM_ENABLED:
            state = synthetic_state()
            result = optional_llm_synthesis(
                state
            )
            assert result["status"] == "LLM_DISABLED"

    def test_safe_json_is_serializable() -> None:
        state = synthetic_state()
        payload = safe_json(
            state
        )
        json.dumps(
            payload,
            ensure_ascii=False,
        )

    tests.extend(
        [
            (
                "falsifier_generation",
                test_falsifier_generation,
            ),
            (
                "not_ready_blocks_inference",
                test_not_ready_blocks_inference,
            ),
            (
                "ready_engine_can_participate",
                test_ready_engine_can_participate,
            ),
            (
                "value_gate_rejects_obvious",
                test_value_gate_rejects_obvious,
            ),
            (
                "value_gate_accepts_structured_non_obvious",
                test_value_gate_accepts_structured_non_obvious,
            ),
            (
                "trace_has_ten_steps",
                test_trace_has_ten_steps,
            ),
            (
                "report_contains_core_sections",
                test_report_contains_core_sections,
            ),
            (
                "llm_disabled_by_default",
                test_llm_disabled_by_default,
            ),
            (
                "safe_json_is_serializable",
                test_safe_json_is_serializable,
            ),
        ]
    )

    passed = 0
    failures: list[str] = []

    for name, test in tests:
        try:
            test()
            passed += 1
        except Exception as exc:
            failures.append(
                f"{name}: {type(exc).__name__}: {exc}"
            )

    return {
        "tests": len(tests),
        "passed": passed,
        "failed": len(failures),
        "failures": failures,
    }


# ============================================================================
# PERSISTENCE
# ============================================================================

def save_state(
    state: IntelligenceState,
    path: Path,
) -> None:
    path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    path.write_text(
        json.dumps(
            safe_json(
                state
            ),
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def save_report(
    state: IntelligenceState,
    path: Path,
) -> None:
    path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    path.write_text(
        render_report(
            state
        ),
        encoding="utf-8",
    )


# ============================================================================
# DISCOVERY REPORT
# ============================================================================

def discovery_report() -> dict[str, Any]:
    discovered = discover_functions()

    return {
        "timestamp_utc": utc_now(),
        "INTEL_LLM_ENABLED": LLM_ENABLED,
        "ID_FINAL_SPARK_ENABLED": FINAL_SPARK_ENABLED,
        "functions": {
            name: {
                "module": ref.module,
                "attribute": ref.attribute,
                "status": ref.status,
                "error": ref.error,
            }
            for name, ref in discovered.items()
        },
        "architecture_notes": [
            "Intel Manager is the formal COMMAND/CHECK/REPORT boundary.",
            "Final Spark is an integration layer, not a replacement architecture.",
            "Existing engine readiness controls participation.",
            "NOT_READY must not be converted into inference.",
            "Missing capability is explicitly marked rather than fabricated.",
        ],
    }


# ============================================================================
# CLI
# ============================================================================

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "ID Final Spark v2 — conservative multi-agent intelligence fusion"
        )
    )

    parser.add_argument(
        "--discover",
        action="store_true",
        help="Inspect existing repository callables.",
    )

    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run deterministic local tests.",
    )

    parser.add_argument(
        "--render-test",
        action="store_true",
        help="Render a deterministic synthetic report.",
    )

    parser.add_argument(
        "--save-report",
        default=None,
        help="Optional output path for render test.",
    )

    parser.add_argument(
        "--save-state",
        default=None,
        help="Optional output path for synthetic state.",
    )

    parser.add_argument(
        "--llm-check",
        action="store_true",
        help="Display LLM lock status.",
    )

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if args.self_test:
        result = run_self_tests()

        print(
            json.dumps(
                result,
                ensure_ascii=False,
                indent=2,
            )
        )

        return (
            0
            if result["failed"] == 0
            else 1
        )

    if args.discover:
        print(
            json.dumps(
                discovery_report(),
                ensure_ascii=False,
                indent=2,
            )
        )

    if args.llm_check:
        print(
            json.dumps(
                {
                    "INTEL_LLM_ENABLED": LLM_ENABLED,
                    "status": (
                        "ENABLED"
                        if LLM_ENABLED
                        else "LOCKED"
                    ),
                },
                ensure_ascii=False,
                indent=2,
            )
        )

    if args.render_test:
        state = synthetic_state()

        finalize_state(
            state
        )

        for insight in state.candidate_insights:
            gate_candidate_insight(
                insight
            )

        state.selected_insights = list(
            state.candidate_insights
        )

        report = render_report(
            state
        )

        if args.save_report:
            report_path = Path(
                args.save_report
            )
            save_report(
                state,
                report_path,
            )
            print(
                f"report={report_path}"
            )
        else:
            print(
                report
            )

        if args.save_state:
            state_path = Path(
                args.save_state
            )
            save_state(
                state,
                state_path,
            )
            print(
                f"state={state_path}"
            )

    if not any(
        [
            args.discover,
            args.self_test,
            args.render_test,
            args.llm_check,
        ]
    ):
        parser.print_help()

    return 0


if __name__ == "__main__":
    raise SystemExit(
        main()
    )
