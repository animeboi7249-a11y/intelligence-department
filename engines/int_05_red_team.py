# INT-05 RED TEAM — 反向證偽引擎 (Counter-Intelligence Engine) (Commander 2026-08-28)
# 徹底禁止「LLM 諗邏輯漏洞」嘅假紅隊 (Creative Writing)。INT-05 必須:
#   1. 生成反向關鍵字 (LLM 唯一職責 — JSON mode, 唔准出結論)
#   2. 強制觸發 INT-00A 二次採集 (物理證據, 唔係嘴)
#   3. 確定性扣分 (code 計, LLM 呃唔到):
#       0 反證                  -> UNTESTED, 維持原分
#       1-2 高衝突度反證        -> WEAKENED, adjusted = original * 0.5
#       >=3 獨立高可靠域反證    -> DEBUNKED, adjusted = 0.0, hash 鎖定
# MILSPEC 物理聯鎖: 冇經過 INT-00A 採集 -> RedTeamRuleViolation (報告無效)
# 審計: 每次觸發+扣分 -> tactical_audit.db red_team_attacks 表

import asyncio
import hashlib
import logging
import os
import re
import sqlite3
from datetime import datetime
from typing import Callable, List, Optional, Set
from urllib.parse import urlparse

from intel_contracts import AnalyticHypothesis, FalsificationQuery, RawEvidence, StressTestReport
from int_03_fusion_engine import cosine_similarity, embed_texts

logger = logging.getLogger("intel_redteam")

CONFLICT_THRESHOLD = 0.70   # 語義衝突度閾值 (Commander 指定)
SUPPORT_THRESHOLD = 0.70    # 支持驗證閾值 (Gemini: NLI entailment 嘅 cosine 近似)
WEAKEN_MULTIPLIER = 0.5     # 1-2 反證 -> 半價
CONFIRM_MULTIPLIER = 1.05   # Gemini 修正: 溫和升分 (唔好 1.1 咁進取)
CONFIRM_CAP = 0.90          # 升分上限 (唔好 0.95 近乎確定)
_AUDIT_DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "tactical_audit.db")

# Canary 基線 query (Gemini 修正): 固定、必中嘅健康檢查 — 探針壞咗即時見
CANARY_QUERY = "OpenAI artificial intelligence news 2026"


async def _default_canary(query: str) -> str:
    """預設 canary: 直接用 hunter 嘅 search_internet (一次 DDGS, 平)"""
    from int_00a_autonomous_hunter import search_internet
    return await search_internet(query)

# 高可靠度域啟發式 (官方/學術 — DEBUNKED 要求)
HIGH_RELIABILITY_TLDS = {"gov", "mil", "edu", "int"}
HIGH_RELIABILITY_HOST_HINTS = ("official", "ministry", "state", "gov", "reuters", "bloomberg",
                               "federal", "parliament", "president")
# Gemini 修正: 排除 opinion/editorial 子路徑 (reuters 一篇 opinion 唔可以當高可靠)
_EXCLUDED_PATH_HINTS = ("/opinion/", "/editorial/", "/opinions/", "/comment/")


def _is_high_reliability_url(url: str) -> bool:
    """域高可靠 + 排除 opinion/editorial 子路徑"""
    try:
        from urllib.parse import urlparse
        parsed = urlparse(url)
        domain = parsed.netloc.lower()
        path = parsed.path.lower()
    except Exception:
        return False
    if any(h in path for h in _EXCLUDED_PATH_HINTS):
        return False
    tld = domain.rsplit(".", 1)[-1] if "." in domain else ""
    return (tld in HIGH_RELIABILITY_TLDS
            or any(h in domain for h in HIGH_RELIABILITY_HOST_HINTS))


class RedTeamRuleViolation(Exception):
    """物理聯鎖: 報告冇經過 INT-00A 反向採集 -> 無效"""


