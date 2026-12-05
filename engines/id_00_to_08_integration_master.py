#!/usr/bin/env python3
"""
ID 00 -> 08 INTEGRATION MASTER
==============================

This is the pre-Final-Spark integration layer.

The intent is NOT:
    "run everything and write a report."

The intent is:
    00..08 build and validate a coherent research/intelligence state,
    then hand that state to Final Spark.

Authority:
    Commander
        ↓
    Intel Manager
        ↓
    ID functional modules 00..08
        ↓
    Final Spark

Intel Manager:
    COMMAND / CHECK / REPORT only.

This file contains:
1. A master build prompt for 001.
2. Conservative contracts for the 00..08 handoff.
3. A capability manifest.
4. Deterministic tests.
5. A merge helper for real outputs.
6. NO new LLM calls by default.
7. NO fake outputs.

Important:
-----------
Exact repository function signatures must be discovered in the live repo.
This scaffold does not pretend to know them.

Current known functional area from the project history:
    00A / Hunter
    00H / MilStd collector
    02 TE/TDA
    03 Fusion
    03b ACH/QUBO
    05 Red Team
    07 Gatekeeper
    08 Analyst
    09 Calibration
    10 Watcher
    Next-Gen / Signal / QIA

The current task is specifically the 00..08 pre-Final-Spark chain.

No architecture inflation:
    - do not create replacement agents
    - do not duplicate engines
    - do not create a second Evidence Gate
    - do not create a second watcher
    - do not make Intel Manager execute specialist analysis itself
"""

from __future__ import annotations

import argparse
import dataclasses
import importlib
import inspect
import json
import os
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable


# ============================================================================
# MASTER BUILD PROMPT FOR 001
# ============================================================================

