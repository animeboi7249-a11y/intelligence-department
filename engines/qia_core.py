"""
General QIA Core v0.3 - domain-neutral intelligence kernel.

QIA Core coordinates identity, goals, perception, reasoning, uncertainty,
planning, decision, action, verification, evaluation, capability, resources,
delegation, governance, escalation and feedback.

Canonical memory is externalized to QIA Memory v1. Core no longer maintains
a second persistent memory implementation. The adapter below is a compatibility
facade only; all memory state/lifecycle/learning is owned by qia_memory_v1.

Standard-library only. No direct LLM calls and no direct external side effects.
LLMs, tools and external actions are injected through explicit interfaces.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Iterable, Mapping, Optional, Protocol, Sequence

from qia_memory_v1 import (
    QIAMemory, SQLiteMemoryStore as QIAMemoryStore, MemoryType as QMemoryType,
    MemoryState as QMemoryState, MemoryScope as QMemoryScope, Provenance as QProvenance, RelationType as QRelationType,
)


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def stable_hash(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class TaskState(str, Enum):
    RECEIVED = "RECEIVED"
    ANALYZING = "ANALYZING"
    PLANNING = "PLANNING"
    WAITING = "WAITING"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    UNCERTAIN = "UNCERTAIN"
    NEEDS_HUMAN = "NEEDS_HUMAN"
    CANCELLED = "CANCELLED"


class MemoryState(str, Enum):
    NEW = "NEW"
    CANDIDATE = "CANDIDATE"
    VALIDATED = "VALIDATED"
    ACTIVE = "ACTIVE"
    STALE = "STALE"
    ARCHIVED = "ARCHIVED"
    REJECTED = "REJECTED"


class EvidenceState(str, Enum):
    UNCHECKED = "UNCHECKED"
    VERIFIED = "VERIFIED"
    UNCERTAIN = "UNCERTAIN"
    REJECTED = "REJECTED"
    CONFLICTING = "CONFLICTING"


class CapabilityState(str, Enum):
    PROPOSED = "PROPOSED"
    CANDIDATE = "CANDIDATE"
    VALIDATED = "VALIDATED"
    ACTIVE = "ACTIVE"
    DEPRECATED = "DEPRECATED"


class RiskLevel(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class GoalPriority(str, Enum):
    LOW = "LOW"
    NORMAL = "NORMAL"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


# ---------------------------------------------------------------------------
# Core data models
# ---------------------------------------------------------------------------

@dataclass
class AgentIdentity:
    agent_id: str
    name: str
    role: str = "general"
    version: str = "0.1"
    parent_id: Optional[str] = None
    tags: list[str] = field(default_factory=list)


@dataclass
class SelfModel:
    identity: AgentIdentity
    strengths: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    active_capabilities: list[str] = field(default_factory=list)
    confidence: float = 0.5
    current_load: float = 0.0
    resource_budget: float = 1.0
    notes: dict[str, Any] = field(default_factory=dict)


@dataclass
class Goal:
    goal_id: str
    objective: str
    priority: GoalPriority = GoalPriority.NORMAL
    constraints: list[str] = field(default_factory=list)
    success_criteria: list[str] = field(default_factory=list)
    parent_goal_id: Optional[str] = None
    status: str = "ACTIVE"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class Observation:
    observation_id: str
    source: str
    content: Any
    observed_at: str = field(default_factory=utc_now)
    confidence: float = 0.5
    provenance: dict[str, Any] = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)


@dataclass
class WorldState:
    state_id: str
    entities: dict[str, Any] = field(default_factory=dict)
    facts: dict[str, Any] = field(default_factory=dict)
    updated_at: str = field(default_factory=utc_now)
    confidence: float = 0.5


@dataclass
class Uncertainty:
    item: str
    confidence: float
    impact: RiskLevel = RiskLevel.MEDIUM
    source: str = "agent"
    notes: str = ""


@dataclass
class Task:
    task_id: str
    objective: str
    state: TaskState = TaskState.RECEIVED
    agent_id: Optional[str] = None
    goal_id: Optional[str] = None
    parent_task_id: Optional[str] = None
    constraints: list[str] = field(default_factory=list)
    required_capabilities: list[str] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    evidence_requirement: str = "NORMAL"
    risk: RiskLevel = RiskLevel.LOW
    deadline: Optional[str] = None
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)


@dataclass
class PlanStep:
    step_id: str
    task_id: str
    description: str
    dependencies: list[str] = field(default_factory=list)
    required_capabilities: list[str] = field(default_factory=list)
    expected_output: str = ""
    status: str = "PENDING"


@dataclass
class Hypothesis:
    hypothesis_id: str
    claim: str
    prior_confidence: float = 0.5
    supporting_evidence: list[str] = field(default_factory=list)
    contradicting_evidence: list[str] = field(default_factory=list)
    current_confidence: float = 0.5
    status: str = "OPEN"


@dataclass
class ReasoningRecord:
    reasoning_id: str
    task_id: str
    question: str
    conclusion: str
    assumptions: list[str] = field(default_factory=list)
    alternatives: list[str] = field(default_factory=list)
    uncertainties: list[Uncertainty] = field(default_factory=list)
    hypotheses: list[Hypothesis] = field(default_factory=list)
    confidence: float = 0.5
    created_at: str = field(default_factory=utc_now)


@dataclass
class Decision:
    decision_id: str
    task_id: str
    choice: str
    rationale: str
    alternatives_considered: list[str] = field(default_factory=list)
    confidence: float = 0.5
    risk: RiskLevel = RiskLevel.LOW
    reversible: bool = True
    required_approval: bool = False
    approved: bool = False


@dataclass
class Action:
    action_id: str
    task_id: str
    actor_id: str
    action_type: str
    parameters: dict[str, Any] = field(default_factory=dict)
    expected_effect: str = ""
    risk: RiskLevel = RiskLevel.LOW
    external_side_effect: bool = False
    requires_approval: bool = False
    status: str = "PROPOSED"


@dataclass
class Evidence:
    evidence_id: str
    claim: str
    source: str
    content: Any
    state: EvidenceState = EvidenceState.UNCHECKED
    confidence: float = 0.5
    independent: bool = True
    observed_at: Optional[str] = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class VerificationResult:
    verification_id: str
    claim: str
    state: EvidenceState
    confidence: float
    reasons: list[str] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)


@dataclass
class Evaluation:
    evaluation_id: str
    subject_id: str
    quality: float
    accuracy: float
    usefulness: float
    efficiency: float
    reliability: float
    notes: str = ""
    created_at: str = field(default_factory=utc_now)

    @property
    def overall(self) -> float:
        vals = [self.quality, self.accuracy, self.usefulness, self.efficiency, self.reliability]
        return sum(vals) / len(vals)


@dataclass
class MemoryItem:
    memory_id: str
    content: Any
    memory_type: str = "fact"
    state: MemoryState = MemoryState.NEW
    confidence: float = 0.5
    utility: float = 0.5
    provenance: dict[str, Any] = field(default_factory=dict)
    agent_scope: Optional[str] = None
    tags: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)
    last_used_at: Optional[str] = None
    use_count: int = 0


@dataclass
class Capability:
    capability_id: str
    name: str
    description: str
    state: CapabilityState = CapabilityState.PROPOSED
    quality_score: float = 0.0
    reliability_score: float = 0.0
    usage_count: int = 0
    provider_agent_ids: list[str] = field(default_factory=list)
    procedure: list[str] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ResourceProfile:
    resource_id: str
    kind: str  # local_llm / cheap_api / strong_llm / tool / deterministic
    cost_weight: float = 0.0
    latency_weight: float = 0.0
    capability_tags: list[str] = field(default_factory=list)
    risk_limit: RiskLevel = RiskLevel.MEDIUM
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ResourceSelection:
    resource_id: str
    rationale: str
    score: float


@dataclass
class DelegationRequest:
    delegation_id: str
    parent_agent_id: str
    child_agent_id: Optional[str]
    task_id: str
    objective: str
    allowed_capabilities: list[str] = field(default_factory=list)
    allowed_actions: list[str] = field(default_factory=list)
    max_risk: RiskLevel = RiskLevel.MEDIUM
    expires_at: Optional[str] = None
    state: str = "PROPOSED"


@dataclass
class PolicyRule:
    action: str
    allowed: bool
    min_role: Optional[str] = None
    max_risk: RiskLevel = RiskLevel.MEDIUM
    require_human: bool = False
    notes: str = ""


@dataclass
class AuditEvent:
    event_id: str
    event_type: str
    actor_id: str
    subject_id: Optional[str]
    payload: dict[str, Any]
    created_at: str = field(default_factory=utc_now)


@dataclass
class Escalation:
    escalation_id: str
    task_id: str
    reason: str
    risk: RiskLevel
    requested_at: str = field(default_factory=utc_now)
    resolved: bool = False
    resolution: Optional[str] = None


# ---------------------------------------------------------------------------
# Store interfaces
# ---------------------------------------------------------------------------

class QIAStore(Protocol):
    def put(self, kind: str, key: str, value: Mapping[str, Any]) -> None: ...
    def get(self, kind: str, key: str) -> Optional[dict[str, Any]]: ...
    def delete(self, kind: str, key: str) -> None: ...
    def list(self, kind: str) -> list[dict[str, Any]]: ...
    def search(self, kind: str, query: str, limit: int = 10) -> list[dict[str, Any]]: ...


class InMemoryStore:
    def __init__(self) -> None:
        self._data: dict[str, dict[str, dict[str, Any]]] = {}
        self._lock = threading.RLock()

    def put(self, kind: str, key: str, value: Mapping[str, Any]) -> None:
        with self._lock:
            self._data.setdefault(kind, {})[key] = dict(value)

    def get(self, kind: str, key: str) -> Optional[dict[str, Any]]:
        with self._lock:
            value = self._data.get(kind, {}).get(key)
            return dict(value) if value is not None else None

    def delete(self, kind: str, key: str) -> None:
        with self._lock:
            self._data.get(kind, {}).pop(key, None)

    def list(self, kind: str) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(v) for v in self._data.get(kind, {}).values()]

    def search(self, kind: str, query: str, limit: int = 10) -> list[dict[str, Any]]:
        q = query.lower().strip()
        if not q:
            return self.list(kind)[:limit]
        results: list[tuple[int, dict[str, Any]]] = []
        for item in self.list(kind):
            text = json.dumps(item, ensure_ascii=False, default=str).lower()
            score = text.count(q)
            if score:
                results.append((score, item))
        results.sort(key=lambda x: x[0], reverse=True)
        return [x[1] for x in results[:limit]]


class SQLiteStore:
    """Simple persistent local store for QIA state. No external dependencies."""

    def __init__(self, path: str = "qia_core.db") -> None:
        self.path = path
        self._lock = threading.RLock()
        # 修真 09-05 (post-v0.3): busy_timeout + WAL — 兩個 qia_wrap cron 同時
        # tick 寫同一個 DB 時 lock contention 卡死 (21:35 hang 事件)。WAL 允許
        # 多 reader + 單 writer 並行; busy_timeout 等 lock 而唔係即時 fail。
        self._conn = sqlite3.connect(
            self.path, check_same_thread=False, timeout=30
        )
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=30000")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS qia_objects (kind TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY(kind,key))"
        )
        self._conn.commit()

    # 修真 09-05 backport (v0.2->v0.3): close() + context manager — Windows 檔案鎖
    # (test cleanup 刪唔到 .db — PermissionError WinError 32!)
    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    def __enter__(self) -> "SQLiteStore":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def put(self, kind: str, key: str, value: Mapping[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO qia_objects(kind,key,value) VALUES(?,?,?) ON CONFLICT(kind,key) DO UPDATE SET value=excluded.value",
                (kind, key, json.dumps(dict(value), ensure_ascii=False, default=str)),
            )
            self._conn.commit()

    def get(self, kind: str, key: str) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute("SELECT value FROM qia_objects WHERE kind=? AND key=?", (kind, key)).fetchone()
        return json.loads(row[0]) if row else None

    def delete(self, kind: str, key: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM qia_objects WHERE kind=? AND key=?", (kind, key))
            self._conn.commit()

    def list(self, kind: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT value FROM qia_objects WHERE kind=?", (kind,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def search(self, kind: str, query: str, limit: int = 10) -> list[dict[str, Any]]:
        # Deliberately simple fallback search; a richer backend can implement vector/graph retrieval.
        return InMemoryStoreSearchAdapter(self).search(kind, query, limit)


class InMemoryStoreSearchAdapter:
    def __init__(self, store: QIAStore) -> None:
        self.store = store

    def search(self, kind: str, query: str, limit: int = 10) -> list[dict[str, Any]]:
        q = query.lower().strip()
        values = self.store.list(kind)
        if not q:
            return values[:limit]
        scored: list[tuple[int, dict[str, Any]]] = []
        for item in values:
            text = json.dumps(item, ensure_ascii=False, default=str).lower()
            score = text.count(q)
            if score:
                scored.append((score, item))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [v for _, v in scored[:limit]]


def _task_from_dict(raw: Mapping[str, Any]) -> Task:
    d = dict(raw)
    d["state"] = _enum(d.get("state"), TaskState, TaskState.RECEIVED)
    d["risk"] = _enum(d.get("risk"), RiskLevel, RiskLevel.LOW)
    return Task(**d)


def _capability_from_dict(raw: Mapping[str, Any]) -> Capability:
    d = dict(raw)
    d["state"] = _enum(d.get("state"), CapabilityState, CapabilityState.PROPOSED)
    return Capability(**d)


def _action_from_dict(raw: Mapping[str, Any]) -> Action:
    d = dict(raw)
    d["risk"] = _enum(d.get("risk"), RiskLevel, RiskLevel.LOW)
    return Action(**d)


# ---------------------------------------------------------------------------
# Governance
# ---------------------------------------------------------------------------

_RISK_ORDER = {
    RiskLevel.LOW: 0,
    RiskLevel.MEDIUM: 1,
    RiskLevel.HIGH: 2,
    RiskLevel.CRITICAL: 3,
}


class GovernanceEngine:
    def __init__(self, store: QIAStore, policy: Optional[Sequence[PolicyRule]] = None) -> None:
        self.store = store
        self.rules: dict[str, PolicyRule] = {r.action: r for r in (policy or self.default_policy())}

    @staticmethod
    def default_policy() -> list[PolicyRule]:
        return [
            PolicyRule("memory.read", True, max_risk=RiskLevel.LOW),
            PolicyRule("memory.write", True, max_risk=RiskLevel.MEDIUM),
            PolicyRule("task.create", True, max_risk=RiskLevel.MEDIUM),
            PolicyRule("task.delegate", True, max_risk=RiskLevel.HIGH),
            PolicyRule("capability.register", True, max_risk=RiskLevel.MEDIUM),
            PolicyRule("capability.activate", True, max_risk=RiskLevel.HIGH),
            PolicyRule("policy.modify", False, max_risk=RiskLevel.LOW, notes="Governance cannot self-modify by default."),
            PolicyRule("external.side_effect", False, max_risk=RiskLevel.MEDIUM, require_human=True),
            PolicyRule("agent.spawn", False, max_risk=RiskLevel.MEDIUM, require_human=True),
        ]

    def authorize(self, actor: AgentIdentity, action: str, risk: RiskLevel) -> tuple[bool, str, bool]:
        rule = self.rules.get(action)
        if rule is None:
            return False, "No policy rule exists for action", True
        if not rule.allowed:
            return False, rule.notes or "Action denied by policy", rule.require_human
        if _RISK_ORDER[risk] > _RISK_ORDER[rule.max_risk]:
            return False, f"Risk {risk.value} exceeds policy maximum {rule.max_risk.value}", True
        if rule.min_role and actor.role != rule.min_role:
            return False, f"Role {actor.role} does not satisfy {rule.min_role}", True
        return True, "Allowed", rule.require_human

    def set_policy(self, actor: AgentIdentity, rule: PolicyRule) -> None:
        ok, reason, _ = self.authorize(actor, "policy.modify", RiskLevel.HIGH)
        if not ok:
            raise PermissionError(reason)
        self.rules[rule.action] = rule


def _enum(value: Any, enum_cls: type[Enum], default: Enum) -> Enum:
    if isinstance(value, enum_cls):
        return value
    try:
        return enum_cls(value)
    except (ValueError, TypeError):
        return default


# ---------------------------------------------------------------------------
# Canonical QIA Memory integration
# ---------------------------------------------------------------------------

_CORE_TO_QIA_TYPE = {
    "fact": QMemoryType.FACT,
    "experience": QMemoryType.EXPERIENCE,
    "episode": QMemoryType.EPISODE,
    "procedure": QMemoryType.PROCEDURE,
    "capability": QMemoryType.CAPABILITY,
    "decision": QMemoryType.DECISION,
    "preference": QMemoryType.PREFERENCE,
    "policy": QMemoryType.POLICY,
}

_QIA_TO_CORE_STATE = {
    QMemoryState.RAW: MemoryState.NEW,
    QMemoryState.CANDIDATE: MemoryState.CANDIDATE,
    QMemoryState.VALIDATING: MemoryState.VALIDATED,
    QMemoryState.ACTIVE: MemoryState.ACTIVE,
    QMemoryState.CONFIRMED: MemoryState.VALIDATED,
    QMemoryState.STALE: MemoryState.STALE,
    QMemoryState.ARCHIVED: MemoryState.ARCHIVED,
}


class QIAMemoryFacade:
    """Compatibility facade over the canonical QIA Memory v1 engine."""

    def __init__(self, governance: GovernanceEngine, *, db_path: str = "memory/qia-memory.db") -> None:
        self.governance = governance
        self.store = QIAMemoryStore(db_path)
        self.engine = QIAMemory(self.store)

    @staticmethod
    def _to_compat(memory: Any) -> MemoryItem:
        return MemoryItem(
            memory_id=memory.id,
            content=memory.content,
            memory_type=memory.memory_type.value.lower(),
            state=_QIA_TO_CORE_STATE.get(memory.state, MemoryState.NEW),
            confidence=memory.confidence,
            utility=memory.utility,
            provenance={
                "source_type": memory.provenance.source_type,
                "source_id": memory.provenance.source_id,
                "source_uri": memory.provenance.source_uri,
                "evidence_ids": list(memory.provenance.evidence_ids),
            },
            agent_scope=memory.owner_id or None,
            tags=list(memory.tags),
            created_at=datetime.fromtimestamp(memory.created_at, tz=timezone.utc).isoformat(),
            updated_at=datetime.fromtimestamp(memory.updated_at, tz=timezone.utc).isoformat(),
            last_used_at=(
                datetime.fromtimestamp(memory.last_used_at, tz=timezone.utc).isoformat()
                if memory.last_used_at else None
            ),
            use_count=memory.usage_count,
        )

    def _authorize(self, actor: AgentIdentity, action: str, risk: RiskLevel = RiskLevel.LOW) -> None:
        ok, reason, _ = self.governance.authorize(actor, action, risk)
        if not ok:
            raise PermissionError(reason)

    def candidate(self, actor: AgentIdentity, content: Any, memory_type: str = "fact", *,
                  confidence: float = 0.5, utility: float = 0.5,
                  provenance: Optional[Mapping[str, Any]] = None,
                  agent_scope: Optional[str] = None, tags: Optional[Sequence[str]] = None) -> MemoryItem:
        self._authorize(actor, "memory.write", RiskLevel.LOW)
        qtype = _CORE_TO_QIA_TYPE.get(str(memory_type).lower(), QMemoryType.FACT)
        if isinstance(content, str):
            body = content
        else:
            body = json.dumps(content, ensure_ascii=False, default=str)
        p = provenance or {}
        prov = QProvenance(
            source_type=str(p.get("source_type", "agent")),
            source_id=str(p.get("source_id", agent_scope or actor.agent_id)),
            source_uri=str(p.get("source_uri", "")),
            author=str(p.get("author", actor.name)),
            evidence_ids=tuple(str(x) for x in p.get("evidence_ids", ())),
        )
        m = self.engine.ingest(
            memory_type=qtype,
            title=str(p.get("title", memory_type)),
            content=body,
            scope=QMemoryScope.AGENT if agent_scope else QMemoryScope.GLOBAL,
            owner_id=agent_scope or actor.agent_id,
            confidence=confidence,
            utility=utility,
            reliability=float(p.get("reliability", confidence)),
            tags=tags or (),
            provenance=prov,
            state=QMemoryState.CANDIDATE,
            evaluate=False,
        )
        return self._to_compat(m)

    def promote(self, memory_id: str, target: MemoryState = MemoryState.ACTIVE) -> MemoryItem:
        m = self.store.get(memory_id)
        if not m:
            raise KeyError(memory_id)
        if target in (MemoryState.VALIDATED, MemoryState.ACTIVE):
            q = self.engine.validate(memory_id, confirmed=(target == MemoryState.VALIDATED))
            return self._to_compat(q)
        if target == MemoryState.STALE:
            q = self.engine.transition(memory_id, QMemoryState.STALE)
            return self._to_compat(q)
        if target == MemoryState.ARCHIVED:
            q = self.engine.transition(memory_id, QMemoryState.ARCHIVED)
            return self._to_compat(q)
        return self._to_compat(m)

    def retrieve(self, actor: AgentIdentity, query: str, limit: int = 10, *, include_non_active: bool = False) -> list[MemoryItem]:
        self._authorize(actor, "memory.read", RiskLevel.LOW)
        results = self.engine.retrieve(
            query,
            owner_id=actor.agent_id,
            limit=limit,
            include_stale=include_non_active,
        )
        items = [self._to_compat(r.memory) for r in results]
        for item in items:
            self.engine.mark_used(item.memory_id, task_id="core-retrieval")
        return items

    def consolidate(self, actor: AgentIdentity, memory_ids: Sequence[str], *, new_content: Any,
                    memory_type: str = "procedure", confidence: float = 0.7, utility: float = 0.8,
                    tags: Optional[Sequence[str]] = None) -> MemoryItem:
        self._authorize(actor, "memory.write", RiskLevel.MEDIUM)
        if isinstance(new_content, str):
            body = new_content
        else:
            body = json.dumps(new_content, ensure_ascii=False, default=str)
        qtype = _CORE_TO_QIA_TYPE.get(str(memory_type).lower(), QMemoryType.PROCEDURE)
        m = self.engine.ingest(
            memory_type=qtype,
            title=f"Consolidated {memory_type}",
            content=body,
            scope=QMemoryScope.AGENT,
            owner_id=actor.agent_id,
            confidence=confidence,
            utility=utility,
            reliability=confidence,
            tags=tags or ("consolidated",),
            provenance=QProvenance(source_type="qia_consolidation", source_id=actor.agent_id, evidence_ids=tuple(memory_ids)),
            state=QMemoryState.CANDIDATE,
            evaluate=False,
        )
        for source_id in memory_ids:
            if self.store.get(source_id):
                self.store.add_relation(m.id, source_id, QRelationType.DERIVED_FROM, confidence)
        return self._to_compat(m)

    def extract_capability_candidate(self, actor: AgentIdentity, memory_ids: Sequence[str], name: str,
                                     description: str, procedure: Sequence[str]) -> Capability:
        self._authorize(actor, "capability.register", RiskLevel.LOW)
        valid = [self.store.get(mid) for mid in memory_ids]
        valid = [x for x in valid if x is not None]
        if not valid:
            raise ValueError("No valid source memories")
        avg = sum(x.confidence for x in valid) / len(valid)
        cap = Capability(
            capability_id=new_id("cap"), name=name, description=description,
            state=CapabilityState.CANDIDATE, quality_score=avg,
            reliability_score=avg, provider_agent_ids=[actor.agent_id],
            procedure=list(procedure), evidence_ids=list(memory_ids),
        )
        self.store.put("capability_bridge", cap.capability_id, asdict(cap))
        return cap

    def record_experience_outcome(self, memory_id: str, *, task_id: str, success: bool, utility: float, notes: str = "") -> MemoryItem:
        m = self.engine.record_outcome(memory_id, task_id=task_id, success=success, utility=utility, notes=notes)
        return self._to_compat(m)

    def context(self, actor: AgentIdentity, query: str, limit: int = 8) -> list[MemoryItem]:
        return self.retrieve(actor, query, limit=limit)

    def close(self) -> None:
        self.store.close()

# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------

class VerificationEngine:
    def __init__(self, store: QIAStore) -> None:
        self.store = store

    def add_evidence(self, evidence: Evidence) -> None:
        self.store.put("evidence", evidence.evidence_id, asdict(evidence))

    def verify(self, claim: str, evidence_ids: Sequence[str], *, threshold: float = 0.70,
               require_independent: bool = True) -> VerificationResult:
        evidences: list[Evidence] = []
        reasons: list[str] = []
        for eid in evidence_ids:
            raw = self.store.get("evidence", eid)
            if raw:
                evidences.append(Evidence(**raw))
        if not evidences:
            return VerificationResult(new_id("ver"), claim, EvidenceState.UNCERTAIN, 0.0,
                                      ["No evidence supplied"], [])
        independent_count = len({e.source for e in evidences if e.independent})
        avg = sum(e.confidence for e in evidences) / len(evidences)
        rejected = [e for e in evidences if e.state == EvidenceState.REJECTED]
        conflicting = [e for e in evidences if e.state == EvidenceState.CONFLICTING]
        if rejected and not conflicting and avg < threshold:
            state = EvidenceState.REJECTED
            reasons.append("Evidence includes rejected items and aggregate confidence is low")
        elif conflicting:
            state = EvidenceState.CONFLICTING
            reasons.append("Conflicting evidence detected")
        elif require_independent and independent_count < 2 and len(evidences) > 1:
            state = EvidenceState.UNCERTAIN
            reasons.append("Insufficient independent sources")
        elif avg >= threshold:
            state = EvidenceState.VERIFIED
            reasons.append("Aggregate evidence confidence meets threshold")
        else:
            state = EvidenceState.UNCERTAIN
            reasons.append("Aggregate evidence confidence below threshold")
        result = VerificationResult(new_id("ver"), claim, state, avg, reasons, list(evidence_ids))
        self.store.put("verification", result.verification_id, asdict(result))
        return result


# ---------------------------------------------------------------------------
# Evaluation / learning
# ---------------------------------------------------------------------------

class EvaluationEngine:
    def __init__(self, store: QIAStore) -> None:
        self.store = store

    def evaluate(self, subject_id: str, *, quality: float, accuracy: float, usefulness: float,
                 efficiency: float, reliability: float, notes: str = "") -> Evaluation:
        values = [quality, accuracy, usefulness, efficiency, reliability]
        if any(not 0.0 <= v <= 1.0 for v in values):
            raise ValueError("Evaluation values must be in [0,1]")
        result = Evaluation(new_id("eval"), subject_id, quality, accuracy, usefulness, efficiency, reliability, notes)
        self.store.put("evaluation", result.evaluation_id, asdict(result))
        return result

    def aggregate(self, subject_id: str) -> Optional[Evaluation]:
        raws = [x for x in self.store.list("evaluation") if x.get("subject_id") == subject_id]
        if not raws:
            return None
        n = len(raws)
        fields = ["quality", "accuracy", "usefulness", "efficiency", "reliability"]
        kwargs = {f: sum(float(x[f]) for x in raws) / n for f in fields}
        return Evaluation(new_id("evalagg"), subject_id, **kwargs, notes=f"Aggregate of {n} evaluations")

    def update_capability_from_evaluation(self, capability_id: str, evaluation: Evaluation) -> Capability:
        raw = self.store.get("capability", capability_id)
        if not raw:
            raise KeyError(capability_id)
        cap = _capability_from_dict(raw)
        cap.usage_count += 1
        alpha = 1.0 / cap.usage_count
        cap.quality_score = (1 - alpha) * cap.quality_score + alpha * evaluation.overall
        cap.reliability_score = (1 - alpha) * cap.reliability_score + alpha * evaluation.reliability
        if cap.usage_count >= 2 and cap.quality_score >= 0.65 and cap.reliability_score >= 0.65:
            cap.state = CapabilityState.ACTIVE
        self.store.put("capability", capability_id, asdict(cap))
        return cap


# ---------------------------------------------------------------------------
# Capability registry
# ---------------------------------------------------------------------------

class CapabilityRegistry:
    def __init__(self, store: QIAStore, governance: GovernanceEngine) -> None:
        self.store = store
        self.governance = governance

    def register(self, actor: AgentIdentity, capability: Capability) -> None:
        ok, reason, _ = self.governance.authorize(actor, "capability.register", RiskLevel.LOW)
        if not ok:
            raise PermissionError(reason)
        self.store.put("capability", capability.capability_id, asdict(capability))

    def activate(self, actor: AgentIdentity, capability_id: str) -> Capability:
        ok, reason, human = self.governance.authorize(actor, "capability.activate", RiskLevel.MEDIUM)
        if not ok:
            raise PermissionError(reason)
        raw = self.store.get("capability", capability_id)
        if not raw:
            raise KeyError(capability_id)
        cap = _capability_from_dict(raw)
        if cap.quality_score < 0.65 or cap.reliability_score < 0.65:
            raise ValueError("Capability quality/reliability too low to activate")
        if human:
            raise PermissionError("Human approval required by governance policy")
        cap.state = CapabilityState.ACTIVE
        self.store.put("capability", capability_id, asdict(cap))
        return cap

    def find(self, required: Sequence[str], limit: int = 10) -> list[Capability]:
        req = {x.lower() for x in required}
        caps: list[tuple[int, Capability]] = []
        for raw in self.store.list("capability"):
            cap = _capability_from_dict(raw)
            if cap.state not in (CapabilityState.ACTIVE, CapabilityState.VALIDATED):
                continue
            haystack = {cap.name.lower(), cap.description.lower(), *(x.lower() for x in cap.metadata.get("tags", []))}
            score = len(req & haystack)
            if score or not req:
                caps.append((score, cap))
        caps.sort(key=lambda x: (x[0], x[1].quality_score, x[1].reliability_score), reverse=True)
        return [c for _, c in caps[:limit]]


# ---------------------------------------------------------------------------
# Resource / model routing
# ---------------------------------------------------------------------------

class ResourceRouter:
    def __init__(self) -> None:
        self.resources: dict[str, ResourceProfile] = {}

    def register(self, resource: ResourceProfile) -> None:
        self.resources[resource.resource_id] = resource

    def select(self, *, required_capabilities: Sequence[str], risk: RiskLevel, complexity: float,
               budget: float = 1.0, latency_sensitive: bool = False) -> ResourceSelection:
        req = {r.lower() for r in required_capabilities}
        candidates: list[tuple[float, ResourceProfile]] = []
        for resource in self.resources.values():
            if _RISK_ORDER[resource.risk_limit] < _RISK_ORDER[risk]:
                continue
            tag_match = len(req & {x.lower() for x in resource.capability_tags})
            capability_score = tag_match / max(1, len(req)) if req else 0.5
            suitability = capability_score + 0.35 * complexity
            suitability -= 0.20 * resource.cost_weight
            if latency_sensitive:
                suitability -= 0.20 * resource.latency_weight
            if resource.cost_weight > budget:
                suitability -= 1.0
            candidates.append((suitability, resource))
        if not candidates:
            raise RuntimeError("No resource satisfies the risk/capability constraints")
        candidates.sort(key=lambda x: x[0], reverse=True)
        score, resource = candidates[0]
        return ResourceSelection(resource.resource_id, f"Selected by capability/risk/cost/latency score={score:.3f}", score)


# ---------------------------------------------------------------------------
# Planner / reasoning / decisions
# ---------------------------------------------------------------------------

class Planner:
    def create_plan(self, task: Task) -> list[PlanStep]:
        if not task.required_capabilities:
            return [PlanStep(new_id("step"), task.task_id, task.objective, expected_output="Task result")]
        steps: list[PlanStep] = []
        previous: Optional[str] = None
        for capability in task.required_capabilities:
            step = PlanStep(
                step_id=new_id("step"),
                task_id=task.task_id,
                description=f"Execute capability: {capability}",
                dependencies=[previous] if previous else [],
                required_capabilities=[capability],
                expected_output=f"Result for {capability}",
            )
            steps.append(step)
            previous = step.step_id
        return steps


class ReasoningEngine:
    """Records structured reasoning; it does not pretend to be an LLM."""

    def __init__(self, store: QIAStore) -> None:
        self.store = store

    def record(self, task_id: str, question: str, conclusion: str, *, assumptions: Sequence[str] = (),
               alternatives: Sequence[str] = (), uncertainties: Sequence[Uncertainty] = (),
               hypotheses: Sequence[Hypothesis] = (), confidence: float = 0.5) -> ReasoningRecord:
        record = ReasoningRecord(new_id("reason"), task_id, question, conclusion, list(assumptions),
                                 list(alternatives), list(uncertainties), list(hypotheses), confidence)
        self.store.put("reasoning", record.reasoning_id, asdict(record))
        return record

    def challenge(self, record: ReasoningRecord) -> list[str]:
        challenges: list[str] = []
        if not record.assumptions:
            challenges.append("No explicit assumptions recorded")
        if not record.alternatives:
            challenges.append("No alternatives considered")
        if not record.uncertainties:
            challenges.append("No uncertainties recorded")
        if record.confidence > 0.8 and any(u.confidence < 0.5 for u in record.uncertainties):
            challenges.append("High conclusion confidence conflicts with low-confidence uncertainty items")
        return challenges


class DecisionEngine:
    def decide(self, task: Task, choice: str, rationale: str, *, alternatives: Sequence[str] = (),
               confidence: float = 0.5, reversible: bool = True) -> Decision:
        approval = task.risk in (RiskLevel.HIGH, RiskLevel.CRITICAL) or not reversible
        return Decision(new_id("dec"), task.task_id, choice, rationale, list(alternatives), confidence,
                        task.risk, reversible, approval, approved=not approval)


# ---------------------------------------------------------------------------
# Action execution
# ---------------------------------------------------------------------------

class ActionExecutor:
    """Safe by default: external effects require explicit host implementation and governance approval."""

    def __init__(self, governance: GovernanceEngine, audit: "AuditLogger") -> None:
        self.governance = governance
        self.audit = audit
        self.handlers: dict[str, Callable[[dict[str, Any]], Any]] = {}

    def register_handler(self, action_type: str, handler: Callable[[dict[str, Any]], Any]) -> None:
        self.handlers[action_type] = handler

    def dry_run(self, actor: AgentIdentity, action: Action) -> dict[str, Any]:
        ok, reason, human = self.governance.authorize(
            actor,
            "external.side_effect" if action.external_side_effect else action.action_type,
            action.risk,
        )
        return {"allowed": ok, "reason": reason, "human_approval": human, "action": asdict(action), "mode": "DRY_RUN"}

    def execute(self, actor: AgentIdentity, action: Action) -> Any:
        ok, reason, human = self.governance.authorize(
            actor,
            "external.side_effect" if action.external_side_effect else action.action_type,
            action.risk,
        )
        if not ok or human:
            action.status = "BLOCKED" if not ok else "NEEDS_HUMAN"
            self.audit.log("ACTION_BLOCKED", actor.agent_id, action.task_id, {"reason": reason, "human": human})
            raise PermissionError(reason if not human else "Human approval required")
        handler = self.handlers.get(action.action_type)
        if not handler:
            raise KeyError(f"No handler registered for {action.action_type}")
        action.status = "EXECUTING"
        result = handler(action.parameters)
        action.status = "COMPLETED"
        self.audit.log("ACTION_EXECUTED", actor.agent_id, action.task_id, {"action": asdict(action)})
        return result


# ---------------------------------------------------------------------------
# Audit / escalation / coordination
# ---------------------------------------------------------------------------

class AuditLogger:
    def __init__(self, store: QIAStore) -> None:
        self.store = store

    def log(self, event_type: str, actor_id: str, subject_id: Optional[str], payload: Mapping[str, Any]) -> AuditEvent:
        event = AuditEvent(new_id("audit"), event_type, actor_id, subject_id, dict(payload))
        self.store.put("audit", event.event_id, asdict(event))
        return event


class EscalationManager:
    def __init__(self, store: QIAStore) -> None:
        self.store = store

    def escalate(self, task_id: str, reason: str, risk: RiskLevel) -> Escalation:
        esc = Escalation(new_id("esc"), task_id, reason, risk)
        self.store.put("escalation", esc.escalation_id, asdict(esc))
        return esc


class CoordinationEngine:
    def __init__(self, store: QIAStore, governance: GovernanceEngine) -> None:
        self.store = store
        self.governance = governance

    def delegate(self, actor: AgentIdentity, request: DelegationRequest) -> DelegationRequest:
        ok, reason, human = self.governance.authorize(actor, "task.delegate", request.max_risk)
        if not ok:
            raise PermissionError(reason)
        if human:
            request.state = "NEEDS_HUMAN"
        else:
            request.state = "APPROVED"
        self.store.put("delegation", request.delegation_id, asdict(request))
        return request


# ---------------------------------------------------------------------------
# Task/state manager
# ---------------------------------------------------------------------------

class TaskManager:
    _allowed: dict[TaskState, set[TaskState]] = {
        TaskState.RECEIVED: {TaskState.ANALYZING, TaskState.CANCELLED},
        TaskState.ANALYZING: {TaskState.PLANNING, TaskState.BLOCKED, TaskState.NEEDS_HUMAN, TaskState.CANCELLED},
        TaskState.PLANNING: {TaskState.EXECUTING, TaskState.WAITING, TaskState.BLOCKED, TaskState.NEEDS_HUMAN},
        TaskState.WAITING: {TaskState.EXECUTING, TaskState.BLOCKED, TaskState.CANCELLED},
        TaskState.EXECUTING: {TaskState.VERIFYING, TaskState.FAILED, TaskState.UNCERTAIN, TaskState.NEEDS_HUMAN},
        TaskState.VERIFYING: {TaskState.COMPLETED, TaskState.EXECUTING, TaskState.UNCERTAIN, TaskState.NEEDS_HUMAN, TaskState.FAILED},
        TaskState.UNCERTAIN: {TaskState.VERIFYING, TaskState.NEEDS_HUMAN, TaskState.FAILED},
        TaskState.NEEDS_HUMAN: {TaskState.EXECUTING, TaskState.VERIFYING, TaskState.COMPLETED, TaskState.CANCELLED},
        TaskState.COMPLETED: set(),
        TaskState.FAILED: set(),
        TaskState.BLOCKED: {TaskState.ANALYZING, TaskState.CANCELLED},
        TaskState.CANCELLED: set(),
    }

    def __init__(self, store: QIAStore, audit: AuditLogger) -> None:
        self.store = store
        self.audit = audit

    def create(self, objective: str, *, agent_id: Optional[str] = None, goal_id: Optional[str] = None,
               constraints: Sequence[str] = (), required_capabilities: Sequence[str] = (),
               dependencies: Sequence[str] = (), evidence_requirement: str = "NORMAL",
               risk: RiskLevel = RiskLevel.LOW, metadata: Optional[Mapping[str, Any]] = None) -> Task:
        task = Task(new_id("task"), objective, agent_id=agent_id, goal_id=goal_id, constraints=list(constraints),
                    required_capabilities=list(required_capabilities), dependencies=list(dependencies),
                    evidence_requirement=evidence_requirement, risk=risk, metadata=dict(metadata or {}))
        self.store.put("task", task.task_id, asdict(task))
        if agent_id:
            self.audit.log("TASK_CREATED", agent_id, task.task_id, asdict(task))
        return task

    def get(self, task_id: str) -> Task:
        raw = self.store.get("task", task_id)
        if not raw:
            raise KeyError(task_id)
        return _task_from_dict(raw)

    def transition(self, task_id: str, new_state: TaskState, actor_id: str) -> Task:
        task = self.get(task_id)
        if new_state not in self._allowed[task.state]:
            raise ValueError(f"Illegal task transition {task.state.value} -> {new_state.value}")
        task.state = new_state
        task.updated_at = utc_now()
        self.store.put("task", task.task_id, asdict(task))
        self.audit.log("TASK_STATE", actor_id, task.task_id, {"state": new_state.value})
        return task


# ---------------------------------------------------------------------------
# QIA Core orchestrator
# ---------------------------------------------------------------------------

class QIACore:
    """Main façade exposing the domain-neutral QIA primitives."""

    VERSION = "0.3"

    def __init__(self, *, store: Optional[QIAStore] = None, identity: Optional[AgentIdentity] = None,
                 policy: Optional[Sequence[PolicyRule]] = None,
                 memory_db_path: str = "memory/qia-memory.db") -> None:
        self.store = store or InMemoryStore()
        self.identity = identity or AgentIdentity(new_id("agent"), "QIA Agent")
        self.self_model = SelfModel(self.identity)
        self.audit = AuditLogger(self.store)
        self.governance = GovernanceEngine(self.store, policy)
        self.memory = QIAMemoryFacade(self.governance, db_path=memory_db_path)
        self.verifier = VerificationEngine(self.store)
        self.evaluator = EvaluationEngine(self.store)
        self.capabilities = CapabilityRegistry(self.store, self.governance)
        self.resources = ResourceRouter()
        self.planner = Planner()
        self.reasoning = ReasoningEngine(self.store)
        self.decisions = DecisionEngine()
        self.actions = ActionExecutor(self.governance, self.audit)
        self.escalation = EscalationManager(self.store)
        self.coordination = CoordinationEngine(self.store, self.governance)
        self.tasks = TaskManager(self.store, self.audit)
        self.world_state = WorldState(new_id("world"))
        self.goals: dict[str, Goal] = {}

    # --- identity / goals -------------------------------------------------
    def register_goal(self, objective: str, *, priority: GoalPriority = GoalPriority.NORMAL,
                      constraints: Sequence[str] = (), success_criteria: Sequence[str] = ()) -> Goal:
        goal = Goal(new_id("goal"), objective, priority, list(constraints), list(success_criteria))
        self.goals[goal.goal_id] = goal
        self.store.put("goal", goal.goal_id, asdict(goal))
        return goal

    def update_self_model(self, *, strengths: Optional[Sequence[str]] = None,
                          limitations: Optional[Sequence[str]] = None,
                          confidence: Optional[float] = None) -> SelfModel:
        if strengths is not None:
            self.self_model.strengths = list(strengths)
        if limitations is not None:
            self.self_model.limitations = list(limitations)
        if confidence is not None:
            self.self_model.confidence = max(0.0, min(1.0, confidence))
        return self.self_model

    # --- perception / world state ----------------------------------------
    def ingest_observation(self, observation: Observation) -> WorldState:
        self.store.put("observation", observation.observation_id, asdict(observation))
        # Explicitly conservative: observations update state but retain source/confidence.
        if isinstance(observation.content, Mapping):
            self.world_state.facts.update(dict(observation.content))
        else:
            self.world_state.facts[observation.observation_id] = observation.content
        self.world_state.confidence = min(1.0, max(self.world_state.confidence, observation.confidence))
        self.world_state.updated_at = utc_now()
        self.store.put("world_state", self.world_state.state_id, asdict(self.world_state))
        return self.world_state

    # --- task loop --------------------------------------------------------
    def open_task(self, objective: str, *, goal_id: Optional[str] = None,
                  required_capabilities: Sequence[str] = (), constraints: Sequence[str] = (),
                  risk: RiskLevel = RiskLevel.LOW, evidence_requirement: str = "NORMAL") -> Task:
        return self.tasks.create(objective, agent_id=self.identity.agent_id, goal_id=goal_id,
                                 required_capabilities=required_capabilities, constraints=constraints,
                                 risk=risk, evidence_requirement=evidence_requirement)

    def plan_task(self, task_id: str) -> list[PlanStep]:
        task = self.tasks.get(task_id)
        if task.state == TaskState.RECEIVED:
            self.tasks.transition(task_id, TaskState.ANALYZING, self.identity.agent_id)
            task = self.tasks.get(task_id)
        if task.state == TaskState.ANALYZING:
            self.tasks.transition(task_id, TaskState.PLANNING, self.identity.agent_id)
        steps = self.planner.create_plan(self.tasks.get(task_id))
        for step in steps:
            self.store.put("plan_step", step.step_id, asdict(step))
        return steps

    def decide_and_prepare(self, task_id: str, choice: str, rationale: str, *, confidence: float = 0.5,
                           reversible: bool = True) -> Decision:
        task = self.tasks.get(task_id)
        decision = self.decisions.decide(task, choice, rationale, confidence=confidence, reversible=reversible)
        self.store.put("decision", decision.decision_id, asdict(decision))
        return decision

    def propose_action(self, task_id: str, action_type: str, parameters: Optional[Mapping[str, Any]] = None,
                       *, risk: RiskLevel = RiskLevel.LOW, external_side_effect: bool = False,
                       expected_effect: str = "") -> Action:
        action = Action(new_id("action"), task_id, self.identity.agent_id, action_type,
                        dict(parameters or {}), expected_effect, risk, external_side_effect,
                        requires_approval=external_side_effect or risk in (RiskLevel.HIGH, RiskLevel.CRITICAL))
        self.store.put("action", action.action_id, asdict(action))
        return action

    def run_dry_action(self, action_id: str) -> dict[str, Any]:
        raw = self.store.get("action", action_id)
        if not raw:
            raise KeyError(action_id)
        return self.actions.dry_run(self.identity, _action_from_dict(raw))

    # --- learning ---------------------------------------------------------
    def learn_from_evaluation(self, capability_id: str, evaluation: Evaluation) -> Capability:
        return self.evaluator.update_capability_from_evaluation(capability_id, evaluation)

    # --- closed-loop intelligence -----------------------------------------
    def task_context(self, task_id: str, query: Optional[str] = None, limit: int = 8) -> dict[str, Any]:
        task = self.tasks.get(task_id)
        q = query or task.objective
        memories = self.memory.context(self.identity, q, limit=limit)
        capabilities = self.capabilities.find(task.required_capabilities, limit=limit)
        return {
            "task": asdict(task),
            "memories": [asdict(m) for m in memories],
            "capabilities": [asdict(c) for c in capabilities],
            "world_state": asdict(self.world_state),
        }

    def deliberate(self, task_id: str, question: str, *, assumptions: Sequence[str] = (), alternatives: Sequence[str] = ()) -> ReasoningRecord:
        task = self.tasks.get(task_id)
        # Retrieve relevant memories before reasoning; the actual LLM/human
        # conclusion is supplied by the caller/runtime through `record`.
        relevant = self.memory.retrieve(self.identity, question, limit=8)
        context_note = f"Relevant memory items: {len(relevant)}"
        return self.reasoning.record(
            task.task_id,
            question,
            conclusion=context_note,
            assumptions=assumptions,
            alternatives=alternatives,
            confidence=min(1.0, 0.5 + 0.05 * len(relevant)),
        )

    def record_experience(self, task_id: str, *, summary: str, success: bool, utility: float,
                          confidence: float = 0.7, tags: Sequence[str] = ()) -> MemoryItem:
        task = self.tasks.get(task_id)
        item = self.memory.candidate(
            self.identity,
            summary,
            memory_type="experience",
            confidence=confidence,
            utility=utility,
            provenance={"title": f"Experience: {task.objective}", "source_id": self.identity.agent_id},
            agent_scope=self.identity.agent_id,
            tags=list(tags) + ["task-experience"],
        )
        self.memory.promote(item.memory_id, MemoryState.ACTIVE if success else MemoryState.CANDIDATE)
        if success:
            self.memory.record_experience_outcome(
                item.memory_id,
                task_id=task_id,
                success=True,
                utility=utility,
            )
        return self.memory.retrieve(self.identity, summary, limit=1)[0] if success else item

    def feedback(self, task_id: str, *, quality: float, accuracy: float, usefulness: float,
                 efficiency: float, reliability: float, notes: str = "") -> Evaluation:
        evaluation = self.evaluator.evaluate(
            task_id,
            quality=quality,
            accuracy=accuracy,
            usefulness=usefulness,
            efficiency=efficiency,
            reliability=reliability,
            notes=notes,
        )
        self.audit.log("TASK_FEEDBACK", self.identity.agent_id, task_id, asdict(evaluation))
        return evaluation

    def finish_task(self, task_id: str, *, success: bool = True, notes: str = "") -> Task:
        current = self.tasks.get(task_id)
        if current.state == TaskState.RECEIVED:
            self.tasks.transition(task_id, TaskState.ANALYZING, self.identity.agent_id)
            current = self.tasks.get(task_id)
        if current.state == TaskState.ANALYZING:
            self.tasks.transition(task_id, TaskState.PLANNING, self.identity.agent_id)
            current = self.tasks.get(task_id)
        if current.state == TaskState.PLANNING:
            self.tasks.transition(task_id, TaskState.EXECUTING, self.identity.agent_id)
            current = self.tasks.get(task_id)
        if current.state == TaskState.EXECUTING:
            self.tasks.transition(task_id, TaskState.VERIFYING, self.identity.agent_id)
            current = self.tasks.get(task_id)
        if current.state == TaskState.VERIFYING:
            self.tasks.transition(task_id, TaskState.COMPLETED if success else TaskState.FAILED, self.identity.agent_id)
        self.audit.log("TASK_FINISHED", self.identity.agent_id, task_id, {"success": success, "notes": notes})
        return self.tasks.get(task_id)

    def health(self) -> dict[str, Any]:
        memory_count = len(self.memory.store.list(limit=100000))
        return {
            "qia_version": self.VERSION,
            "agent": asdict(self.identity),
            "memory_backend": "QIA Memory v1",
            "memory_count": memory_count,
            "capability_count": len(self.store.list("capability")),
            "task_count": len(self.store.list("task")),
            "verification_count": len(self.store.list("verification")),
            "evaluation_count": len(self.store.list("evaluation")),
            "audit_count": len(self.store.list("audit")),
        }


    def close(self) -> None:
        self.memory.close()
        if isinstance(self.store, SQLiteStore):
            try:
                self.store._conn.close()
            except Exception:
                pass



# ---------------------------------------------------------------------------
# Minimal example / smoke test
# ---------------------------------------------------------------------------


def demo() -> dict[str, Any]:
    core = QIACore(identity=AgentIdentity("agent_demo", "Demo Agent", role="general"))

    goal = core.register_goal(
        "Improve answer reliability",
        priority=GoalPriority.HIGH,
        success_criteria=["Claims are appropriately verified"],
    )

    task = core.open_task(
        "Research a topic and report verified findings",
        goal_id=goal.goal_id,
        required_capabilities=["research", "verification"],
        risk=RiskLevel.MEDIUM,
    )
    core.plan_task(task.task_id)

    mem = core.memory.candidate(
        core.identity,
        {"lesson": "Independent evidence is preferable for important claims"},
        memory_type="lesson",
        confidence=0.85,
        utility=0.9,
        tags=["verification", "research"],
    )
    core.memory.promote(mem.memory_id, MemoryState.ACTIVE)

    e1 = Evidence(new_id("evidence"), "Example claim", "source_A", "support", confidence=0.85)
    e2 = Evidence(new_id("evidence"), "Example claim", "source_B", "support", confidence=0.90)
    core.verifier.add_evidence(e1)
    core.verifier.add_evidence(e2)
    verification = core.verifier.verify("Example claim", [e1.evidence_id, e2.evidence_id])

    evaluation = core.evaluator.evaluate(task.task_id, quality=0.9, accuracy=0.9, usefulness=0.8,
                                         efficiency=0.7, reliability=0.9)

    core.tasks.transition(task.task_id, TaskState.EXECUTING, core.identity.agent_id)
    core.tasks.transition(task.task_id, TaskState.VERIFYING, core.identity.agent_id)
    core.tasks.transition(task.task_id, TaskState.COMPLETED, core.identity.agent_id)

    return {
        "verification": asdict(verification),
        "evaluation_overall": evaluation.overall,
        "health": core.health(),
    }


if __name__ == "__main__":
    print(json.dumps(demo(), indent=2, ensure_ascii=False))
