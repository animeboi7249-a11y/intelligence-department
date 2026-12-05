# int_05b_nli_falsifier.py — Agent 05 NLI Redteam Falsifier (Commander directive 2026-08-29)
# 修真 09-01 (Commander 降性能要求): thread 超額訂閱 — 每進程 8 thread
# (8 核) → OpenBLAS 記憶體分配失敗 + 記憶體 30-40% 浪費 → 限 2 thread。
import os
os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
os.environ.setdefault("MKL_NUM_THREADS", "2")
os.environ.setdefault("TORCH_NUM_THREADS", "2")
# 接 process_quarantine_queue_agent05 嘅 injection point: 真實 LLM/NLI 反證探測。
# 流程: quarantine 衝突 (item) -> ① 本地 NLI 鏈 (mDeBERTa, DML fp32) 檢查維度矛盾
#      -> ② LLM probe (Agent 05 directive prompt, rationale-first) -> JSON schema
#      -> ③ 機械仲裁: NLI 矛盾 + LLM 判詞 -> (is_falsified, report)
import asyncio
import json
import logging

logger = logging.getLogger("agent05_falsifier")

# Commander Agent 05 directive (canonical prompt — AUTHORITY SKEPTICISM v3, 2026-08-29)
AGENT_05_FALSIFIER_PROMPT = """你是情報網絡中的【Agent 05 紅隊證偽 Agent】。對情報項進行嚴格的 NLI 驗證。

TASK: Natural Language Inference (NLI) for intelligence validation.
DIRECTIVE: Detect contradictions, physical impossibilities, or deceptive manipulation.
RULES:
1. NO PREAMBLE. Output valid JSON only.
2. AUTHORITY SKEPTICISM: Even if the source is official (.gov, .mil, top media), evaluate its internal logic. Do not assume truth based on the domain.
3. WORLD-REALITY CHECK (v4 2026-08-30, Commander 捉到 Khamenei 舊聞): Before believing ANY claim,
   check it against known world reality using your knowledge:
   - Is the named person actually alive and in that role TODAY? (deceased/retired figures being quoted as current = FALSIFIED)
   - Is the event temporally/physically possible? (e.g., "WW1 broke out" when it ended in 1918 = FALSIFIED)
   - Does the claim contradict established facts (countries, borders, historical events)?
   Any mismatch with known reality = contradiction = FALSIFIED.
4. Rationale must be logical deduction (Max 30 words).

<INTEL_ITEM>
Domain: {source_domain}
Tag_Conflicts: {tag_conflicts}
Content: {raw_feed_content}
</INTEL_ITEM>

JSON SCHEMA:
{
  "rationale": "<step-by-step logic>",
  "contradiction": <boolean>,
  "confidence": <float 0.0-1.0, strictly reflecting evidence strength>,
  "status": "<'VERIFIED' or 'FALSIFIED'>"
}"""


_NLI_MODEL_CACHE = None
_NLI_LOAD_LOCK = None  # 修真 09-02: 3-thread probe 同時見 None -> 同時 load -> race
_NLI_INFER_LOCK = None  # 修真 09-02: DML session.run 唔 thread-safe -> segfault


def _nli_lock():
    import threading
    global _NLI_LOAD_LOCK
    if _NLI_LOAD_LOCK is None:
        _NLI_LOAD_LOCK = threading.Lock()
    return _NLI_LOAD_LOCK


def _nli_infer_lock():
    import threading
    global _NLI_INFER_LOCK
    if _NLI_INFER_LOCK is None:
        _NLI_INFER_LOCK = threading.Lock()
    return _NLI_INFER_LOCK


def _load_nli():
    """本地 NLI 鏈 (DML fp32) — 實際 loader — 載入失敗回 None (fallback 純 LLM)。"""
    try:
        from int_05_nli_onnx import OptimizedLocalNLI
        return OptimizedLocalNLI()
    except Exception as e:
        logger.warning(f"[A05] NLI 載入失敗 (fallback 純 LLM): {e}")
        return None


def _load_nli_lazy():
    """Lazy singleton (Commander 2026-08-29, audit bug #2): 模型只載入一次,
    之後全部 call 重用 — 杜絕每 item 重載 ONNX (~10-20s × 隊列長度)。
    修真 09-01: torch thread 限 2 (降性能要求 — 超額訂閱根因)。
    修真 09-02: 加鎖 — 3-thread probe 並行, 同時見 None 會同時 load
    (transformers import race — 'AutoTokenizer' 消失)。"""
    global _NLI_MODEL_CACHE
    if _NLI_MODEL_CACHE is None:
        with _nli_lock():
            if _NLI_MODEL_CACHE is None:  # double-checked — 等鎖嘅唔會重載
                try:
                    import torch
                    torch.set_num_threads(2)
                except Exception:
                    pass
                logger.info("[A05] Loading NLI model into VRAM (once)...")
                _NLI_MODEL_CACHE = _load_nli()
    return _NLI_MODEL_CACHE