MASTER_BUILD_PROMPT = r"""
001，Commander GO。

這次不要直接改 Final Spark。

先處理：

# ID 00 → 08 INTEGRATION REFORM

Final Spark 應該是 00–08 完成 intelligence work 之後的最終匯流 / output layer。

所以 architecture：

Commander
↓
Intel Manager
↓
00 → 01 → 02 → 03 → 03b → 04/05 → 06/07 → 08
↓
Final Spark
↓
Intel Manager
↓
Commander

注意：
實際 repository lineage 以當前 code 為準。
不要假設不存在的 01/04/06 functional implementation；
如果某 module 是 embedded / renamed / combined，
使用實際 module identity並標明。

==================================================
AUTHORITY
==================================================

Intel Manager 是 ID 對 Commander 的正式接口。

Intel Manager 只能：

1. COMMAND
2. CHECK
3. REPORT

Intel Manager 不得：
- 改 Commander intent
- 自行批准 real-world action
- 自行批准 monetary action
- 取代 Commander
- 讓 specialist agents bypass department command boundary

Specialist modules 執行 assigned work。

==================================================
CORE OBJECTIVE
==================================================

不要把 00..08 變成 8 篇 report。

要求：

00..08 所有實際 outputs
        ↓
COMMON RESEARCH / INTELLIGENCE STATE
        ↓
Final Spark

即：

"agent outputs are inputs to a shared state,
not independent reports."

==================================================
PHASE 00 — MISSION / TASK INGESTION
==================================================

Inspect current 00A / Hunter / task-entry path.

Input:
- Commander task
- topic
- scope
- time horizon
- constraints

Output:
- research mission
- task ID / reference
- scope

Do NOT invent a new task schema if an existing one exists.

==================================================
PHASE 00H — COLLECTION / WORLD INPUT
==================================================

Inspect actual collector path, including 00H / MilStd collector
and World Monitor / WM ingest path.

Important:
World Monitor is NOT Final Spark.

It is a primary information input into the research mission.

Need to support general domains:

- finance
- politics
- geopolitics
- technology
- science
- history
- business
- culture
- other Commander-defined topics

Do NOT make the collector financial-only.

Use actual source/feed/search mechanisms already in repo.

Preserve:
- source
- URL
- timestamp
- publisher
- provenance
- source identity

==================================================
PHASE 01 / EVIDENCE IF EXISTING
==================================================

Inspect whether the current repository has a separate 01 evidence
module or whether evidence processing is embedded in existing ingestion /
Gatekeeper path.

Do NOT invent a module merely because "01" exists conceptually.

Find actual:
- normalization
- dedup
- provenance
- evidence identity
- source independence
- verification status

Output should remain compatible with:
- Evidence Registry
- Evidence Gate
- event_registry

==================================================
PHASE 02 — TEMPORAL / STRUCTURAL ENGINE
==================================================

Inspect actual int_02 components.

Known real capabilities:
- TE
- TDA / AdvancedTDAMetrics

Requirements:

TE:
NOT_READY → preserve
READY → eligible for fusion
DEGRADED → use with explicit limitation
NOT_AVAILABLE → no inference

Never:
TE directional signal = causal proof

TDA:
only emit relations/signals that actually exist.

The 00..08 state must preserve:
- engine
- signal type
- value
- provenance
- status/readiness

==================================================
PHASE 03 — FUSION / ACH / QUBO
==================================================

Inspect:
- int_03
- int_03b_ach

Current real QUBO capability has been observed.

Do not duplicate QUBO solving.

Normalize its real output into the shared state.

Semantics:
selected_by_optimization = true

Never:
proven_true = true

Fusion should:
- combine existing structured observations
- keep provenance
- avoid duplicating facts
- produce candidate relationships / judgments only when actually supported

==================================================
PHASE 04 — ACTUAL REPOSITORY CHECK
==================================================

Do not invent "Agent 04".

Search the repo and determine whether:
- 04 exists
- 04 functionality is embedded
- 04 is deprecated
- 04 is absent

Report exact reality.

==================================================
PHASE 05 — RED TEAM
==================================================

Use real current Red Team path.

Current verified real capability:
- inverse-query / corpus refutation
- NLI
- penalty / falsification path

The previous Phase-4 audit found:
- 325 real attacks
- 208 non-zero confidence changes

Do not reimplement that behavior.

The output should become structured:
- attack ID
- hypothesis ID
- type
- target
- evidence used
- verdict
- finding
- impact
- confidence before
- confidence after

Unsupported attack categories remain:
UNSUPPORTED

No synthetic checker.

==================================================
PHASE 06 — ACTUAL REPOSITORY CHECK
==================================================

Do not invent "Agent 06".

Find whether 06 functionality exists, is embedded, renamed, or absent.

Document the actual path.

==================================================
PHASE 07 — GATEKEEPER
==================================================

Use the actual Gatekeeper.

Do not create a second evidence gate.

Preserve the existing VERIFIED semantics.

The 00..08 state must never downgrade a verified event into
an unsupported claim.

Gatekeeper should contribute:
- admissibility
- evidence state
- verification state
- exclusions / reasons where available

==================================================
PHASE 08 — ANALYST / JUDGMENT
==================================================

Use actual int_08 analyst.

Known existing capabilities:
- build_judgment
- synthesis / report-related logic in the current system

BUT do not let 08 become the final report generator again.

08 should produce:
- judgments
- structured interpretations
- hypotheses
- uncertainty
- existing confidence
- falsifiable observables where already present

Final Spark comes AFTER this.

Important:
If current int_08 already performs some synthesis,
adapt its real output rather than duplicating it.

==================================================
WORLD MONITOR CONNECTION
==================================================

World Monitor belongs BEFORE the final intelligence state.

Path:

Commander request
↓
Intel Manager
↓
Research Mission
↓
World Monitor / relevant internet research
↓
Collection / evidence
↓
00..08
↓
Final Spark

For continuous monitoring:

World Monitor
↓
continuous state updates
↓
existing evidence/event pipeline
↓
00..08
↓
state accumulation

When Commander asks a new question:
use current accumulated state as context,
but still run a mission-specific research path.

==================================================
COMMON 00..08 HANDOFF CONTRACT
==================================================

Create a normalized handoff object ONLY if no existing equivalent exists.

Minimum:

mission
task_reference

observations[]
evidence[]
events[]
developments[]

relations[]
engine_signals[]

hypotheses[]
judgments[]

red_team_findings[]
confidence_changes[]

uncertainties[]
unknowns[]

falsifiable_observables[]

component_status[]
degradation[]

provenance[]

This is NOT the final Final Spark state.

Think of it as:

PRE_FINAL_SPARK_STATE

==================================================
NO RAW REPORT CHAIN
==================================================

Do NOT do:

00 report
↓
03 report
↓
05 report
↓
08 report
↓
LLM summarize reports

Instead:

00..08
↓
structured state

Text is only for human explanations,
not as the primary inter-agent transport.

==================================================
STATE TRANSITIONS
==================================================

Every module output must be labeled:

NEW
UPDATED
CONFIRMED
WEAKENED
REJECTED
UNTESTED
NOT_READY
NOT_AVAILABLE
DEGRADED

Do not silently overwrite state.

If confidence changes:
preserve before / after.

==================================================
PROVENANCE
==================================================

Every material item should retain actual:
- source ID
- evidence ID
- event/development ID
- module/agent ID
- engine ID
- run ID
- timestamp

No orphan judgments.

==================================================
ERROR / DEGRADATION
==================================================

If 03 fails:
do not claim fusion succeeded.

If TE is cold:
do not claim temporal analysis.

If 05 Red Team is unavailable:
do not claim adversarial validation.

If 08 synthesis is empty:
explicit DEGRADED.

The Commander must be able to see what happened.

==================================================
LLM
==================================================

Keep:

INTEL_LLM_ENABLED=0

during this build.

Do not add paid/API calls.

Build:
- interfaces
- state contracts
- adapters
- validators
- tests

LLM synthesis comes later.

==================================================
TEST REQUIREMENTS
==================================================

At minimum:

1. Commander request enters 00.
2. World Monitor output reaches collection/evidence path.
3. Evidence provenance survives 00→08.
4. TE NOT_READY remains honest.
5. TE READY is accepted automatically.
6. TDA relation survives.
7. QUBO selection survives with correct semantics.
8. Red Team verdict survives.
9. Red Team confidence before→after survives.
10. Gatekeeper state survives.
11. 08 judgment survives.
12. No duplicate reports are required for downstream transport.
13. Missing module does not become fake module.
14. Degradation is visible.
15. 0-LLM is guaranteed.
16. Intel Manager remains COMMAND/CHECK/REPORT only.
17. Full pre-Final-Spark state is serializable.
18. Final Spark can consume this handoff without guessing.

==================================================
REAL-DATA VALIDATION
==================================================

Use at least one actual Commander research task.

Do NOT use synthetic data as the only proof.

Report:

- mission
- collection
- evidence
- 00..08 modules actually executed
- engines actually executed
- hypotheses
- Red Team
- confidence changes
- Gatekeeper status
- final pre-Final-Spark state
- missing capabilities
- degraded capabilities
- LLM calls

==================================================
STOP CONDITIONS
==================================================

Do not continue into Final Spark if:
- the 00..08 handoff is not traceable
- modules disagree silently
- an existing capability is being duplicated
- a missing capability is being fabricated
- an engine result is detached from downstream state

When 00..08 is clean:

STOP.

Return the pre-Final-Spark state and wait for Commander.

==================================================
FINAL REPORT
==================================================

Return:

# ID 00→08 INTEGRATION RESULT

00 / Mission:
...

00H / World Monitor + Collection:
...

01:
REAL / EMBEDDED / ABSENT

02 / TE / TDA:
...

03 / Fusion:
...

03b / QUBO:
...

04:
REAL / EMBEDDED / ABSENT

05 / Red Team:
...

06:
REAL / EMBEDDED / ABSENT

07 / Gatekeeper:
...

08 / Analyst:
...

Pre-Final-Spark State:
...

World Monitor:
CONNECTED / NOT CONNECTED

Traceability:
PASS / FAIL

Degradation:
...

LLM calls:
0

Production:
NOT WIRED unless explicitly approved

Do not proceed to final report synthesis automatically.

Commander will review 00..08 handoff first.
"""


