# INTEL DEPARTMENT — Core Data Contracts (INT-08 self-heal / physical isolation layer)
# Commander design 2026-08-28. Pydantic v2. No langgraph runtime dependency (TypedDict only).
# Guards: /SYSTEM_KERNEL_INIT path prohibited · facts require SHA-256 · inference depth <= 2
#         confidence computed in code (not by LLM) · LFI > 0.70 circuit breaker auto-dissent.

import operator
from typing import Annotated, Any, Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, model_validator
from typing_extensions import TypedDict


# --- 1.5 IntelPayload — 强校验只读数据块 (Commander pattern 2026-08-28) ---

class IntelPayload(BaseModel):
    """严格不可变的数据载荷"""
    model_config = ConfigDict(frozen=True, extra='forbid')

    intelligence_id: str
    confidence_03B: float = Field(ge=0.0, le=1.0)
    multiplier_04: float
    lfi_05: float = Field(ge=0.0, le=1.0)


# --- 1.6 FactTuple5D — 5D spatio-temporal tuple (INT-02B) with STRICT UTC (Commander 2026-08-28) ---

from datetime import datetime, timezone
from pydantic import field_validator


class EntityRef(BaseModel):
    """图节点引用 (MERGE uid 唯一约束)"""
    model_config = ConfigDict(frozen=True, extra="forbid")
    uid: str
    name: str
    label: str  # 动态标签 (MILITARY_UNIT/EQUIPMENT/LOCATION/PERSON/FACILITY)


class GeoLocation(BaseModel):
    """WGS84 地理坐标"""
    model_config = ConfigDict(frozen=True, extra="forbid")
    latitude: float = Field(ge=-90.0, le=90.0)
    longitude: float = Field(ge=-180.0, le=180.0)
    altitude: float = 0.0


class AdmiraltyTag(BaseModel):
    """Admiralty 信源评级 (可靠度 A-F, 查证度 1-6)"""
    model_config = ConfigDict(frozen=True, extra="forbid")
    source_reliability: str = Field(pattern=r"^[A-F]$|^UNKNOWN$")
    info_credibility: int = Field(ge=1, le=6)


class FactTuple5D(BaseModel):
    """5D spatio-temporal tuple: (Subject, Predicate, Object, Timestamp_UTC, Geo_Coordinates).
    STRICT UTC enforcement: naive datetimes physically rejected; all timestamps normalized to UTC."""
    model_config = ConfigDict(frozen=True, extra="forbid")

    fact_hash: str = Field(..., min_length=64, max_length=64, pattern=r"^[a-fA-F0-9]{64}$")
    source: EntityRef
    target: EntityRef
    relation_type: str  # predicate whitelist (LOCATED_IN/MOVING_TO/COMMANDS/...) enforced by INT-02B doctrine
    timestamp: datetime
    location: GeoLocation
    admiralty: AdmiraltyTag

    @field_validator("timestamp")
    @classmethod
    def enforce_strict_utc(cls, v: datetime) -> datetime:
        """[优化] 强制要求并转换为 UTC 时区，防御时序逻辑错乱"""
        if v.tzinfo is None or v.tzinfo.utcoffset(v) is None:
            raise ValueError("时间戳必须包含明确的时区信息 (Timezone-Aware)")
        # 统一转为 UTC，防止跨国情报融合产生偏差
        return v.astimezone(timezone.utc)


# --- 1. RFC 6902 JSON Patch 自愈数据结构 (INT-08 专属) ---

class JSONPatchOp(BaseModel):
    """RFC 6902 严格标准的 JSON Patch 操作单元"""
    op: str = Field(..., pattern=r"^(add|remove|replace|move|copy|test)$")
    path: str = Field(..., pattern=r"^/.*$", description="必须为合法 JSON Pointer，严禁指向 /SYSTEM_KERNEL_INIT")
    value: Optional[Any] = None

    model_config = ConfigDict(frozen=True, extra="forbid")

    @model_validator(mode="after")
    def guard_forbidden_paths(self) -> "JSONPatchOp":
        # HARD GUARD (Commander 2026-08-28; test caught cosmetic-only regex 08-28):
        # pattern alone validated format, not the forbidden value. Blocklist is mechanical.
        FORBIDDEN = ("/SYSTEM_KERNEL_INIT", "/system_prompt", "/safety_boundary")
        p = self.path.upper()
        if any(f in p for f in FORBIDDEN):
            raise ValueError(f"patch path forbidden: {self.path} (kernel/safety paths are immutable)")
        return self