# ==========================================
# 審計 (red_team_attacks 表)
# ==========================================
def _audit_attack(report: StressTestReport, queries: List[str]):
    conn = sqlite3.connect(_AUDIT_DB)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS red_team_attacks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            hypothesis_id TEXT,
            inverse_queries TEXT,
            verdict TEXT,
            original_confidence REAL,
            adjusted_confidence REAL,
            counter_hashes TEXT,
            timestamp_utc TEXT
        )
    """)
    conn.execute(
        "INSERT INTO red_team_attacks (hypothesis_id, inverse_queries, verdict, original_confidence, "
        "adjusted_confidence, counter_hashes, timestamp_utc) VALUES (?,?,?,?,?,?,?)",
        (report.hypothesis_id, ";".join(queries), report.verdict,
         report.original_confidence, report.adjusted_confidence,
         ",".join(report.counter_evidence_hashes), report.timestamp_utc))
    conn.commit()
    conn.close()


def _audit_attack_probe_skip(hypothesis_id: str, refutation_count: int):
    """corpus 反證預檢命中 — audit 記低 (冇行 live 逆探針)"""
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "audit.log"),
              "a", encoding="utf-8") as f:
        f.write(f"{datetime.utcnow().isoformat()} | CORPUS_REFUTATION | {hypothesis_id} "
                f"| refutations={refutation_count} | live_probe=SKIPPED\n")


# ==========================================
# 階段一: 反向查詢生成 (LLM 唯一職責)
# ==========================================
async def _generate_inverse_queries(hypothesis: AnalyticHypothesis,
                                    llm_decide=None) -> FalsificationQuery:
    """LLM JSON mode: 由假設生成 3 條證偽搜尋字串。llm_decide 可注入 (測試)。"""
    if llm_decide is not None:
        out = llm_decide(hypothesis.statement)
        if asyncio.iscoroutine(out):
            out = await out
        return out

    import instructor
    from openai import AsyncOpenAI
    key = None
    here = os.path.dirname(os.path.abspath(__file__))
    for path in [os.path.join(here, ".env"),
                 os.path.join(here, "..", "..", "profiles", "intel", ".env")]:
        if os.path.exists(path):
            m = re.search(r"^DEEPSEEK_API_KEY=(\S+)$", open(path, encoding="utf-8").read(), re.M)
            if m:
                key = m.group(1).strip()
                break
    client = instructor.from_openai(
        AsyncOpenAI(api_key=key, base_url="https://api.deepseek.com"),
        mode=instructor.Mode.TOOLS_STRICT)
    return await client.chat.completions.create(
        model="deepseek-chat",
        response_model=FalsificationQuery,
        temperature=0.3,
        messages=[
            {"role": "system", "content": (
                "你是 INT-05 紅隊反向查詢生成器。你的唯一任務: 為以下假設生成 3 條證偽搜尋字串。\n"
                "規則: ① 每條都針對假設嘅反面/零假設 (e.g. 假設「高層離職危機」-> 「高層 留任」「獲續約」「延攬」)\n"
                "② 唔准輸出任何結論、評價或邏輯分析 — 淨係搜尋字串。")},
            {"role": "user", "content": hypothesis.statement},
        ],
    )


# ==========================================
# 階段二: 發動實體反向探針 (INT-00A 二次採集)
# ==========================================
async def _collect_inverse_evidence(queries: List[str], collector) -> List[RawEvidence]:
    """將反向關鍵字包裝為 PIR, 非同步觸發 INT-00A 採集。
    collector: async (pir: str) -> List[RawEvidence] — 預設用 AutonomousHunter (真獵犬),
    亦可傳 SensorMatrix adapter (固定 API)。
    v3.2 (2026-08-29): 內容哈希去重 — 重複證據 = 覆蓋空間假填充 (拓撲洞)"""
    all_evidence: List[RawEvidence] = []
    seen_hashes: set = set()
    for q in queries:
        try:
            evs = await collector(q)
            for ev in (evs or []):
                h = getattr(ev, "evidence_sha256", None) or \
                    hashlib.sha256(str(getattr(ev, "raw_content", "")).encode()).hexdigest()
                if h in seen_hashes:
                    continue
                seen_hashes.add(h)
                all_evidence.append(ev)
        except Exception as e:
            logger.warning(f"[INT-05] 反向探針 '{q}' 失敗: {e}")
    return all_evidence


def _unique_domains(evidence: List[RawEvidence]) -> Set[str]:
    return {urlparse(e.source_url).netloc.lower() for e in evidence if e.source_url}


def _is_high_reliability(domain: str) -> bool:
    """舊版 (domain only) — 保留向後兼容; 新 code 用 _is_high_reliability_url"""
    tld = domain.rsplit(".", 1)[-1] if "." in domain else ""
    return (tld in HIGH_RELIABILITY_TLDS
            or any(h in domain for h in HIGH_RELIABILITY_HOST_HINTS))


def _support_similarity(hypothesis: AnalyticHypothesis, forward: List[RawEvidence]) -> List[RawEvidence]:
    """支持驗證 — Cascade (Gemini 設計 2026-08-28):
    Stage-1: cosine recall filter (>0.40 先值得過 NLI — 平, ms 級)
    Stage-2: mDeBERTa multilingual NLI entailment >= 0.75 (精驗證)
    NLI 死 (load 失敗/exception) -> 自動 fallback cosine >= 0.70 (舊閘)
    中文/英文都 support (mDeBERTa-v3-base-mnli-xnli 多語言)"""
    from int_03_fusion_engine import cosine_similarity, embed_texts
    if not forward:
        return []
    texts = [hypothesis.statement] + [e.raw_content[:500] for e in forward]
    vectors = embed_texts(texts)
    hypo_vec = vectors[0]
    sims = [cosine_similarity(hypo_vec, v) for v in vectors[1:]]

    # Stage-1: recall filter
    candidates = [(e, s) for e, s in zip(forward, sims) if s > COSINE_RECALL_THRESHOLD]
    if not candidates:
        return []
    try:
        # Stage-2: NLI entailment
        return [e for e, _ in candidates
                if _nli_entailment_prob(e.raw_content, hypothesis.statement) >= NLI_THRESHOLD]
    except Exception as exc:
        logger.warning(f"[INT-05] NLI 模型不可用 ({str(exc)[:60]}) — fallback cosine>=0.70")
        return [e for e, s in zip(forward, sims) if s > SUPPORT_THRESHOLD]


# ==========================================
# NLI Entailment (Gemini 設計 — mDeBERTa multilingual, lazy singleton)
# ==========================================
NLI_MODEL_NAME = "MoritzLaurer/mDeBERTa-v3-base-mnli-xnli"
NLI_THRESHOLD = 0.75          # entailment 機率閾值 (Gemini 建議)
COSINE_RECALL_THRESHOLD = 0.40  # Stage-1 recall filter (平, 先行)
_NLI_MODEL = None


def _nli_model():
    global _NLI_MODEL
    if _NLI_MODEL is None:
        try:
            # Commander v3.1: OptimizedLocalNLI (optimum ORTModel + CUDA) 優先
            from int_05_nli_onnx import OptimizedLocalNLI
            _NLI_MODEL = OptimizedLocalNLI()
            logger.info(f"[INT-05] NLI backend: OptimizedLocalNLI ({_NLI_MODEL._provider})")
            return _NLI_MODEL
        except Exception as e:
            logger.warning(f"[INT-05] OptimizedLocalNLI 不可用 ({str(e)[:60]})")
        try:
            from int_05_nli_onnx import get_nli_backend
            _backend, session = get_nli_backend()
            if session is not None:
                logger.info(f"[INT-05] NLI backend: {_backend} (ONNX 離線)")
                _NLI_MODEL = session
                return _NLI_MODEL
        except Exception as e:
            logger.warning(f"[INT-05] ONNX NLI 不可用: {e}")
        from sentence_transformers import CrossEncoder
        logger.info(f"[INT-05] 載入 NLI model: {NLI_MODEL_NAME} (首次下載 ~560MB)")
        _NLI_MODEL = CrossEncoder(NLI_MODEL_NAME, max_length=512, device="cpu")
    return _NLI_MODEL


def _nli_entailment_prob(evidence: str, hypothesis: str) -> float:
    """(premise=evidence, hypothesis) -> entailment 機率 (softmax over logits, index 0)
    CJK 截斷 (Gemini): evidence 350 chars + hypothesis 100 chars, max_length=512"""
    import numpy as np
    model = _nli_model()
    logits = model.predict([(evidence[:350], hypothesis[:100])])[0]
    exp = np.exp(logits - np.max(logits))
    probs = exp / exp.sum()
    return float(probs[0])


def _nli_contradiction_prob(evidence: str, hypothesis: str) -> float:
    """NLI contradiction 機率 (index 2) — corpus 反證預檢用 (Gemini 教訓 2026-08-28)"""
    import numpy as np
    model = _nli_model()
    logits = model.predict([(evidence[:350], hypothesis[:100])])[0]
    exp = np.exp(logits - np.max(logits))
    probs = exp / exp.sum()
    return float(probs[2])


NLI_CONTRADICTION_THRESHOLD = 0.75  # corpus 反證閾值


def _corpus_refutations(hypothesis: AnalyticHypothesis,
                        corpus: Optional[List[RawEvidence]]) -> List[RawEvidence]:
    """Gemini 最高槓桿教訓: 階段 1 已抓嘅頁面入面好多時已經有反證 —
    NLI contradiction 直接喺 corpus 搵, 唔使行 live 逆探針 (慳 3× hunter 全深度)"""
    if not corpus:
        return []
    from int_03_fusion_engine import cosine_similarity, embed_texts
    texts = [hypothesis.statement] + [e.raw_content[:500] for e in corpus]
    vectors = embed_texts(texts)
    hypo_vec = vectors[0]
    refutations = []
    for e, v in zip(corpus, vectors[1:]):
        # 要 topically 相關 (cosine > 0.40) + NLI contradiction -> 真反證
        if cosine_similarity(hypo_vec, v) <= COSINE_RECALL_THRESHOLD:
            continue
        try:
            if _nli_contradiction_prob(e.raw_content, hypothesis.statement) >= NLI_CONTRADICTION_THRESHOLD:
                refutations.append(e)
        except Exception:
            continue  # NLI 唔可用 -> 唔喺 corpus 判定, 行返 live probe
    return refutations


# ==========================================
# 階段三: 確定性扣分引擎 (code 物理執行)
# ==========================================
def _penalty_engine(hypothesis: AnalyticHypothesis,
                    counter_evidence: List[RawEvidence],
                    forward_evidence: Optional[List[RawEvidence]] = None,
                    probe_healthy: bool = True,
                    preverified_refutations: Optional[List[RawEvidence]] = None) -> tuple:
    """語義衝突比對 + 硬規則扣分 + 確認升分。
    forward_evidence: 產生該假說嘅正向證據 (INT-03 cluster)。
    probe_healthy: canary 探針健康訊號 (Gemini 修正 — 探針壞咗唔准 CONFIRMED)。
    preverified_refutations: corpus 預檢已 NLI 驗證嘅反證 (bypass cosine gate — 2026-08-28)。
    回傳 (adjusted, verdict, hashes, summary)。"""
    original = hypothesis.confidence
    preverified = preverified_refutations or []

    if not counter_evidence:
        # ---- CONFIRMED 全條件 (Gemini-aligned 2026-08-28) ----
        # ① canary 探針健康 ② 0 反證 ③ ≥3 高可靠域 (排除 opinion/editorial)
        # ④ ≥2 條正向證據 support similarity > 0.70
        fwd = forward_evidence or []
        fwd_domains = _unique_domains(fwd)
        fwd_high_rel = {urlparse(e.source_url).netloc.lower() for e in fwd
                        if e.source_url and _is_high_reliability_url(e.source_url)}
        supporting = _support_similarity(hypothesis, fwd) if fwd else []

        if (probe_healthy
                and len(fwd_domains) >= 3 and len(fwd_high_rel) >= 3
                and len(supporting) >= 2):
            elevated = round(min(original * CONFIRM_MULTIPLIER, CONFIRM_CAP), 4)
            return (elevated, "CONFIRMED",
                    [],
                    f"canary通過 + 0反證 + {len(fwd_high_rel)}高可靠域(排除opinion) + {len(supporting)}條支持證據 — 驗證, {original}->{elevated}")

        # 零結果防護 (Master Spec): UNTESTED 上限鎖定 0.50 — 禁止因搜尋失敗而提升置信度
        capped = min(original, 0.50)
        reasons = []
        if not probe_healthy:
            reasons.append("canary探針異常")
        if len(fwd_domains) < 3 or len(fwd_high_rel) < 3:
            reasons.append(f"正向域不足 ({len(fwd_domains)}域/{len(fwd_high_rel)}高可靠)")
        if len(supporting) < 2:
            reasons.append(f"支持證據不足 ({len(supporting)}/2)")
        return (capped, "UNTESTED", [],
                f"反向探針 0 命中 — UNTESTED, cap {capped} ({'; '.join(reasons)})")

    # 語義衝突度: 反證內容 vs 假設陳述 (跨語言向量)
    # preverified (NLI 已驗證) 直接入 conflicts — bypass cosine gate (Gemini 教訓 2026-08-28)
    texts = [hypothesis.statement] + [e.raw_content[:500] for e in counter_evidence]
    vectors = embed_texts(texts)
    hypo_vec = vectors[0]
    conflicts = list(preverified)
    for e, v in zip(counter_evidence, vectors[1:]):
        if e in preverified:
            continue
        if cosine_similarity(hypo_vec, v) > CONFLICT_THRESHOLD:
            conflicts.append(e)

    if not conflicts:
        return (original, "UNTESTED",
                [e.evidence_sha256 for e in counter_evidence],
                f"搵到 {len(counter_evidence)} 條相關但低衝突度內容 (<{CONFLICT_THRESHOLD}) — 未能構成直接反證")

    conflict_domains = _unique_domains(conflicts)
    high_rel_domains = {d for d in conflict_domains if _is_high_reliability(d)}

    if len(conflict_domains) >= 3 and len(high_rel_domains) >= 3:
        return (0.0, "DEBUNKED",
                [e.evidence_sha256 for e in conflicts],
                f">=3 個獨立高可靠域直接反證 ({', '.join(sorted(high_rel_domains)[:3])}) — 假設物理推倒")

    if 1 <= len(conflict_domains) <= 2:
        return (round(original * WEAKEN_MULTIPLIER, 4), "WEAKENED",
                [e.evidence_sha256 for e in conflicts],
                f"{len(conflict_domains)} 個獨立域反證, 語義衝突 >{CONFLICT_THRESHOLD} — 置信度 ×{WEAKEN_MULTIPLIER}")

    return (original, "UNTESTED",
            [e.evidence_sha256 for e in conflicts],
            f"多域但未達 3 個獨立高可靠域 — 未能確定性扣分")


# ==========================================
# 主入口 (含物理聯鎖)
# ==========================================
async def stress_test_hypothesis(hypothesis: AnalyticHypothesis,
                                 collector: Optional[Callable] = None,
                                 llm_decide=None,
                                 forward_evidence: Optional[List[RawEvidence]] = None,
                                 canary_check: Optional[Callable] = None,
                                 corpus: Optional[List[RawEvidence]] = None,
                                 collection_required: bool = True) -> StressTestReport:
    """INT-05 全流程: 反向查詢 -> 實體採集 -> 確定性扣分。
    collector: async (pir)->List[RawEvidence]; None = AutonomousHunter (真獵犬)。
    forward_evidence: 產生該假說嘅正向證據 — CONFIRMED 判定。
    canary_check: async (query)->str 探針健康檢查 (Gemini 修正 — 預設 hunter.search_internet,
                  基線 query 返活資料先算探針 healthy; 壞咗 -> 唔准 CONFIRMED)。
    corpus: 階段 1 已抓嘅原始證據 (Gemini 教訓 — NLI contradiction 喺 corpus 預檢反證,
            有反證就唔使行 live 逆探針, 慳 3× hunter 全深度)。
    collection_required=True: 採集層完全冇行到 -> RedTeamRuleViolation (物理聯鎖)。"""
    from int_00a_autonomous_hunter import run_hunter_agent

    collector = collector or run_hunter_agent

    # ---- 階段 0: Canary 探針健康檢查 (Gemini 修正 2026-08-28) ----
    canary_check = canary_check or _default_canary
    probe_healthy = True
    try:
        canary_out = await canary_check(CANARY_QUERY)
        if not canary_out or "搜尋無結果" in str(canary_out) or "搜尋失敗" in str(canary_out):
            probe_healthy = False
            logger.warning("[INT-05] canary 探針異常 — 唔准 CONFIRMED")
    except Exception as e:
        probe_healthy = False
        logger.warning(f"[INT-05] canary 探針異常: {e}")

    # ---- 階段 0.5: Corpus 反證預檢 (Gemini 教訓 — 最高槓桿 latency fix) ----
    corpus_refutations: List[RawEvidence] = []
    if corpus:
        corpus_refutations = _corpus_refutations(hypothesis, corpus)
        if corpus_refutations:
            logger.info("[INT-05] corpus 預檢搵到 %d 條反證 — 唔行 live 逆探針 (慳 3× hunter)",
                        len(corpus_refutations))
            _audit_attack_probe_skip(hypothesis.hypothesis_id, len(corpus_refutations))

    # ---- 階段一 ----
    fq: FalsificationQuery = await _generate_inverse_queries(hypothesis, llm_decide)
    if not fq.inverse_queries:
        raise RedTeamRuleViolation("反向查詢生成失敗 — 報告無效")

    # ---- 階段二 (物理聯鎖核心: 必須真係行咗採集; latency fix: 並行 + iterations cap) ----
    # corpus 預檢有反證 -> 唔行 live 逆探針 (Gemini 教訓: 慳 3× hunter 全深度)
    collected_any = bool(corpus_refutations)
    counter_evidence: List[RawEvidence] = list(corpus_refutations)

    if not corpus_refutations:
        # 逆探針唔使全深度 (6 iter) — 3 iter 夠 search+read; 3 條 query 並行 (Latency fix 2026-08-28)
        if collector is run_hunter_agent:
            from functools import partial
            from int_00a_autonomous_hunter import run_hunter_agent as _rh
            probe_collector = partial(_rh, max_iterations=3)
        else:
            probe_collector = collector

        outcomes = await asyncio.gather(
            *(probe_collector(q) for q in fq.inverse_queries),
            return_exceptions=True)
        for q, outcome in zip(fq.inverse_queries, outcomes):
            if isinstance(outcome, Exception):
                logger.warning(f"[INT-05] 探針 '{q}' 異常: {type(outcome).__name__}: {str(outcome)[:80]}")
                continue
            collected_any = True  # collector 有回應 = 採集層有運行
            counter_evidence.extend(outcome or [])

    if collection_required and not collected_any:
        raise RedTeamRuleViolation(
            "INT-00A 採集層完全冇運行 (全部探針斷路/失敗) — 紅隊報告唔可以空口出")

    # ---- 階段三 ----
    adjusted, verdict, hashes, summary = _penalty_engine(
        hypothesis, counter_evidence,
        forward_evidence=forward_evidence, probe_healthy=probe_healthy,
        preverified_refutations=corpus_refutations)

    report = StressTestReport(
        hypothesis_id=hypothesis.hypothesis_id,
        original_confidence=hypothesis.confidence,
        adjusted_confidence=adjusted,
        verdict=verdict,
        counter_evidence_hashes=hashes,
        attack_summary=summary,
        timestamp_utc=datetime.utcnow().isoformat(),
    )
    _audit_attack(report, fq.inverse_queries)
    return report


# ==========================================
# smoke test (全 DI — deterministic, 唔燒 token)
# ==========================================
if __name__ == "__main__":
    async def main():
        from intel_contracts import FalsificationQuery

        def mk_hypo(conf: float = 0.85) -> AnalyticHypothesis:
            return AnalyticHypothesis(
                hypothesis_id="H-05T", statement="A 公司高層大規模離職, 暗示財務危機",
                untested_core_assumptions=["離職即危機"], inference_depth=2, confidence=conf)

        def mk_evidence(url: str, content: str) -> RawEvidence:
            import hashlib
            return RawEvidence(
                pir_reference="INV", source_url=url, raw_content=content,
                evidence_sha256=hashlib.sha256(content.encode()).hexdigest(),
                timestamp_utc=datetime.utcnow().isoformat())

        def stub_queries(statement):
            return FalsificationQuery(hypothesis_id="H-05T",
                                      inverse_queries=["A公司 高層 留任", "A公司 獲投資", "A公司 官方 澄清"])

        # 場景 1: 0 反證 -> UNTESTED, 上限鎖 0.50 (0.85 -> 0.50)
        async def collector_empty(q):
            return []
        r1 = await stress_test_hypothesis(mk_hypo(), collector=collector_empty, llm_decide=stub_queries)
        print(f"S1: {r1.verdict} | conf {r1.original_confidence}->{r1.adjusted_confidence}")
        assert r1.verdict == "UNTESTED" and r1.adjusted_confidence == 0.50

        # 場景 2: 2 個獨立域高衝突 -> WEAKENED ×0.5
        async def collector_weak(q):
            return [mk_evidence("https://news-a.com/r", "A 公司高層大規模離職, 暗示財務危機 (官方否認)"),
                    mk_evidence("https://news-b.com/r", "A 公司高層大規模離職, 暗示財務危機 (董事會駁斥)")]
        r2 = await stress_test_hypothesis(mk_hypo(0.80), collector=collector_weak, llm_decide=stub_queries)
        print(f"S2: {r2.verdict} | conf {r2.original_confidence}->{r2.adjusted_confidence}")
        assert r2.verdict == "WEAKENED" and r2.adjusted_confidence == round(0.80 * 0.5, 4)

        # 場景 3: 3 個獨立高可靠域 -> DEBUNKED 0.0
        async def collector_debunk(q):
            return [mk_evidence("https://www.sec.gov/r", "A 公司高層大規模離職, 暗示財務危機 (官方聲明否認)"),
                    mk_evidence("https://www.bloomberg.com/r", "A 公司高層大規模離職, 暗示財務危機 (財報反證)"),
                    mk_evidence("https://www.whitehouse.gov/r", "A 公司高層大規模離職, 暗示財務危機 (政府澄清)")]
        r3 = await stress_test_hypothesis(mk_hypo(0.85), collector=collector_debunk, llm_decide=stub_queries)
        print(f"S3: {r3.verdict} | conf {r3.original_confidence}->{r3.adjusted_confidence} | hashes={len(r3.counter_evidence_hashes)}")
        assert r3.verdict == "DEBUNKED" and r3.adjusted_confidence == 0.0

        # 場景 4: 採集層完全冇運行 -> RedTeamRuleViolation (物理聯鎖)
        async def collector_down(q):
            raise ConnectionError("sensor offline")
        try:
            await stress_test_hypothesis(mk_hypo(), collector=collector_down, llm_decide=stub_queries)
            print("S4: FAIL — 應該 violation")
        except RedTeamRuleViolation as e:
            print(f"S4: PASS — {str(e)[:50]}")

        # 場景 5: 0 反證 + 強正向 (≥3 高可靠域 + ≥2 支持證據) + canary healthy -> CONFIRMED
        async def collector_none(q):
            return []  # 反向搵唔到嘢
        async def canary_ok(q):
            return "[1] OpenAI ... https://openai.com"  # 探針健康
        strong_forward = [mk_evidence("https://www.sec.gov/r", "A公司高層大規模離職, 暗示財務危機 (申報)"),
                          mk_evidence("https://www.reuters.com/r", "A公司高層大規模離職, 暗示財務危機 (報導)"),
                          mk_evidence("https://www.whitehouse.gov/r", "A公司高層大規模離職, 暗示財務危機 (文件)")]
        r5 = await stress_test_hypothesis(mk_hypo(0.80), collector=collector_none,
                                          llm_decide=stub_queries, forward_evidence=strong_forward,
                                          canary_check=canary_ok)
        print(f"S5: {r5.verdict} | conf {r5.original_confidence}->{r5.adjusted_confidence} (expect CONFIRMED, 0.80->0.84)")
        assert r5.verdict == "CONFIRMED" and r5.adjusted_confidence == round(0.80 * 1.05, 4)

        # 場景 6: 0 反證 + 弱正向 -> UNTESTED 照 cap 0.50 (防遊戲化)
        weak_forward = [mk_evidence("https://blog.example.com/r", "單一低可靠來源")]
        r6 = await stress_test_hypothesis(mk_hypo(0.90), collector=collector_none,
                                          llm_decide=stub_queries, forward_evidence=weak_forward,
                                          canary_check=canary_ok)
        print(f"S6: {r6.verdict} | conf {r6.original_confidence}->{r6.adjusted_confidence} (expect UNTESTED, cap 0.50)")
        assert r6.verdict == "UNTESTED" and r6.adjusted_confidence == 0.50

        # 場景 7: 0 反證 + 強正向但 canary 壞 -> UNTESTED (唔准 CONFIRMED)
        async def canary_broken(q):
            return "搜尋失敗: connection reset"  # 探針壞咗
        r7 = await stress_test_hypothesis(mk_hypo(0.80), collector=collector_none,
                                          llm_decide=stub_queries, forward_evidence=strong_forward,
                                          canary_check=canary_broken)
        print(f"S7: {r7.verdict} | conf {r7.original_confidence}->{r7.adjusted_confidence} (expect UNTESTED — canary 壞)")
        assert r7.verdict == "UNTESTED" and r7.adjusted_confidence == 0.50

        # 場景 8: 0 反證 + 強正向 + 支持證據唔夠 (內容唔相關) -> UNTESTED
        unsupported_forward = [mk_evidence("https://www.sec.gov/r", "今日天氣晴朗"),
                               mk_evidence("https://www.reuters.com/r", "股市開盤上漲"),
                               mk_evidence("https://www.whitehouse.gov/r", "總統發表講話")]
        r8 = await stress_test_hypothesis(mk_hypo(0.80), collector=collector_none,
                                          llm_decide=stub_queries, forward_evidence=unsupported_forward,
                                          canary_check=canary_ok)
        print(f"S8: {r8.verdict} (expect UNTESTED — 支持證據不足)")
        assert r8.verdict == "UNTESTED"

        # 場景 9: corpus 預檢反證 (Gemini 教訓) — 階段1 已抓頁面有 contradiction -> 唔行 live 探針
        async def collector_explode(q):
            raise AssertionError("live probe 唔應該被呼叫 — corpus 預檢應攔截")
        contradicting_corpus = [mk_evidence("https://www.reuters.com/r", "A公司高層無人離職, 財務穩健, 營運正常")]
        r9 = await stress_test_hypothesis(mk_hypo(0.80), collector=collector_explode,
                                          llm_decide=stub_queries, canary_check=canary_ok,
                                          corpus=contradicting_corpus)
        print(f"S9: {r9.verdict} | conf {r9.original_confidence}->{r9.adjusted_confidence} (expect WEAKENED — corpus 反證)")
        assert r9.verdict in ("WEAKENED", "DEBUNKED")

        # 審計檢查
        import sqlite3
        rows = sqlite3.connect(_AUDIT_DB).execute(
            "SELECT verdict FROM red_team_attacks ORDER BY id DESC LIMIT 9").fetchall()
        print(f"審計: {[r[0] for r in rows]}")
        assert len(rows) == 9
        print("PASS: INT-05 反向證偽引擎 — canary健康 + 支持驗證 + corpus預檢 + 確定性扣分 + 審計")

    asyncio.run(main())