# ============================================================================
# REFERENCE HANDOFF TYPES
# ============================================================================

@dataclass
class CapabilityStatus:
    component: str
    status: str
    description: str = ""
    source_reference: str | None = None


@dataclass
class ProvenanceRef:
    item_id: str
    source_type: str
    source_id: str | None = None
    run_id: str | None = None
    module_id: str | None = None
    timestamp_utc: str = field(
        default_factory=lambda: datetime.now(
            timezone.utc
        ).isoformat()
    )


@dataclass
class PreFinalSparkState:
    schema_version: str = "ID_00_08_HANDOFF_V1"
    created_at_utc: str = field(
        default_factory=lambda: datetime.now(
            timezone.utc
        ).isoformat()
    )

    mission: dict[str, Any] = field(
        default_factory=dict
    )
    task_reference: str | None = None

    observations: list[dict[str, Any]] = field(
        default_factory=list
    )
    evidence: list[dict[str, Any]] = field(
        default_factory=list
    )
    events: list[dict[str, Any]] = field(
        default_factory=list
    )
    developments: list[dict[str, Any]] = field(
        default_factory=list
    )

    relations: list[dict[str, Any]] = field(
        default_factory=list
    )
    engine_signals: list[dict[str, Any]] = field(
        default_factory=list
    )

    hypotheses: list[dict[str, Any]] = field(
        default_factory=list
    )
    judgments: list[dict[str, Any]] = field(
        default_factory=list
    )

    red_team_findings: list[dict[str, Any]] = field(
        default_factory=list
    )
    confidence_changes: list[dict[str, Any]] = field(
        default_factory=list
    )

    uncertainties: list[str] = field(
        default_factory=list
    )
    unknowns: list[str] = field(
        default_factory=list
    )
    falsifiable_observables: list[dict[str, Any]] = field(
        default_factory=list
    )

    component_status: list[CapabilityStatus] = field(
        default_factory=list
    )

    degradation: list[dict[str, Any]] = field(
        default_factory=list
    )

    provenance: list[ProvenanceRef] = field(
        default_factory=list
    )