# --- INT-05 紅隊證偽契約 (2026-08-28) ---

class FalsificationQuery(BaseModel):
    """反向查詢生成 — LLM 唯一職責: 出證偽關鍵字 (唔准佢出結論)"""
    model_config = ConfigDict(frozen=True, extra="forbid")
    hypothesis_id: str
    inverse_queries: List[str] = Field(
        ..., min_length=3, max_length=3,
        description="針對原假設的反向/零假設關鍵字，如：'公司X 盈利'、'公司X 獲投資'")


class StressTestReport(BaseModel):
    """紅隊報告 — 扣分由 code 物理執行, 唔係 LLM 講"""
    model_config = ConfigDict(frozen=True, extra="forbid")
    hypothesis_id: str
    original_confidence: float
    adjusted_confidence: float
    verdict: Literal["CONFIRMED", "WEAKENED", "DEBUNKED", "UNTESTED"]
    counter_evidence_hashes: List[str]
    attack_summary: str
    timestamp_utc: str


# --- 2. 物理隔离数据契约 (绝对不可变模式) ---

class RawEvidence(BaseModel):
    """採集層中繼契約 (INT-00A 專用): 純原石, 零評估 — 真偽/評級由 INT-03/05 處理"""
    model_config = ConfigDict(frozen=True, extra="forbid")
    pir_reference: str
    source_url: str
    raw_content: str  # 抓取到的純文字內容
    evidence_sha256: str = Field(
        ...,
        min_length=64,
        max_length=64,
        pattern=r"^[a-fA-F0-9]{64}$",
        description="sha256(raw_content) — 冇 hash 物理拒收"
    )
    timestamp_utc: str  # datetime.utcnow().isoformat()


class VerifiedFact(BaseModel):
    """事实层：带密码学签名与 Admiralty 强校验"""
    fact_id: str
    content: str
    evidence_sha256: str = Field(
        ...,
        min_length=64,
        max_length=64,
        pattern=r"^[a-fA-F0-9]{64}$",
        description="INT-00B/02 签发的 SHA-256 哈希，无哈希物理拒收"
    )
    admiralty_score: str = Field(
        ...,
        pattern=r"^[A-F][1-6]$",
        description="Admiralty 评估代码（可靠度 A-F，真实度 1-6）"
    )
    timestamp_utc: str
    indicator_type: Literal["LEADING", "LAGGING"] = "LAGGING"  # INT-07 雙軌分離依據 (2026-08-28)

    model_config = ConfigDict(frozen=True, extra="forbid")


class AnalyticHypothesis(BaseModel):
    """推论层：深度强约束与底层假设裸露 + 信心 (INT-07 公式輸入)"""
    hypothesis_id: str
    statement: str
    untested_core_assumptions: List[str] = Field(..., min_length=1)
    inference_depth: int = Field(..., ge=1, le=2, description="推论深度强行约束 <= 2")
    confidence: float = Field(..., ge=0.0, le=1.0, description="初始信心 (0-1)")
    falsifiable_observable: Optional[str] = Field(default=None, max_length=300,
                                                 description="I&W: 具體外部可觀測條件 (Standing Intel)")
    observable_window_days: int = Field(default=30, ge=1, le=365, description="觀察時間窗 (天)")

    model_config = ConfigDict(frozen=True, extra="forbid")


# --- 3. INT-07 门禁裁决器（带精度收敛与熔断） ---