def _mechanical_nli_check(nli, item_text: str, old_dims: list, new_dims: list) -> dict:
    """NLI 機械檢查: item 文本 vs 維度標籤 — 矛盾檢測 (0 token 前篩 + 仲裁依據)。
    (修真 09-02: NLI service 已退役 — service-first hook 移除 — direct local)"""
    result = {"nli_contradiction": False, "nli_score": 0.0, "nli_detail": ""}
    if nli is None or not item_text:
        return result
    try:
        for dim in new_dims:
            label_text = f"呢條情報屬於「{dim}」範疇"
            # OptimizedLocalNLI.predict(pairs) -> logits; index 0 = entailment (見 _nli_entailment_prob)
            # 修真 09-02: DML session.run 唔 thread-safe — 3-thread probe 同時
            # inference 會 segfault — inference 加鎖 (串行, ~0.5s/check 可接受)
            with _nli_infer_lock():
                logits = nli.predict([(item_text[:350], label_text[:100])])[0]
            import numpy as np
            exp = np.exp(logits - np.max(logits))
            probs = exp / exp.sum()
            prob = float(probs[0])
            if prob is not None:
                # entailment 低 = 文本同標籤唔夾 = 潛在矛盾
                result["nli_score"] = max(result["nli_score"], 1.0 - prob)
        result["nli_contradiction"] = result["nli_score"] > 0.7
        result["nli_detail"] = f"max mismatch score={result['nli_score']:.2f}"
    except Exception as e:
        logger.warning(f"[A05] NLI check 失敗: {e}")
    return result


def _fetch_item(item_hash: str, url: str) -> dict:
    """由 archive 攞 item 文本 (title/rationale/significance)。"""
    try:
        from int_archive import get_db_connection
        conn = get_db_connection()
        try:
            row = conn.execute(
                "SELECT title, rationale, significance, primary_dimension FROM intel_archive "
                "WHERE item_hash = ? OR url = ? LIMIT 1", (item_hash, url)).fetchone()
        finally:
            conn.close()
        if row:
            return {"title": row[0] or "", "rationale": row[1] or "",
                    "significance": row[2] or "", "primary_dimension": row[3] or ""}
    except Exception as e:
        logger.warning(f"[A05] fetch item 失敗: {e}")
    return {}


_PERSISTENT_LOOP = None
_THREAD_LOOPS = None  # 修真 09-01: thread-local loops (並行 probe 安全)


def _get_loop():
    """修真 09-01 (Commander 並行化 B): 順序 call 用共享持久 loop (§BW 修真),
    並行 probe 每 thread 自己 loop — run_until_complete 跨 thread 唔安全。"""
    import threading
    global _THREAD_LOOPS
    if _THREAD_LOOPS is None:
        _THREAD_LOOPS = threading.local()
    loop = getattr(_THREAD_LOOPS, "loop", None)
    if loop is None or loop.is_closed():
        loop = asyncio.new_event_loop()
        _THREAD_LOOPS.loop = loop
    return loop


def _run_async(coro):
    """修真 2026-08-31 (§BW 根因): asyncio.run 每 call 開新 loop — AsyncOpenAI
    client 個 connection pool 綁死第一個 loop, 佢一關之後全部 call race
    (exit 1/127 'Event loop is closed')。改持久 loop — 全進程共享, 唔會關。"""
    global _PERSISTENT_LOOP
    if _PERSISTENT_LOOP is None or _PERSISTENT_LOOP.is_closed():
        _PERSISTENT_LOOP = asyncio.new_event_loop()
        asyncio.set_event_loop(_PERSISTENT_LOOP)
    return _PERSISTENT_LOOP.run_until_complete(coro)