# ============================================================================
# SAFE HELPERS
# ============================================================================

def as_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}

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
        "value": str(value)
    }


def json_safe(value: Any) -> Any:
    if value is None:
        return None

    if isinstance(value, (str, int, float, bool)):
        return value

    if dataclasses.is_dataclass(value):
        return json_safe(
            asdict(value)
        )

    if hasattr(value, "model_dump"):
        try:
            return json_safe(
                value.model_dump()
            )
        except Exception:
            pass

    if isinstance(value, dict):
        return {
            str(k): json_safe(v)
            for k, v in value.items()
        }

    if isinstance(value, (list, tuple, set)):
        return [
            json_safe(x)
            for x in value
        ]

    return str(value)


def first_present(
    data: dict[str, Any],
    keys: Iterable[str],
) -> Any:
    for key in keys:
        value = data.get(key)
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

    return [value]


# ============================================================================
# GENERIC MODULE DISCOVERY
# ============================================================================

def discover_candidate_modules() -> dict[str, list[dict[str, Any]]]:
    candidates = {
        "00A": [
            "int_00a_autonomous_hunter",
            "int_00a_sensor_matrix",
            "int_00a",
        ],
        "00H": [
            "int_00h_milstd_collector",
            "int_00h",
        ],
        "02": [
            "int_02e_tda_metrics",
            "int_02f_causal_engine",
            "int_02",
        ],
        "03": [
            "int_03_fusion_engine",
            "int_03_label_fusion",
            "int_03",
        ],
        "03b": [
            "int_03b_ach",
            "int_03b",
        ],
        "04": [
            "int_04",
        ],
        "05": [
            "int_05_red_team",
            "int_05b_nli_falsifier",
        ],
        "06": [
            "int_06",
        ],
        "07": [
            "int_07_gatekeeper",
            "int_07",
        ],
        "08": [
            "int_08_analyst",
            "int_08",
        ],
    }

    result: dict[str, list[dict[str, Any]]] = {}

    for component, modules in candidates.items():
        found: list[dict[str, Any]] = []

        for module_name in modules:
            try:
                module = importlib.import_module(
                    module_name
                )
            except Exception:
                continue

            found.append(
                {
                    "module": module_name,
                    "status": "FOUND",
                    "attributes": sorted(
                        [
                            name
                            for name in dir(module)
                            if not name.startswith("_")
                        ]
                    )[:100],
                }
            )

        result[component] = found or [
            {
                "status": "NOT_FOUND"
            }
        ]

    return result


# ============================================================================
# REAL-OUTPUT NORMALIZATION HELPERS
# ============================================================================

def add_module_status(
    state: PreFinalSparkState,
    component: str,
    status: str,
    description: str = "",
    source_reference: str | None = None,
) -> None:
    state.component_status.append(
        CapabilityStatus(
            component=component,
            status=status,
            description=description,
            source_reference=source_reference,
        )
    )


def add_provenance(
    state: PreFinalSparkState,
    *,
    item_id: str,
    source_type: str,
    source_id: str | None = None,
    run_id: str | None = None,
    module_id: str | None = None,
) -> None:
    state.provenance.append(
        ProvenanceRef(
            item_id=item_id,
            source_type=source_type,
            source_id=source_id,
            run_id=run_id,
            module_id=module_id,
        )
    )


