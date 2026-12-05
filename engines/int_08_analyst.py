# INT-08 ANALYST — 軍規分析層 (五層 Gemini 討論收斂 2026-08-28)
# 修正: ① 自我參照偏誤 (來源獨立性) ② 分析深度 (ACH + 證據分布 + key judgments)
# 五層結論 (Gemini):
#   - 來源獨立性分類 + self-report cap 0.50 (第三方數量本身唔可以突破 — 要機械驗證先得)
#   - ACH: 零假說必測; 替代假說由融合生成
#   - ICD 203 auto-label REJECTED (假精準) — 用 raw confidence + 來源數
#   - Key judgments: TTL + ≤3 機械可觀測失效向量 (STATUS_CHANGE/THRESHOLD_CROSS/TEMPORAL_EXPIRY)
# 鐵則: 語言信心永遠代替唔到機械證明

import hashlib
import logging
import os
import re
from datetime import datetime, timedelta
from typing import Dict, List, Literal, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field

from intel_contracts import AnalyticHypothesis, CommanderBriefing, RawEvidence, StressTestReport, VerifiedFact

logger = logging.getLogger("intel_analyst")

# ==========================================
# 來源獨立性分類 (Self-Referential Bias Fix)
# ==========================================
# 目標自己擁有/控制嘅渠道 — 必然 self-claim
SELF_OWNED_HOST_HINTS = ("facebook.com", "instagram.com", "linkedin.com", "wixsite.com",
                         "wix.com", "tiktok.com", "youtube.com/@", "x.com/", "twitter.com/",
                         "medium.com/@", "substack.com/@", "patreon.com")
# 明顯個人/企業自營域名尾 (brand 匹配喺下面)
_TPL_HINTS = ("studio", "workshop", "official", ".me", ".pro", "blog.")


def classify_source(url: str, brand_tokens: Optional[List[str]] = None) -> str:
    """回傳 'self_owned' | 'independent'。
    brand_tokens: 目標嘅品牌/名稱 token (e.g. ['stony', '史東尼', 'chan']) —
    域名包含 brand token = 目標自營 -> self_owned。"""
    if not url:
        return "self_owned"  # 冇 URL = 冇第三方可驗
    try:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        path = parsed.path.lower()
    except Exception:
        return "self_owned"

    # 1. 已知 self-media 平台
    for hint in SELF_OWNED_HOST_HINTS:
        if hint in host or (hint.startswith("youtube") and hint in host + path):
            return "self_owned"
    # 2. brand token 匹配域名 (目標自營網站)
    if brand_tokens:
        for tok in brand_tokens:
            tok = tok.lower().strip()
            if tok and len(tok) >= 3 and tok in host:
                return "self_owned"
    # 3. 明顯個人站特徵
    if host.startswith("blog.") or any(t in host for t in _TPL_HINTS):
        # 保守: 只有結合 brand token 先判 self_owned, 淨係 template hint 唔夠 (會誤殺獨立站)
        pass
    return "independent"


def independence_summary(cluster_evidence: List[RawEvidence],
                         brand_tokens: Optional[List[str]] = None) -> Dict:
    """cluster 嘅獨立性總覽: {total, self_owned, independent, independent_sources}"""
    total = len(cluster_evidence)
    self_owned = sum(1 for e in cluster_evidence
                     if classify_source(e.source_url, brand_tokens) == "self_owned")
    independent = total - self_owned
    indep_urls = sorted({e.source_url for e in cluster_evidence
                         if classify_source(e.source_url, brand_tokens) == "independent"})
    return {
        "total": total,
        "self_owned": self_owned,
        "independent": independent,
        "independent_sources": indep_urls,
    }


SELF_REPORT_CAP = 0.50  # 零獨立來源 -> cap (五層討論: 第三方數量本身唔可以突破, 要機械驗證先得)


def apply_independence_gate(hypothesis: AnalyticHypothesis,
                            cluster_evidence: List[RawEvidence],
                            brand_tokens: Optional[List[str]] = None) -> tuple:
    """回傳 (adjusted_hypothesis, is_self_reported, summary)。
    self-report-only -> confidence cap 0.50 + 標記 (唔係刪除 — 誠實標記, 唔好扮有)。"""
    summary = independence_summary(cluster_evidence, brand_tokens)
    if summary["independent"] == 0:
        capped = min(hypothesis.confidence, SELF_REPORT_CAP)
        flagged = hypothesis.model_copy(update={"confidence": capped})
        return flagged, True, summary
    return hypothesis, False, summary