class INT07GatekeeperOutput(BaseModel):
    """门禁裁决：自动数学收敛与虚假共识物理拦截"""
    confidence_03b: float = Field(..., ge=0.0, le=1.0)
    multiplier_04: float = Field(..., ge=0.0, le=1.0)
    lfi_05: float = Field(..., ge=0.0, le=1.0, description="INT-05 逻辑脆弱度")
    confidence_final: float = Field(0.0, ge=0.0, le=1.0)
    analytic_dissent_warning: Optional[str] = Field(None)

    model_config = ConfigDict(frozen=True, extra="forbid")

    @model_validator(mode="after")
    def validate_and_compute_gatekeeper(self) -> "INT07GatekeeperOutput":
        # 严格公式：Confidence_final = Confidence_03B * Multiplier_04 * (1 - LFI_05)
        calculated = self.confidence_03b * self.multiplier_04 * (1.0 - self.lfi_05)
        object.__setattr__(self, "confidence_final", round(calculated, 4))

        # 高脆弱度熔断逻辑
        if self.lfi_05 > 0.70 and not self.analytic_dissent_warning:
            object.__setattr__(
                self,
                "analytic_dissent_warning",
                f"[CRITICAL_LFI_ALERT] LFI={self.lfi_05:.2f} (>0.70)，触发死前剖析（Pre-Mortem）警报，"
                f"单点假设脆弱度极高，强制拦截共识并下发人机签署卡片。"
            )
        return self


# --- 4. LangGraph 多路并发安全状态机 ---

class GraphState(TypedDict):
    session_id: str
    raw_payload: str

    # 状态累加器：允许 INT-03A/04/05 多节点并发并行写入，自动 append 避免竞争覆盖
    verified_facts: Annotated[List[Dict[str, Any]], operator.add]
    analytic_hypotheses: Annotated[List[Dict[str, Any]], operator.add]

    # 双速率迟滞 Teach-Back 控制位
    fast_loop_prefix: str
    hysteresis_drift_counter: int  # 结构性偏差计数（连续 3 次触发 Slow-Loop）

    # INT-08 自愈补丁队列
    pending_patch_queue: Annotated[List[Dict[str, Any]], operator.add]

    # 核心裁决与路由指标
    lfi_score: float
    high_deception_flag: bool
    final_assessment: Optional[Dict[str, Any]]
    human_approved: bool  # HITL 参谋批准标志 (fail-closed gate check)
    payload: Optional[IntelPayload]  # 强校验只读数据块 (Commander pattern)
    effective_threshold: float  # config-driven circuit-breaker threshold (int07 -> route)


# --- INT-07 最終簡報 (放檔尾 — 引用嘅 class 已全定義) ---

class CommanderBriefing(BaseModel):
    """INT-07 最終簡報 — 00A->03->05->07 閉環輸出"""
    model_config = ConfigDict(frozen=True, extra="forbid")
    pir_reference: str
    leading_indicators: List[VerifiedFact]      # 領先指標 (社群/前線)
    lagging_indicators: List[VerifiedFact]      # 落後指標 (官方/新聞)
    surviving_hypotheses: List[AnalyticHypothesis]  # 經受住紅隊攻擊的假說
    purged_hypotheses_count: int                # 被 INT-05 證偽清除嘅數量
    evidence_chain_hash: str                    # 全鏈條雜湊簽章
    generated_at_utc: str
    # INT-08 軍規分析層 (五層 Gemini 討論 2026-08-28):
    evidence_spread: List[Dict[str, Any]] = Field(default_factory=list)  # 機械分分布 (唔用假精準語言)
    key_judgments: List[Dict[str, Any]] = Field(default_factory=list)    # TTL + 失效向量
    # INT-02B 拓撲層 (Commander MILSTDPipelineEngine 2026-08-29):
    coverage_blind_spots: List[Dict[str, Any]] = Field(default_factory=list)  # 證據空間拓撲盲點
    # INT-08 v4.0 MIL-STD 合成 (Commander 2026-08-29):
    milstd_synthesis: Dict[str, Any] = Field(default_factory=dict)  # verified_facts (E-引用) + rejected_hypotheses