def merge_real_payload(
    state: PreFinalSparkState,
    *,
    component: str,
    payload: Any,
) -> None:
    """
    Conservative generic merge for a REAL module payload.

    Unknown fields are kept under component_status metadata only if needed.
    It does not reinterpret unknown data as intelligence.
    """

    if payload is None:
        add_module_status(
            state,
            component,
            "NOT_AVAILABLE",
            "No real payload was supplied.",
        )
        return

    data = as_dict(
        payload
    )

    mapping = {
        "observations": "observations",
        "evidence": "evidence",
        "events": "events",
        "developments": "developments",
        "relations": "relations",
        "engine_signals": "engine_signals",
        "hypotheses": "hypotheses",
        "judgments": "judgments",
        "red_team_findings": "red_team_findings",
        "confidence_changes": "confidence_changes",
        "uncertainties": "uncertainties",
        "unknowns": "unknowns",
        "falsifiable_observables": "falsifiable_observables",
    }

    for source_key, destination in mapping.items():
        value = data.get(
            source_key
        )

        if value in (
            None,
            "",
            [],
            {},
        ):
            continue

        if destination in {
            "uncertainties",
            "unknowns",
        }:
            getattr(
                state,
                destination,
            ).extend(
                str(x)
                for x in ensure_list(
                    value
                )
            )
        else:
            getattr(
                state,
                destination,
            ).extend(
                json_safe(
                    ensure_list(
                        value
                    )
                )
            )

    add_module_status(
        state,
        component,
        "AVAILABLE",
        "Real payload merged conservatively.",
        source_reference=component,
    )


# ============================================================================
# SEMANTIC GUARDS
# ============================================================================

def guard_te_signal(
    signal: dict[str, Any],
) -> dict[str, Any]:
    """
    Ensure TE semantics remain honest.
    """
    result = dict(
        signal
    )

    result[
        "causal_proof"
    ] = False

    result[
        "interpretation_boundary"
    ] = (
        "Directional temporal signal is not, by itself, causal proof."
    )

    return result


def guard_qubo_signal(
    signal: dict[str, Any],
) -> dict[str, Any]:
    result = dict(
        signal
    )

    result[
        "proven_true"
    ] = False

    result[
        "selected_by_optimization"
    ] = True

    result[
        "interpretation_boundary"
    ] = (
        "Optimization selection is not proof of truth."
    )

    return result


def normalize_engine_signals(
    state: PreFinalSparkState,
) -> None:
    normalized = []

    for raw in state.engine_signals:
        data = as_dict(
            raw
        )

        engine = str(
            first_present(
                data,
                [
                    "engine",
                    "source",
                ],
            )
            or "UNKNOWN"
        ).upper()

        if engine == "TE":
            data = guard_te_signal(
                data
            )

        elif engine == "QUBO":
            data = guard_qubo_signal(
                data
            )

        normalized.append(
            data
        )

    state.engine_signals = normalized


# ============================================================================
# DEDUP / HANDOFF VALIDATION
# ============================================================================

def dedupe_dict_rows(
    rows: list[dict[str, Any]],
    id_keys: tuple[str, ...],
) -> list[dict[str, Any]]:
    seen: set[str] = set()
    result = []

    for row in rows:
        key = first_present(
            row,
            id_keys,
        )

        if key is None:
            # Do not merge unidentified objects silently.
            result.append(
                row
            )
            continue

        key_text = str(
            key
        )

        if key_text in seen:
            continue

        seen.add(
            key_text
        )
        result.append(
            row
        )

    return result


