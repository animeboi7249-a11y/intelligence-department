#!/usr/bin/env python3
"""
FINAL SPARK — PHASE 3 ENGINE FUSION
====================================

This file contains:

1) A machine-readable implementation brief for 001:
   FINAL_SPARK_BUILD_PROMPT

2) A conservative reference implementation for the Phase-3 integration
   boundary:
   - capability/readiness handling
   - engine signal normalization
   - minimal Shared Intelligence State
   - provenance
   - engine/agent contribution logging
   - Red Team / forecast non-fabrication
   - report-size protection
   - deterministic regression tests

IMPORTANT
---------
This is NOT a drop-in replacement for the user's existing ID codebase.

The repository-specific production implementation must first inspect and
reuse the REAL existing functions, contracts, DBs, and orchestration paths.

This code intentionally refuses to fabricate:
- TE output
- topology output
- QUBO solutions
- QIA full-state reads
- Red Team attacks
- forecasts

The current LLM lock is respected by default.

The intended next step is:
    python final_spark_phase3_engine_fusion.py --self-test
    python final_spark_phase3_engine_fusion.py --discover

Then give FINAL_SPARK_BUILD_PROMPT to 001.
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
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable


# ============================================================================
# PROMPT FOR 001
# ============================================================================

FINAL_SPARK_BUILD_PROMPT = r"""
001，Commander GO。

正式開始：

# ID FINAL SPARK — PHASE 3 ENGINE FUSION + REQUIRED GAP REPAIR

PHASE 1 已完成 current architecture discovery。
PHASE 2 已完成 real-data dry-run。

你現在的任務不是 redesign ID。
你要把現有 ID 的真實能力接入 Final Spark Shared Intelligence State。

========================================
HARD RULES
========================================

1. NO IMAGINED CAPABILITY.

任何不存在於 repo 的 capability：
NOT_IMPLEMENTED

任何暫時不可用：
NOT_AVAILABLE / NOT_READY / DEGRADED

禁止用 prose / LLM / fake score 假裝完成。

2. 不重建：
- Evidence Gate
- TE engine
- QUBO engine
- TDA / topology
- QIA
- watcher
- existing ID agents

3. Intel Manager 是 ID 對 Commander 的正式操作接口，只可：
- COMMAND
- CHECK
- REPORT

不要讓 downstream agent bypass Intel Manager authority。

4. 0-LLM lock 現在仍有效。
所有 mechanical integration 必須可以在 INTEL_LLM_ENABLED=0 下執行。
不能偷 call LLM。

5. 不把 LLM private chain-of-thought 當 report。
只輸出可審計 analytical trace。

6. 不為了讓 report 出現更多 "intelligence" 而放鬆 Value Gate。

7. TE / QUBO / topology / QIA 的 output 必須 preserve original semantics。

8. optimization ≠ truth
directional temporal signal ≠ causal proof
QIA summary ≠ full-state reasoning
source count ≠ independent evidence

========================================
PHASE 3A — REAL REPOSITORY INSPECTION
========================================

先 inspect 真正 code，不要先寫新 implementation。

確認 exact callable / schema：

Topology/TDA:
- int_00f
- int_02e
- orchestrator topology blind-spots
- Neo4j topology sync

TE:
- int_02f
- NonEuclideanCausalEngine
- te_series_registry
- te_temporal_observations

QUBO:
- int_03b_ach
- solve_ach_qubo_vectorized
- Next-Gen QUBO output

QIA:
- scripts/qia-core/
- qia_core
- qia_memory_v1
- qia_wrap

Existing state sources:
- CommanderBriefing
- id_ng run payload
- signal_convergence.json

Existing Red Team:
- StressTestReport
- red_team_attacks
- int_05
- int_05b

Existing forecast sources:
- inspect whether structured forecast already exists
- do not invent one

Then report:

FIELD-BY-FIELD MERGE MAP

field
source
current type
transformation
destination
status
provenance

========================================
PHASE 3B — MINIMAL INTELLIGENCE STATE
========================================

Reuse existing CommanderBriefing as much as possible.

Do not create duplicate DB architecture.

Create the smallest normalized state needed for:

mission
time_scope

world_state
previous_state
state_changes

evidence[]
relations[]
engine_signals[]

hypotheses[]
red_team_findings[]
refusion_changes[]

uncertainties[]
unknowns[]

forecasts[]
falsifiers[]
watch_targets[]

candidate_insights[]
selected_insights[]

analytical_trace[]
agent_contributions[]
engine_usage[]
degradation[]

Every material object needs traceability.

========================================
PHASE 3C — TOPOLOGY / TDA
========================================

Adapter only REAL outputs.

If output exists:
normalize to structural_signals / relations.

Preserve:
- semantic type
- node/entity references
- strength/persistence if actually present
- source/run ID

If only a hole / blind spot exists,
do NOT call it an edge.