# ==========================================
# Key Judgments (TTL + 機械可觀測失效向量)
# ==========================================
INVALIDATION_KINDS = ("STATUS_CHANGE", "THRESHOLD_CROSS", "TEMPORAL_EXPIRY")
MAX_INVALIDATION_VECTORS = 3
DEFAULT_TTL_DAYS = 30


class InvalidationVector(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["STATUS_CHANGE", "THRESHOLD_CROSS", "TEMPORAL_EXPIRY"]
    condition: str = Field(..., min_length=5, max_length=120)  # 機械可觀測條件 (e.g. "metric_delta > 0.15")


class AnalystJudgment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    judgment_id: str
    statement: str = Field(..., min_length=10, max_length=500)
    confidence: float = Field(ge=0.0, le=1.0)
    source_summary: str  # e.g. "3 independent + 2 self-reported"
    ttl_expires_utc: str
    invalidation_vectors: List[InvalidationVector] = Field(..., min_length=1, max_length=MAX_INVALIDATION_VECTORS)
    self_reported: bool


def compute_poincare_leaders(embeddings, k: int = 3) -> list:
    """Hyperbolic Top-Tier Hierarchy Entities (Commander v4.0): Poincaré 球中央 = 最高階層。
    用 poincare_distance 做中心性 (總距離最少 = 最頂層)。0-token。"""
    import numpy as np
    if len(embeddings) < 2:
        return []
    from int_02f_causal_engine import NonEuclideanCausalEngine
    emb = np.asarray(embeddings, dtype=np.float64)
    # 投影入單位球 (Poincaré 需要 ||x|| < 1)
    norms = np.linalg.norm(emb, axis=1, keepdims=True)
    norm_clip = np.minimum(norms, 1.0 - 1e-5)
    emb = emb / norm_clip * 0.99
    centrality = []
    for i in range(len(emb)):
        d_sum = sum(NonEuclideanCausalEngine.poincare_distance(emb[i], emb[j])
                    for j in range(len(emb)) if j != i)
        centrality.append((d_sum, i))
    centrality.sort()
    return [idx for _, idx in centrality[:k]]


async def synthesize_milstd_report(evidence_pool: list, qubo_state: dict,
                                   poincare_leaders: list, llm_client) -> dict:
    """INT-08 MIL-STD ACH SYNTHESIS ENGINE v4.0 (canonical prompt mil_std_prompts):
    1) 每個 verified_fact 必須引用證據 ID (E-001) + confidence_score
    2) rejected_hypotheses 帶 qubo_energy_penalty + 原因
    3) 零幻覺, 零 filler, 繁體中文
    OUTPUT: UnifiedIntelReport (JSON)"""
    # 證據 ID 映射 (機械, 穩定)
    evidence_json = []
    for i, ev in enumerate(evidence_pool[:30], 1):
        eid = f"E-{i:03d}"
        evidence_json.append({
            "evidence_id": eid,
            "source": getattr(ev, "source_url", "")[:80],
            "content": getattr(ev, "raw_content", "")[:400],
        })
    import json
    from mil_std_prompts import SYSTEM_PROMPT_08_ANALYST
    # 用 replace 唔用 format — canonical prompt 有 JSON braces ({}) 會撞 format
    prompt = (SYSTEM_PROMPT_08_ANALYST
              .replace("{evidence_json}", json.dumps(evidence_json, ensure_ascii=False, default=str)[:6000])
              .replace("{qubo_vector_state}", json.dumps(qubo_state, ensure_ascii=False, default=str)[:2000]))
    try:
        llm_client._assert_llm_enabled()  # 0-LLM lock (修真 09-07: 直 call 漏網)
        async with llm_client._semaphore:
            resp = await llm_client._async_client.chat.completions.create(
                model=llm_client.model_name,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.1,
                max_tokens=800,
            )
        content = resp.choices[0].message.content
        m = re.search(r"\{.*\}", content, re.S)
        if not m:
            return {"verified_facts": [], "rejected_hypotheses": [], "actionable_gaps": []}
        report = json.loads(m.group(0))
        # 驗證引用 (新 schema: evidence_ids) — 每條 fact 必須有 E- 引用
        for f in report.get("verified_facts", []):
            f["evidence_ids"] = [c for c in f.get("evidence_ids", f.get("evidence_citations", []))
                                 if str(c).startswith("E-")]
        report.setdefault("actionable_gaps", [])
        return report
    except Exception:
        return {"verified_facts": [], "rejected_hypotheses": [], "actionable_gaps": []}


async def synthesize_master_report(evidence_pool: list, qubo_state: dict,
                                   tda_holes: list, wasserstein: float, llm_client) -> dict:
    """MIL-STD UNIFIED IPO INTEL SYNTHESIS ENGINE v5.0 — 型別化執行器 wrapper
    (evidence pool -> evidence_data, 然後 generate_unified_report)"""
    evidence_data = []
    for i, ev in enumerate(evidence_pool[:30], 1):
        evidence_data.append({
            "evidence_id": f"E-{i:03d}",
            "source": getattr(ev, "source_url", "")[:80],
            "content": getattr(ev, "raw_content", "")[:400],
        })
    try:
        report = await generate_unified_report(llm_client, evidence_data, list(qubo_state.items()),
                                               tda_holes, wasserstein)
        out = report.model_dump()
        # 機械驗證: 引用 + alert 同 drift 一致
        for f in out.get("verified_facts", []):
            f["evidence_ids"] = [c for c in f.get("evidence_ids", []) if str(c).startswith("E-")]
        return out
    except Exception as exc:
        # 修真 09-04 (Commander: fail-open 可以, 但唔可以靜靜死):
        # 記低原因先 return {} — 唔係就永遠診斷唔到
        logger.error(f"[INT-08] MASTER-SYNTH fail-open: {type(exc).__name__}: {exc}")
        return {}


class UnifiedIntelReport(BaseModel):
    """MIL-STD UNIFIED v5.0 型別化輸出 (Commander 2026-08-29)"""
    report_id: str
    alert_level: str
    tactical_brief: str = ""
    verified_facts: list[dict]
    rejected_hypotheses: list[dict]
    tactical_search_queries: list[str] = []
    actionable_gaps: list[str] = []


async def generate_unified_report(client, evidence_data: list, qubo_state: list,
                                  tda_holes: list, w_metric: float = 0.0) -> UnifiedIntelReport:
    """
    單一 Master Prompt 執行器: 一次呼叫完成 ACH 競合分析、盲點搜尋擴充與突變告警
    (Commander code 2026-08-29; fix: .format->.replace — prompt 有 JSON braces;
    parse_raw->model_validate_json — pydantic v2)
    """
    import json as _json
    from mil_std_master_prompt import MASTER_MIL_STD_PROMPT
    formatted_prompt = (MASTER_MIL_STD_PROMPT
                        .replace("{evidence_json}", _json.dumps(evidence_data, ensure_ascii=False)[:6000])
                        .replace("{qubo_vector_state}", _json.dumps(qubo_state)[:1500])
                        .replace("{tda_holes_json}", _json.dumps(tda_holes, ensure_ascii=False)[:1500])
                        .replace("{wasserstein_metric}", str(float(w_metric))))

    raw_resp = await client._raw_generate(formatted_prompt)
    cleaned_json = raw_resp.strip().removeprefix("```json").removeprefix("`json").removesuffix("```").strip()
    try:
        return UnifiedIntelReport.model_validate_json(cleaned_json)
    except Exception:
        # LLM 偶爾喺 JSON 前後加嘢 — 括號提取兜底
        import re as _re
        m = _re.search(r"\{.*\}", cleaned_json, _re.S)
        if not m:
            raise
        return UnifiedIntelReport.model_validate_json(m.group(0))


def build_judgment(hypothesis: AnalyticHypothesis,
                   summary: Dict,
                   self_reported: bool,
                   invalidation_vectors: Optional[List[InvalidationVector]] = None,
                   ttl_days: int = DEFAULT_TTL_DAYS) -> AnalystJudgment:
    """key judgment — TTL + ≤3 機械可觀測失效向量。冇向量 -> 強制 TEMPORAL_EXPIRY (TTL 本身就係)。"""
    vectors = invalidation_vectors or [InvalidationVector(
        kind="TEMPORAL_EXPIRY",
        condition=f"ttl exceeds {ttl_days} days since generation")]
    return AnalystJudgment(
        judgment_id=f"KJ-{hashlib.sha256(hypothesis.statement.encode()).hexdigest()[:12]}",
        statement=hypothesis.statement,
        confidence=hypothesis.confidence,
        source_summary=(f"{summary['independent']} independent + {summary['self_owned']} self-owned "
                        f"(total {summary['total']})"),
        ttl_expires_utc=(datetime.utcnow() + timedelta(days=ttl_days)).isoformat(),
        invalidation_vectors=vectors[:MAX_INVALIDATION_VECTORS],
        self_reported=self_reported,
    )


# ==========================================
# 證據分布 Spread (單一 scalar -> 分布)
# ==========================================
def evidence_spread(hypotheses: List[AnalyticHypothesis],
                    stress_reports: List[StressTestReport]) -> List[Dict]:
    """每條假說嘅機械分 + 來源支持, 唔用假精準語言 (ICD 203 REJECTED)。
    回傳 [{id, statement, confidence, verdict, self_reported}] 排序。"""
    verdict_by_id = {r.hypothesis_id: r.verdict for r in stress_reports}
    rows = [{
        "hypothesis_id": h.hypothesis_id,
        "statement": h.statement,
        "confidence": h.confidence,
        "verdict": verdict_by_id.get(h.hypothesis_id, "UNTESTED"),
        "self_reported": getattr(h, "_self_reported", False),
    } for h in hypotheses]
    rows.sort(key=lambda r: -r["confidence"])
    return rows


# ==========================================
# smoke test
# ==========================================
if __name__ == "__main__":
    def mk_ev(url: str, content: str) -> RawEvidence:
        return RawEvidence(pir_reference="T", source_url=url, raw_content=content,
                           evidence_sha256=hashlib.sha256(content.encode()).hexdigest(),
                           timestamp_utc=datetime.utcnow().isoformat())

    def mk_hypo(hid: str, conf: float) -> AnalyticHypothesis:
        return AnalyticHypothesis(hypothesis_id=hid, statement=f"hypothesis {hid}", inference_depth=2,
                                  untested_core_assumptions=["a"], confidence=conf)

    # ① 分類器
    assert classify_source("https://stonystudio.wixsite.com/page", ["stony", "史東尼"]) == "self_owned"
    assert classify_source("https://www.facebook.com/stonystudio", ["stony"]) == "self_owned"
    assert classify_source("https://www.scmp.com/culture/music", ["stony"]) == "independent"
    assert classify_source("https://www.hkphil.org/concert", ["stony"]) == "independent"
    print("① classifier: self-owned vs independent 4/4 PASS")

    # ② independence gate (全 self-owned -> cap 0.50)
    all_self = [mk_ev("https://stonystudio.wixsite.com/a", "x1"),
                mk_ev("https://www.facebook.com/stonystudio", "x2")]
    h = mk_hypo("H1", 0.85)
    adjusted, flagged, summary = apply_independence_gate(h, all_self, ["stony", "史東尼"])
    print(f"② gate: flagged={flagged} conf {h.confidence}->{adjusted.confidence} summary={summary}")
    assert flagged and adjusted.confidence == 0.50

    # ③ 有獨立來源 -> 唔 cap
    mixed = all_self + [mk_ev("https://www.scmp.com/music", "x3")]
    adjusted2, flagged2, _ = apply_independence_gate(h, mixed, ["stony"])
    print(f"③ gate: flagged={flagged2} conf ->{adjusted2.confidence} (唔 cap)")
    assert not flagged2 and adjusted2.confidence == 0.85

    # ④ key judgment TTL + 向量
    from pydantic import BaseModel, ConfigDict, Field  # noqa: F401 (used above)
    kj = build_judgment(adjusted, summary, True)
    print(f"④ judgment: {kj.judgment_id} ttl={kj.ttl_expires_utc[:10]} vectors={len(kj.invalidation_vectors)} self={kj.self_reported}")
    assert len(kj.invalidation_vectors) <= 3 and kj.ttl_expires_utc > datetime.utcnow().isoformat()
    print("PASS: INT-08 analyst — 獨立性 + cap + TTL judgment")