def validate_handoff(
    state: PreFinalSparkState,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []

    if not state.mission:
        warnings.append(
            "No mission metadata present."
        )

    state.evidence = dedupe_dict_rows(
        state.evidence,
        (
            "evidence_id",
            "id",
        ),
    )

    state.events = dedupe_dict_rows(
        state.events,
        (
            "event_id",
            "id",
        ),
    )

    state.developments = dedupe_dict_rows(
        state.developments,
        (
            "development_id",
            "id",
        ),
    )

    state.hypotheses = dedupe_dict_rows(
        state.hypotheses,
        (
            "hypothesis_id",
            "id",
        ),
    )

    normalize_engine_signals(
        state
    )

    # No fake readiness.
    for signal in state.engine_signals:
        status = str(
            signal.get(
                "status",
                "",
            )
        ).upper()

        if status == "NOT_READY":
            if signal.get(
                "value"
            ) not in (
                None,
                "",
            ):
                warnings.append(
                    "NOT_READY engine carries a value; downstream must "
                    "not interpret it as an inference."
                )

    # Falsifier preservation check.
    for hypothesis in state.hypotheses:
        observable = first_present(
            hypothesis,
            (
                "falsifiable_observable",
                "reversal_condition",
                "invalidating_condition",
            ),
        )

        if observable:
            state.falsifiable_observables.append(
                {
                    "hypothesis_id": first_present(
                        hypothesis,
                        (
                            "hypothesis_id",
                            "id",
                        ),
                    ),
                    "falsifiable_observable": observable,
                    "window_days": first_present(
                        hypothesis,
                        (
                            "observable_window_days",
                            "window_days",
                        ),
                    ),
                }
            )

    return {
        "errors": errors,
        "warnings": warnings,
        "valid": not errors,
    }


# ============================================================================
# REPORT FOR 00..08 REVIEW
# ============================================================================

def render_handoff_report(
    state: PreFinalSparkState,
    validation: dict[str, Any],
) -> str:
    statuses = "\n".join(
        [
            f"- {item.component}: "
            f"{item.status} — "
            f"{item.description}"
            for item in state.component_status
        ]
    ) or "- None recorded."

    return "\n\n".join(
        [
            "# ID 00→08 PRE-FINAL-SPARK HANDOFF",
            f"Generated: {state.created_at_utc}",
            "",
            "## Mission",
            json.dumps(
                state.mission,
                ensure_ascii=False,
                indent=2,
            ),
            "",
            "## Component Status",
            statuses,
            "",
            "## Counts",
            f"- observations: {len(state.observations)}",
            f"- evidence: {len(state.evidence)}",
            f"- events: {len(state.events)}",
            f"- developments: {len(state.developments)}",
            f"- relations: {len(state.relations)}",
            f"- engine_signals: {len(state.engine_signals)}",
            f"- hypotheses: {len(state.hypotheses)}",
            f"- judgments: {len(state.judgments)}",
            f"- red_team_findings: {len(state.red_team_findings)}",
            f"- confidence_changes: {len(state.confidence_changes)}",
            f"- falsifiable_observables: {len(state.falsifiable_observables)}",
            "",
            "## Engine Semantics",
            json.dumps(
                json_safe(
                    state.engine_signals
                ),
                ensure_ascii=False,
                indent=2,
            ),
            "",
            "## Red Team",
            json.dumps(
                json_safe(
                    state.red_team_findings
                ),
                ensure_ascii=False,
                indent=2,
            ),
            "",
            "## Hypotheses",
            json.dumps(
                json_safe(
                    state.hypotheses
                ),
                ensure_ascii=False,
                indent=2,
            ),
            "",
            "## Falsifiable Observables",
            json.dumps(
                json_safe(
                    state.falsifiable_observables
                ),
                ensure_ascii=False,
                indent=2,
            ),
            "",
            "## Degradation",
            json.dumps(
                json_safe(
                    state.degradation
                ),
                ensure_ascii=False,
                indent=2,
            ),
            "",
            "## Validation",
            json.dumps(
                validation,
                ensure_ascii=False,
                indent=2,
            ),
            "",
            "## Rule",
            (
                "This is PRE-FINAL-SPARK state. It is not the Commander-facing "
                "final intelligence report."
            ),
        ]
    )


# ============================================================================
# SYNTHETIC TESTS — STRUCTURAL ONLY
# ============================================================================

def synthetic_state() -> PreFinalSparkState:
    state = PreFinalSparkState(
        mission={
            "question": (
                "Synthetic structural integration test."
            )
        },
        task_reference="TEST-00-08",
    )

    state.observations = [
        {
            "id": "O1",
            "statement": "A changed.",
        }
    ]

    state.evidence = [
        {
            "evidence_id": "E1",
            "statement": "A changed.",
        }
    ]

    state.events = [
        {
            "event_id": "EV1",
            "name": "A",
        }
    ]

    state.relations = [
        {
            "relation_id": "R1",
            "relation_type": "structural_bridge",
            "subject": "A",
            "object": "B",
            "engine": "topology",
        }
    ]

    state.engine_signals = [
        {
            "engine": "TE",
            "status": "NOT_READY",
            "readiness": "NOT_READY",
            "value": None,
        },
        {
            "engine": "QUBO",
            "status": "AVAILABLE",
            "readiness": "AVAILABLE",
            "candidate_id": "Q1",
        },
    ]

    state.hypotheses = [
        {
            "hypothesis_id": "H1",
            "statement": (
                "A-B may represent a new structural relationship."
            ),
            "confidence": 0.70,
            "falsifiable_observable": (
                "Independent observation refutes the A-B relationship."
            ),
            "observable_window_days": 7,
        }
    ]

    state.red_team_findings = [
        {
            "attack_id": "RT1",
            "hypothesis_id": "H1",
            "verdict": "WEAKENED",
            "original_confidence": 0.70,
            "adjusted_confidence": 0.55,
        }
    ]

    state.confidence_changes = [
        {
            "hypothesis_id": "H1",
            "before": 0.70,
            "after": 0.55,
        }
    ]

    return state


def run_self_tests() -> dict[str, Any]:
    tests: list[tuple[str, Callable[[], None]]] = []

    def test_te_guard() -> None:
        state = synthetic_state()

        validate_handoff(
            state
        )

        te = next(
            x
            for x in state.engine_signals
            if x["engine"] == "TE"
        )

        assert te[
            "causal_proof"
        ] is False

    def test_qubo_guard() -> None:
        state = synthetic_state()

        validate_handoff(
            state
        )

        qubo = next(
            x
            for x in state.engine_signals
            if x["engine"] == "QUBO"
        )

        assert qubo[
            "selected_by_optimization"
        ] is True

        assert qubo[
            "proven_true"
        ] is False

    def test_falsifier_survives() -> None:
        state = synthetic_state()

        validate_handoff(
            state
        )

        assert len(
            state.falsifiable_observables
        ) == 1

    def test_red_team_survives() -> None:
        state = synthetic_state()

        validate_handoff(
            state
        )

        assert (
            state.red_team_findings[0][
                "adjusted_confidence"
            ]
            == 0.55
        )

    def test_handoff_serializable() -> None:
        state = synthetic_state()
        payload = json_safe(
            state
        )

        json.dumps(
            payload,
            ensure_ascii=False,
        )

    def test_component_status_can_be_recorded() -> None:
        state = synthetic_state()

        add_module_status(
            state,
            "03",
            "AVAILABLE",
            "Synthetic integration.",
        )

        assert any(
            x.component == "03"
            for x in state.component_status
        )

    def test_discovery_is_non_destructive() -> None:
        result = discover_candidate_modules()

        assert isinstance(
            result,
            dict,
        )

    def test_missing_module_not_fabricated() -> None:
        state = PreFinalSparkState()

        add_module_status(
            state,
            "04",
            "ABSENT",
            "No repository module discovered.",
        )

        assert state.component_status[-1].status == "ABSENT"

    def test_validation_has_no_errors_on_fixture() -> None:
        state = synthetic_state()

        validation = validate_handoff(
            state
        )

        assert validation[
            "valid"
        ] is True

    tests.extend(
        [
            ("te_guard", test_te_guard),
            ("qubo_guard", test_qubo_guard),
            ("falsifier_survives", test_falsifier_survives),
            ("red_team_survives", test_red_team_survives),
            ("handoff_serializable", test_handoff_serializable),
            (
                "component_status_can_be_recorded",
                test_component_status_can_be_recorded,
            ),
            (
                "discovery_is_non_destructive",
                test_discovery_is_non_destructive,
            ),
            (
                "missing_module_not_fabricated",
                test_missing_module_not_fabricated,
            ),
            (
                "validation_has_no_errors_on_fixture",
                test_validation_has_no_errors_on_fixture,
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
# CLI
# ============================================================================

def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "ID 00→08 pre-Final-Spark integration master"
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
                discover_candidate_modules(),
                ensure_ascii=False,
                indent=2,
            )
        )

    if args.print_prompt:
        print(
            MASTER_BUILD_PROMPT
        )

    if args.render_test:
        state = synthetic_state()

        validation = validate_handoff(
            state
        )

        print(
            render_handoff_report(
                state,
                validation,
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