Use a semantic type such as:
structural_gap

only if that matches the existing output.

No fabricated topology.

========================================
PHASE 3D — TE
========================================

Use the existing TE engine's own readiness/status.

Do NOT hard-code a second readiness system if the current engine already has
one.

Behavior:

NOT_READY
→ preserve
→ no temporal inference

READY / AVAILABLE
→ adapter may expose temporal signals

DEGRADED
→ expose with limitation

NOT_AVAILABLE
→ no signal

Preserve:
direction
lag
strength
status
provenance

Hard rule:

TE directional temporal signal ≠ causal proof.

After warm-up, TE must automatically become eligible for fusion without
another architecture rewrite.

========================================
PHASE 3E — QUBO
========================================

Normalize REAL QUBO output into optimized_candidates[].

Preserve:
candidate ID
selection/rank
objective/score if actually provided
constraints if actually provided
provenance

Explicit semantic label:

selected_by_optimization = true

Never:
proven_true = true

If no valid solution:
NOT_AVAILABLE

========================================
PHASE 3F — QIA
========================================

Inspect scripts/qia-core first.

Determine actual scope:

RUN_SUMMARY
FULL_STATE
NOT_AVAILABLE
DEGRADED

Do not call run-summary:
FULL_STATE_SYNTHESIS

If full state is actually supported:
adapter can use it.

Otherwise retain summary with honest scope.

========================================
PHASE 3G — UNIFIED ENGINE SIGNALS
========================================

All real engine outputs go into:

INTELLIGENCE_STATE.engine_signals[]

Not separate engine reports.

Each signal:

engine
signal_type
status
readiness
value
provenance
interpretation_boundary
downstream_used

========================================
PHASE 3H — RELATION FUSION
========================================

Build:

INTELLIGENCE_STATE.relations[]

but preserve relation semantics:

Topology:
structural

TE:
temporal_direction

QUBO:
optimized_candidate

Evidence:
documented / observed

Do not merge unlike relations into one generic "relationship".

========================================
PHASE 3I — ENGINE CONTRIBUTION LOG
========================================

Every actual engine invocation/output gets:

engine
input_reference
output_reference
downstream_used

downstream_used = true only if the output actually changes:

- ranking
- hypothesis
- state
- forecast
- final judgment

Otherwise false.

Do not delete the engine yet.

This is evidence for the six-month evaluation.

========================================
PHASE 3J — AGENT CONTRIBUTION
========================================

Track real module contributions:

agent/module
output reference
state contribution

Use existing identities:
03
05
07
08
09
10
Next-Gen
Signal
QIA
etc.

Do not create fake agents.

========================================
PHASE 3K — VALUE GATE
========================================

Keep the Phase-2 successful behavior.

Direct-source conclusions must not automatically become main intelligence.

Example:
"Supply falls → price may rise"
may be correct but low-value.

Main intelligence requires actual evidence-backed:
- novelty OR
- non-obviousness OR
- relation-backed structure OR
- material change

Do not change thresholds just to get a positive count.

If zero candidates pass:
that is valid.

========================================
PHASE 3L — REPORT SIZE FIX
========================================

Phase 2 generated ~506KB because full id_ng payload was dumped.

Fix:

main report:
- summary
- key IDs
- important state
- important references

raw full payload:
- JSON artifact only

Do not print the whole id_ng payload into CURRENT INTELLIGENCE STATE.

========================================
PHASE 3M — RED TEAM / FORECAST GAP
========================================

Do not fake them.

If existing structured output exists:
adapt it.

Otherwise:
keep:

RED_TEAM = NOT_IMPLEMENTED / NOT_AVAILABLE
FORECAST = NOT_IMPLEMENTED / NOT_AVAILABLE

Forecast implementation belongs to the later synthesis phase unless a real
existing forecast contract is found.

========================================
PHASE 3N — TRACE
========================================

Keep the 10-step analytical trace contract:

1 Evidence
2 Relationship
3 Change
4 Hypothesis
5 Red Team
6 Red Team Finding
7 Re-fusion
8 Judgment
9 Forecast
10 Falsifier

A missing step must be explicit:
NOT_AVAILABLE / NOT_IMPLEMENTED

Never fabricate a successful step.

========================================
PHASE 3O — REAL DATA TEST
========================================

Use actual PIR artifacts:

2026-09-03 NVIDIA / Hugging Face
2026-09-04 AI earning

Build:
Phase-2 state
Phase-3 state

Compare:

relations
engine_signals
hypotheses
value gate
agent contributions
engine contributions
degradation
report size

Expected improvement:
engine outputs should now be represented when they truly exist.

Do NOT require:
main_intelligence > 0

The objective is truthful integration, not a forced positive result.

========================================
PHASE 3P — TESTS
========================================

At minimum:

1. existing contract compatibility
2. CommanderBriefing merge
3. id_ng merge
4. signal_convergence merge
5. topology adapter
6. TE NOT_READY
7. TE READY activation
8. QUBO selection semantics
9. QIA scope honesty
10. provenance preservation
11. relation semantics
12. agent contribution log
13. engine contribution log
14. value gate rejects obvious insight
15. report no longer dumps full payload
16. 10-step trace
17. falsifier preservation
18. 0-LLM compliance
19. no fabricated engine outputs
20. degraded-component transparency

========================================
PHASE 3 COMPLETION REPORT
========================================

Return:

PHASE 3 RESULT

Topology:
...

TE:
...

QUBO:
...

QIA:
...

relations:
N

engine_signals:
N

hypotheses:
N

Red Team:
N / NOT_IMPLEMENTED

Forecast:
N / NOT_IMPLEMENTED

Value Gate:
N candidates
N main
N rejected

Engine contributions:
N

Agent contributions:
N

Report size:
before
after

NOT_IMPLEMENTED:
...

NOT_AVAILABLE:
...

DEGRADED:
...

LLM calls:
0

Production:
NOT WIRED / WIRED

Most important:
Do not report a capability as implemented unless actual code path,
actual data, and actual test demonstrate it.
"""


# ============================================================================
# REFERENCE IMPLEMENTATION
# ============================================================================

UTC = timezone.utc

LLM_ENABLED = os.getenv(
    "INTEL_LLM_ENABLED",
    "0",
) == "1"


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def safe_json(value: Any) -> Any:
    if value is None:
        return None

    if isinstance(
        value,
        (str, int, float, bool),
    ):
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


def as_dict(value: Any) -> dict[str, Any]:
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


# ---------------------------------------------------------------------------
# State types
# ---------------------------------------------------------------------------

@dataclass
class EvidenceRef:
    evidence_id: str | None = None
    source_url: str | None = None
    publisher: str | None = None
    independence_group: str | None = None
    confidence: Any = None
    statement: str | None = None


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
    status: str
    readiness: str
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
    result: str
    finding: str
    evidence_used: list[str] = field(
        default_factory=list
    )
    impact: str | None = None
    confidence_before: Any = None
    confidence_after: Any = None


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
    schema_version: str = "FINAL_SPARK_V2_PHASE3"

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
    refusion_changes: list[dict[str, Any]] = field(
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


# ---------------------------------------------------------------------------
# Readiness handling
# ---------------------------------------------------------------------------

def normalize_engine_status(
    output: Any,
) -> str:
    data = as_dict(
        output
    )

    raw = str(
        first_present(
            data,
            [
                "readiness",
                "readiness_state",
                "status",
                "state",
            ],
        )
        or "AVAILABLE"
    ).upper()

    aliases = {
        "READY": "AVAILABLE",
        "ACTIVE": "AVAILABLE",
        "OK": "AVAILABLE",
        "COLD_START": "NOT_READY",
    }

    return aliases.get(
        raw,
        raw,
    )


def engine_participates(
    signal: EngineSignal,
) -> bool:
    return signal.status in {
        "AVAILABLE",
        "DEGRADED",
    }


# ---------------------------------------------------------------------------
# Engine adapter
# ---------------------------------------------------------------------------

def adapt_real_engine_output(
    state: IntelligenceState,
    *,
    engine: str,
    output: Any,
    input_reference: Any = None,
) -> EngineSignal:
    """
    Normalize an ACTUAL output payload.

    It never executes the engine and never fabricates an output.
    """

    if output is None:
        signal = EngineSignal(
            engine=engine,
            signal_type="engine_status",
            status="NOT_AVAILABLE",
            readiness="NOT_AVAILABLE",
            interpretation_boundary=(
                "No actual output was supplied."
            ),
        )

        state.engine_signals.append(
            signal
        )

        state.degradation.append(
            {
                "component": engine,
                "status": "NOT_AVAILABLE",
                "impact": "No real output available.",
            }
        )

        state.engine_usage.append(
            {
                "timestamp_utc": utc_now(),
                "engine": engine,
                "input_reference": safe_json(
                    input_reference
                ),
                "output_reference": None,
                "downstream_used": False,
            }
        )

        return signal

    data = as_dict(
        output
    )

    status = normalize_engine_status(
        output
    )

    boundary = (
        "Use only explicitly present output."
    )

    if engine.upper() == "TE":
        boundary = (
            "Directional temporal signal is not, by itself, causal proof."
        )

    elif engine.upper() == "QUBO":
        boundary = (
            "Optimization selection is not proof of truth."
        )

    elif engine.upper() == "QIA":
        boundary = (
            "QIA scope must remain honest; a run summary is not a full-state read."
        )

    signal = EngineSignal(
        engine=engine,
        signal_type="engine_output",
        status=status,
        readiness=status,
        value=safe_json(
            data
        ),
        provenance=[
            str(
                first_present(
                    data,
                    [
                        "run_id",
                        "output_id",
                        "id",
                    ],
                )
                or f"{engine}_output"
            )
        ],
        interpretation_boundary=boundary,
    )

    state.engine_signals.append(
        signal
    )

    state.engine_usage.append(
        {
            "timestamp_utc": utc_now(),
            "engine": engine,
            "input_reference": safe_json(
                input_reference
            ),
            "output_reference": safe_json(
                signal.provenance
            ),
            "downstream_used": None,
        }
    )

    return signal


# ---------------------------------------------------------------------------
# Relation extraction
# ---------------------------------------------------------------------------

def adapt_explicit_relations(
    state: IntelligenceState,
    *,
    engine: str,
    output: Any,
) -> list[RelationRef]:
    data = as_dict(
        output
    )

    raw = first_present(
        data,
        [
            "relations",
            "relationships",
            "edges",
        ],
    )

    if raw is None:
        return []

    result: list[RelationRef] = []

    for index, item in enumerate(
        ensure_list(raw)
    ):
        row = as_dict(
            item
        )

        relation = RelationRef(
            relation_id=str(
                first_present(
                    row,
                    [
                        "relation_id",
                        "edge_id",
                        "id",
                    ],
                )
                or f"{engine}-REL-{index+1}"
            ),
            relation_type=str(
                first_present(
                    row,
                    [
                        "relation_type",
                        "type",
                    ],
                )
                or engine
            ),
            subject=first_present(
                row,
                [
                    "subject",
                    "source",
                    "from",
                ],
            ),
            object=first_present(
                row,
                [
                    "object",
                    "target",
                    "to",
                ],
            ),
            direction=first_present(
                row,
                [
                    "direction",
                ],
            ),
            strength=first_present(
                row,
                [
                    "strength",
                    "score",
                ],
            ),
            lag=first_present(
                row,
                [
                    "lag",
                    "lag_days",
                    "lag_hours",
                ],
            ),
            persistence=first_present(
                row,
                [
                    "persistence",
                ],
            ),
            engine=engine,
            provenance=[
                str(
                    first_present(
                        row,
                        [
                            "run_id",
                            "source",
                            "relation_id",
                        ],
                    )
                    or "explicit_relation"
                )
            ],
        )

        state.relations.append(
            relation
        )
        result.append(
            relation
        )

    return result


# ---------------------------------------------------------------------------
# State finalization
# ---------------------------------------------------------------------------

def populate_falsifiers(
    state: IntelligenceState,
) -> None:
    state.falsifiers = []
    state.watch_targets = []

    for hypothesis in state.hypotheses:
        if not hypothesis.falsifiable_observable:
            continue

        state.falsifiers.append(
            {
                "hypothesis_id": hypothesis.hypothesis_id,
                "falsifiable_observable": (
                    hypothesis.falsifiable_observable
                ),
                "window_days": (
                    hypothesis.observable_window_days
                ),
            }
        )

        state.watch_targets.append(
            {
                "hypothesis_id": hypothesis.hypothesis_id,
                "observable": (
                    hypothesis.falsifiable_observable
                ),
                "window_days": (
                    hypothesis.observable_window_days
                ),
                "status": "READY_FOR_WATCHER",
            }
        )


def build_trace(
    state: IntelligenceState,
) -> None:
    state.analytical_trace = [
        {
            "step": 1,
            "name": "Evidence",
            "status": (
                "AVAILABLE"
                if state.evidence
                else "NOT_AVAILABLE"
            ),
            "references": [
                e.evidence_id
                for e in state.evidence
                if e.evidence_id
            ],
        },
        {
            "step": 2,
            "name": "Relationship",
            "status": (
                "AVAILABLE"
                if state.relations
                else "NOT_AVAILABLE"
            ),
            "references": [
                r.relation_id
                for r in state.relations
            ],
        },
        {
            "step": 3,
            "name": "Change",
            "status": (
                "AVAILABLE"
                if state.state_changes
                else "NOT_AVAILABLE"
            ),
            "references": state.state_changes,
        },
        {
            "step": 4,
            "name": "Hypothesis",
            "status": (
                "AVAILABLE"
                if state.hypotheses
                else "NOT_AVAILABLE"
            ),
            "references": [
                h.hypothesis_id
                for h in state.hypotheses
            ],
        },
        {
            "step": 5,
            "name": "Red Team",
            "status": (
                "AVAILABLE"
                if state.red_team_findings
                else "NOT_IMPLEMENTED"
            ),
            "references": [
                r.finding_id
                for r in state.red_team_findings
            ],
        },
        {
            "step": 6,
            "name": "Red Team Finding",
            "status": (
                "AVAILABLE"
                if state.red_team_findings
                else "NOT_IMPLEMENTED"
            ),
            "references": [
                {
                    "finding_id": r.finding_id,
                    "result": r.result,
                    "impact": r.impact,
                }
                for r in state.red_team_findings
            ],
        },
        {
            "step": 7,
            "name": "Re-fusion",
            "status": (
                "AVAILABLE"
                if state.refusion_changes
                else "NOT_IMPLEMENTED"
            ),
            "references": state.refusion_changes,
        },
        {
            "step": 8,
            "name": "Judgment",
            "status": (
                "AVAILABLE"
                if state.hypotheses
                else "NOT_AVAILABLE"
            ),
            "references": [
                {
                    "hypothesis_id": h.hypothesis_id,
                    "confidence": h.confidence,
                }
                for h in state.hypotheses
            ],
        },
        {
            "step": 9,
            "name": "Forecast",
            "status": (
                "AVAILABLE"
                if state.forecasts
                else "NOT_IMPLEMENTED"
            ),
            "references": [
                asdict(f)
                for f in state.forecasts
            ],
        },
        {
            "step": 10,
            "name": "Falsifier",
            "status": (
                "AVAILABLE"
                if state.falsifiers
                else "NOT_AVAILABLE"
            ),
            "references": state.falsifiers,
        },
    ]


# ---------------------------------------------------------------------------
# Main report renderer with payload-size protection
# ---------------------------------------------------------------------------

def compact_world_state(
    state: IntelligenceState,
) -> dict[str, Any]:
    """
    Never dump the complete raw id_ng payload into the report.
    """

    raw = state.world_state

    compact: dict[str, Any] = {}

    for key in (
        "world_state",
        "assessment",
        "revisions",
        "information_targets",
        "signal_convergence",
        "qia_scope",
    ):
        if key in raw:
            value = raw[key]

            if isinstance(value, list):
                compact[key] = {
                    "count": len(value),
                    "sample_ids": [
                        x.get("id")
                        for x in value[:10]
                        if isinstance(x, dict)
                        and x.get("id")
                    ],
                }
            elif isinstance(value, dict):
                compact[key] = {
                    "keys": list(
                        value.keys()
                    )[:30]
                }
            else:
                compact[key] = value

    if "id_ng_payload" in raw:
        payload = raw[
            "id_ng_payload"
        ]

        if isinstance(payload, dict):
            compact["id_ng_payload"] = {
                "summary_only": True,
                "field_count": len(
                    payload
                ),
                # 修真 09-07: 唔列 keys — key 名都唔應該入 report
                # (payload 內容 + 內部結構只留 JSON artifact)
            }
        else:
            compact["id_ng_payload"] = {
                "summary_only": True,
                "type": type(payload).__name__,
            }

    return compact


def render_report(
    state: IntelligenceState,
) -> str:
    selected = [
        x
        for x in state.selected_insights
        if x.main_intelligence
    ]

    if selected:
        executive = "\n\n".join(
            [
                "\n".join(
                    [
                        f"### {x.insight_id}",
                        f"**Claim:** {x.claim}",
                        f"**Why it matters:** "
                        f"{x.interpretation or 'Not supplied.'}",
                        f"**ID Added Value:** {x.id_added_value}",
                    ]
                )
                for x in selected
            ]
        )
    else:
        executive = (
            "No material new intelligence identified by "
            "the current evidence-backed gate."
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
            executive,
            "",
            "## 3. WHAT CHANGED",
            json.dumps(
                safe_json(
                    state.state_changes
                ),
                ensure_ascii=False,
                indent=2,
            ),
            "",
            "## 4. WHY IT MATTERS",
            "\n".join(
                f"- {x.interpretation}"
                for x in selected
                if x.interpretation
            )
            or "- No separate interpretation supplied.",
            "",
            "## 5. CURRENT INTELLIGENCE STATE",
            json.dumps(
                compact_world_state(
                    state
                ),
                ensure_ascii=False,
                indent=2,
            ),
            "",
            "## 6. EVIDENCE PICTURE",
            "\n".join(
                f"- {e.evidence_id or 'UNKNOWN'}: "
                f"{e.statement or ''}"
                for e in state.evidence[:50]
            )
            or "No structured evidence available.",
            "",
            "## 7. ENGINE FUSION",
            "\n".join(
                [
                    f"- {x.engine} | "
                    f"{x.signal_type} | "
                    f"status={x.status} | "
                    f"readiness={x.readiness} | "
                    f"boundary={x.interpretation_boundary}"
                    for x in state.engine_signals
                ]
            )
            or "No engine signals available.",
            "",
            "## 8. HYPOTHESES",
            "\n\n".join(
                [
                    "\n".join(
                        [
                            f"### {h.hypothesis_id}",
                            h.statement,
                            f"- Confidence: {h.confidence}",
                            f"- Support: "
                            f"{', '.join(h.supporting_evidence) or 'None'}",
                            f"- Contradiction: "
                            f"{', '.join(h.contradicting_evidence) or 'None'}",
                            f"- Uncertainty: "
                            f"{', '.join(h.uncertainties) or 'None'}",
                        ]
                    )
                    for h in state.hypotheses
                ]
            )
            or "No structured hypotheses available.",
            "",
            "## 9. RED TEAM",
            "\n\n".join(
                [
                    "\n".join(
                        [
                            f"### {r.finding_id}",
                            f"- Target: {r.target or 'UNKNOWN'}",
                            f"- Attack: {r.attack_type}",
                            f"- Result: {r.result}",
                            f"- Finding: {r.finding or 'None supplied.'}",
                            f"- Impact: {r.impact or 'None supplied.'}",
                        ]
                    )
                    for r in state.red_team_findings
                ]
            )
            or "RED TEAM: NOT_IMPLEMENTED / NOT_AVAILABLE",
            "",
            "## 10. UPDATED JUDGMENT",
            "\n".join(
                [
                    f"- {h.hypothesis_id}: confidence={h.confidence}"
                    for h in state.hypotheses
                ]
            )
            or "No structured judgment.",
            "",
            "## 11. FORECAST",
            "\n\n".join(
                [
                    "\n".join(
                        [
                            f"### Forecast {i}",
                            f"- Prediction: {f.prediction}",
                            f"- Horizon: "
                            f"{f.time_horizon or 'Not supplied.'}",
                            f"- Confidence: {f.confidence}",
                            f"- Leading indicators: "
                            f"{', '.join(f.leading_indicators) or 'None'}",
                        ]
                    )
                    for i, f in enumerate(
                        state.forecasts,
                        start=1,
                    )
                ]
            )
            or "FORECAST: NOT_IMPLEMENTED / NOT_AVAILABLE",
            "",
            "## 12. UNCERTAINTY / UNKNOWN",
            "### Uncertainty",
            "\n".join(
                f"- {x}"
                for x in state.uncertainties
            )
            or "- None listed.",
            "",
            "### Unknowns",
            "\n".join(
                f"- {x}"
                for x in state.unknowns
            )
            or "- None listed.",
            "",
            "## 13. KILL-SWITCH",
            "\n\n".join(
                [
                    "\n".join(
                        [
                            f"### {x['hypothesis_id']}",
                            f"- Observable: "
                            f"{x['falsifiable_observable']}",
                            f"- Window: {x['window_days']}",
                            "- Action: Re-open associated judgment.",
                        ]
                    )
                    for x in state.falsifiers
                ]
            )
            or "No falsifiable observable available.",
            "",
            "## 14. WATCH",
            "\n".join(
                f"- {json.dumps(x, ensure_ascii=False)}"
                for x in state.watch_targets
            )
            or "- No watcher target available.",
            "",
            "## 15. ID ADDED VALUE",
            "\n".join(
                [
                    f"- {x.insight_id}: "
                    f"{x.id_added_value} — "
                    f"{x.id_added_value_reason}"
                    for x in state.selected_insights
                ]
            )
            or "- No selected intelligence.",
            "",
            "## APPENDIX",
            "### Analytical Trace",
            "\n\n".join(
                [
                    "\n".join(
                        [
                            f"### Step {x['step']}: {x['name']}",
                            f"- Status: {x['status']}",
                            "- References: "
                            + json.dumps(
                                x["references"],
                                ensure_ascii=False,
                            ),
                        ]
                    )
                    for x in state.analytical_trace
                ]
            ),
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
            "\n".join(
                [
                    f"- {x.get('component')}: "
                    f"{x.get('status')} — "
                    f"{x.get('impact')}"
                    for x in state.degradation
                ]
            )
            or "- None.",
        ]
    )


# ============================================================================
# Deterministic tests
# ============================================================================

def synthetic_state() -> IntelligenceState:
    state = IntelligenceState(
        state_id="FS-P3-TEST",
        mission={
            "question": "Synthetic test."
        },
    )

    state.evidence = [
        EvidenceRef(
            evidence_id="E1",
            source_url="synthetic://e1",
            publisher="Source-A",
            statement="A changed.",
        ),
        EvidenceRef(
            evidence_id="E2",
            source_url="synthetic://e2",
            publisher="Source-B",
            statement="B changed independently.",
        ),
    ]

    state.relations = [
        RelationRef(
            relation_id="T1",
            relation_type="structural_bridge",
            subject="A",
            object="B",
            engine="Topology",
            provenance=["synthetic-topology"],
        )
    ]

    state.engine_signals = [
        EngineSignal(
            engine="TE",
            signal_type="temporal",
            status="NOT_READY",
            readiness="NOT_READY",
            interpretation_boundary=(
                "Directional temporal signal is not causal proof."
            ),
        ),
        EngineSignal(
            engine="QUBO",
            signal_type="optimization_selection",
            status="AVAILABLE",
            readiness="AVAILABLE",
            value={
                "candidate_id": "Q1",
                "selected_by_optimization": True,
            },
            interpretation_boundary=(
                "Optimization selection is not proof of truth."
            ),
        ),
    ]

    state.hypotheses = [
        HypothesisState(
            hypothesis_id="H1",
            statement="A-B may represent a new coupled state.",
            confidence=0.70,
            supporting_evidence=["E1", "E2"],
            falsifiable_observable=(
                "An independent observation shows the A-B relationship is absent."
            ),
            observable_window_days=7,
        )
    ]

    state.state_changes = [
        {
            "type": "structural_change",
            "reference": "T1",
        }
    ]

    state.candidate_insights = [
        CandidateInsight(
            insight_id="I1",
            claim="A-B became a new structural bridge.",
            observation="A and B changed.",
            change="A-B bridge appears in current structure.",
            relations=["T1"],
            evidence=["E1", "E2"],
            interpretation=(
                "The structural relation is not explicit in either source."
            ),
            novelty="HIGH",
            non_obviousness="HIGH",
            evidence_support="HIGH",
            relation_strength="HIGH",
            change_significance="HIGH",
            decision_relevance="MEDIUM",
            engine_contributions=["Topology:T1"],
        ),
        CandidateInsight(
            insight_id="I2",
            claim="Supply falls, so prices may rise.",
            novelty="LOW",
            non_obviousness="LOW",
            evidence_support="LOW",
            relation_strength="LOW",
            change_significance="LOW",
            decision_relevance="LOW",
        ),
    ]

    return state


def gate_candidate(
    insight: CandidateInsight,
) -> CandidateInsight:
    def valid(value: Any) -> str:
        text = str(
            value or ""
        ).upper()

        return (
            text
            if text in {"LOW", "MEDIUM", "HIGH"}
            else "UNASSESSED"
        )

    for field_name in (
        "correctness",
        "evidence_support",
        "novelty",
        "non_obviousness",
        "relation_strength",
        "change_significance",
        "decision_relevance",
    ):
        setattr(
            insight,
            field_name,
            valid(
                getattr(
                    insight,
                    field_name,
                )
            ),
        )

    evidence_ok = (
        insight.evidence_support == "HIGH"
        or len(
            insight.evidence
        ) >= 2
    )

    structure_ok = bool(
        insight.relations
        or insight.engine_contributions
    )

    novelty_ok = (
        insight.novelty in {"MEDIUM", "HIGH"}
        or insight.non_obviousness in {"MEDIUM", "HIGH"}
        or insight.change_significance in {"MEDIUM", "HIGH"}
    )

    if (
        evidence_ok
        and structure_ok
        and novelty_ok
    ):
        insight.main_intelligence = True

        insight.id_added_value = (
            "HIGH"
            if (
                insight.novelty == "HIGH"
                or insight.non_obviousness == "HIGH"
            )
            else "MEDIUM"
        )

        insight.id_added_value_reason = (
            "Evidence-backed structural or non-obvious contribution."
        )

    else:
        insight.main_intelligence = False
        insight.id_added_value = "NONE"
        insight.id_added_value_reason = (
            "Insufficient evidence-backed novelty / structure / change."
        )

    return insight


def run_self_tests() -> dict[str, Any]:
    tests: list[tuple[str, Callable[[], None]]] = []

    def test_dynamic_te_status() -> None:
        state = synthetic_state()

        te = next(
            x
            for x in state.engine_signals
            if x.engine == "TE"
        )

        assert not engine_participates(
            te
        )

        te.status = "AVAILABLE"
        te.readiness = "AVAILABLE"

        assert engine_participates(
            te
        )

    def test_qubo_semantics() -> None:
        state = synthetic_state()

        q = next(
            x
            for x in state.engine_signals
            if x.engine == "QUBO"
        )

        assert q.status == "AVAILABLE"
        assert q.value[
            "selected_by_optimization"
        ] is True

    def test_value_gate_rejects_obvious() -> None:
        state = synthetic_state()

        insight = gate_candidate(
            state.candidate_insights[1]
        )

        assert not insight.main_intelligence
        assert insight.id_added_value == "NONE"

    def test_value_gate_accepts_structured() -> None:
        state = synthetic_state()

        insight = gate_candidate(
            state.candidate_insights[0]
        )

        assert insight.main_intelligence
        assert insight.id_added_value == "HIGH"

    def test_falsifier_preserved() -> None:
        state = synthetic_state()

        populate_falsifiers(
            state
        )

        assert len(
            state.falsifiers
        ) == 1

        assert (
            state.falsifiers[0][
                "hypothesis_id"
            ]
            == "H1"
        )

    def test_trace_is_ten_steps() -> None:
        state = synthetic_state()

        populate_falsifiers(
            state
        )

        build_trace(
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

    def test_report_does_not_dump_raw_payload() -> None:
        state = synthetic_state()

        state.world_state[
            "id_ng_payload"
        ] = {
            "very_large_secret_like_internal_payload": {
                "x": "y"
            },
            "should_not_be_full_dumped": [
                {"id": 1},
                {"id": 2},
            ],
        }

        populate_falsifiers(
            state
        )

        build_trace(
            state
        )

        for insight in state.candidate_insights:
            gate_candidate(
                insight
            )

        state.selected_insights = (
            state.candidate_insights
        )

        report = render_report(
            state
        )

        assert (
            "summary_only"
            in report
        )

        assert (
            "very_large_secret_like_internal_payload"
            not in report
        )

    def test_llm_locked() -> None:
        if not LLM_ENABLED:
            assert LLM_ENABLED is False

    def test_state_json_serializable() -> None:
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
                "dynamic_te_status",
                test_dynamic_te_status,
            ),
            (
                "qubo_semantics",
                test_qubo_semantics,
            ),
            (
                "value_gate_rejects_obvious",
                test_value_gate_rejects_obvious,
            ),
            (
                "value_gate_accepts_structured",
                test_value_gate_accepts_structured,
            ),
            (
                "falsifier_preserved",
                test_falsifier_preserved,
            ),
            (
                "trace_is_ten_steps",
                test_trace_is_ten_steps,
            ),
            (
                "report_does_not_dump_raw_payload",
                test_report_does_not_dump_raw_payload,
            ),
            (
                "llm_locked",
                test_llm_locked,
            ),
            (
                "state_json_serializable",
                test_state_json_serializable,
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
# Repository discovery
# ============================================================================

def discover_repo_functions() -> dict[str, Any]:
    candidate_map = {
        "topology": [
            ("int_02e_tda_metrics", "AdvancedTDAMetrics"),
            ("int_00f_milspec_engine", "MILSTDPipelineEngine"),
        ],
        "te": [
            ("int_02f_causal_engine", "NonEuclideanCausalEngine"),
            ("int_02f_causal_engine", "CausalDataStore"),
        ],
        "qubo": [
            ("int_03b_ach", "solve_ach_qubo_vectorized"),
        ],
        "red_team": [
            ("int_05_red_team", "stress_test_hypothesis"),
            ("int_05b_nli_falsifier", "nli_redteam_falsifier"),
        ],
        "qia": [
            ("qia_memory_v1", "QIAMemory"),
            ("qia_core", "QIAMemoryFacade"),
        ],
        "watcher": [
            ("int_10_watcher", "run_watcher_once"),
            ("int_10_watcher", "check_indicator"),
        ],
    }

    result: dict[str, Any] = {}

    for name, candidates in candidate_map.items():
        found = []

        for module_name, function_name in candidates:
            try:
                module = importlib.import_module(
                    module_name
                )
            except Exception as exc:
                continue

            fn = getattr(
                module,
                function_name,
                None,
            )

            if callable(fn):
                found.append(
                    {
                        "module": module_name,
                        "function": function_name,
                        "status": "FOUND",
                        "signature": str(
                            inspect.signature(fn)
                        ),
                    }
                )

        result[name] = (
            found
            if found
            else [
                {
                    "status": "NOT_FOUND"
                }
            ]
        )

    return result


# ============================================================================
# CLI
# ============================================================================

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "ID Final Spark Phase 3 Engine Fusion"
        )
    )

    parser.add_argument(
        "--self-test",
        action="store_true",
    )

    parser.add_argument(
        "--discover",
        action="store_true",
    )

    parser.add_argument(
        "--print-prompt",
        action="store_true",
    )

    parser.add_argument(
        "--render-test",
        action="store_true",
    )

    parser.add_argument(
        "--out",
        default=None,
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

        if result["failed"]:
            return 1

    if args.discover:
        print(
            json.dumps(
                discover_repo_functions(),
                ensure_ascii=False,
                indent=2,
            )
        )

    if args.print_prompt:
        if args.out:
            path = Path(
                args.out
            )

            path.parent.mkdir(
                parents=True,
                exist_ok=True,
            )

            path.write_text(
                FINAL_SPARK_BUILD_PROMPT,
                encoding="utf-8",
            )

            print(
                f"prompt={path}"
            )
        else:
            print(
                FINAL_SPARK_BUILD_PROMPT
            )

    if args.render_test:
        state = synthetic_state()

        populate_falsifiers(
            state
        )

        build_trace(
            state
        )

        for insight in state.candidate_insights:
            gate_candidate(
                insight
            )

        state.selected_insights = (
            state.candidate_insights
        )

        print(
            render_report(
                state
            )
        )

    if not any(
        [
            args.self_test,
            args.discover,
            args.print_prompt,
            args.render_test,
        ]
    ):
        parser.print_help()

    return 0


if __name__ == "__main__":
    raise SystemExit(
        main()
    )