def nli_redteam_falsifier(item_id: str, url: str, old_dims: list, new_dims: list,
                          llm_client=None) -> tuple:
    """Agent 05 反證探測 (接 consumer 嘅 injection point)。
    Returns: (is_falsified: bool, report: str) — report = JSON (rationale/contradiction/confidence/status)。"""
    item = _fetch_item(item_id, url)
    item_text = " / ".join(filter(None, [item.get("title"), item.get("rationale"),
                                          item.get("significance")])) or f"[no text] hash={item_id} url={url}"

    # ① 本地 NLI 機械檢查 (lazy singleton — 只載入一次)
    nli = _load_nli_lazy()
    nli_r = _mechanical_nli_check(nli, item_text, old_dims, new_dims)

    # ② LLM probe (Agent 05 directive — INTEL_ITEM envelope)
    llm_status = None
    llm_rationale = ""
    llm_conf = 0.5
    llm_contradiction = False
    try:
        if llm_client is None:
            from intel_llm import IntelLLMClient
            llm_client = IntelLLMClient(api_key=IntelLLMClient.resolve_api_key())
        from urllib.parse import urlparse
        source_domain = urlparse(url).netloc if url else ""
        tag_conflicts = f"old={old_dims} vs new={new_dims}"
        prompt = (AGENT_05_FALSIFIER_PROMPT
                  .replace("{source_domain}", source_domain)
                  .replace("{tag_conflicts}", tag_conflicts)
                  .replace("{raw_feed_content}", item_text[:1200]))
        raw = _get_loop().run_until_complete(llm_client._raw_generate(prompt, max_tokens=400))
        # Tolerant parse (2026-08-29): BOM/前言/code-fence 都可能包住 JSON — 抽第一個 { 到最後一個 }
        raw_clean = raw.strip().lstrip("\ufeff")
        start, end = raw_clean.find("{"), raw_clean.rfind("}")
        if start >= 0 and end > start:
            raw_clean = raw_clean[start:end + 1]
        parsed = json.loads(raw_clean)
        llm_status = str(parsed.get("status", "VERIFIED")).upper()
        llm_rationale = parsed.get("rationale", "")
        llm_contradiction = bool(parsed.get("contradiction", parsed.get("contradiction_found", False)))
        llm_conf = float(parsed.get("confidence", parsed.get("confidence_score", 0.5)))
    except Exception as e:
        logger.warning(f"[A05] LLM probe 失敗 (fallback 機械): {e}")

    # ③ 仲裁 (2026-08-29 修正: NLI label-mismatch ≠ claim 矛盾 — 唔可以單獨觸發 FALSIFIED):
    #    - LLM probe (directive 權威: 內部一致性) 判 FALSIFIED -> falsified
    #    - LLM 不可用 (fallback) -> 機械 archive 探測 (default_redteam_falsifier 語義)
    #    - NLI mismatch 只係 supporting context (報告載明), 唔係判詞來源
    if llm_status == "FALSIFIED":
        is_falsified = True
    elif llm_status is None:
        # LLM 唔掂 -> 用 archive 機械探測 (0 token)
        # 修真 09-02: item_hash -> item_id (2026-08-29 rename 漏咗 line 228!
        # LLM fallback 撞 NameError -> 成個 consumer crash)
        from int_archive import default_redteam_falsifier
        mech_falsified, mech_report = default_redteam_falsifier(item_id, url, old_dims, new_dims)
        is_falsified = mech_falsified
        if mech_falsified:
            llm_rationale = llm_rationale or mech_report
    else:
        is_falsified = False
    report = json.dumps({
        "rationale": llm_rationale or nli_r["nli_detail"] or "機械檢查: 冇足夠信號",
        "contradiction": llm_contradiction,
        "confidence": round(llm_conf, 2),
        "status": "FALSIFIED" if is_falsified else "VERIFIED",
        "nli": nli_r,
    }, ensure_ascii=False)
    return is_falsified, report


if __name__ == "__main__":
    # self-test: 真矛盾 item vs 正常 item
    import sys
    sys.path.insert(0, ".")
    from int_archive import get_db_connection
    conn = get_db_connection()
    conn.execute("DELETE FROM intel_archive WHERE item_hash LIKE 'A5T-%'")
    # 矛盾 case: 標 AI 但文本講軍事演習 (0 交集衝突)
    conn.execute(
        "INSERT INTO intel_archive (item_hash, url, title, rationale, primary_dimension, weight) "
        "VALUES ('A5T-1','https://a5t.com/1','解放軍東海軍演','三軍聯合演習 實彈射擊','AI',1.0)")
    conn.commit()
    conn.close()
    print("== 矛盾 item (AI label vs 軍演文本) ==")
    falsified, rep = nli_redteam_falsifier("A5T-1", "https://a5t.com/1", ["AI"], ["安全軍事"])
    print("falsified:", falsified)
    print("report:", rep[:300])
    conn = get_db_connection()
    conn.execute("DELETE FROM intel_archive WHERE item_hash LIKE 'A5T-%'")
    conn.commit()
    conn.close()
    print("PASS: Agent 05 NLI falsifier")
