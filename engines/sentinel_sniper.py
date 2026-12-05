# sentinel_sniper.py — MIL-STD-SENTINEL-SNIPER-V1 (Commander 2026-08-30)
# 全域異常拓撲狙擊官: 新聚落 + 新聞上下文 -> LLM 鑑定
# 公關雜訊/常規新聞 -> is_verified=false (攔截)
# 實體制裁/物流中斷/港口封鎖/產能下降 -> true + auto_task_id + 追蹤關鍵字
# 修真 09-01 (Commander CPU 優化): thread 限 2 — 8 進程 × 8 thread 搶 8 核
# -> 2×8 = 16; 計算結果一樣 (thread 只影響速度)
import os
os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
os.environ.setdefault("MKL_NUM_THREADS", "2")
os.environ.setdefault("TORCH_NUM_THREADS", "2")


import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

SNIPER_PROMPT = """[SYSTEM DIRECTIVE: MIL-STD-SENTINEL-SNIPER-V1]
ROLE: 全域異常拓撲狙擊官 (Global Anomaly Sniper)
MISSION: 數學雷達偵測到一組「影子實體」在過去 24 小時內發生了異常密集的物理聯動。你的任務是鑑定這是「公關雜訊/常規新聞」，還是「實質性的地緣/供應鏈危機」。

【輸入參數】
異常實體聚落 (Cluster Entities): {cluster_entities}
近期關聯新聞摘要 (Top News Context): {news_context}

【最高強制約束】
1. 嚴禁任何廢話，僅輸出 JSON。
2. 攔截標準：如果是口頭譴責、常規會議、無實質物理影響的事件，一律將 is_verified 設為 false。
3. 放行標準：若包含實體制裁、物流中斷、港口封鎖、產能下降等具備「物理破壞力」的事件，則設為 true，並自動命名 Task ID。

【輸出 JSON Schema】
{{
  "is_verified": true/false,
  "confidence": 0.0 - 1.0,
  "auto_task_id": "OP-AUTO-[核心實體/事件，全大寫]",
  "reasoning": "簡述判定為實體危機或公關雜訊的原因",
  "recommended_keywords": ["如果為 true，提取 3-5 個用於後續深度追蹤的關鍵字"]
}}"""


def _news_context(members: list, limit: int = 6) -> str:
    """wm_archive 入面提及聚落實體嘅近期項 (SENTINEL/GDELT 優先)。"""
    try:
        from int_archive import get_db_connection
        conn = get_db_connection()
        rows = []
        for m in members[:4]:
            if len(m) < 3:
                continue
            for r in conn.execute(
                "SELECT title, category FROM wm_archive "
                "WHERE (title LIKE ? OR content LIKE ?) "
                "ORDER BY fetched_utc DESC LIMIT ?",
                (f"%{m}%", f"%{m}%", limit)):
                rows.append(f"[{r[1]}] {r[0][:100]}")
        conn.close()
        return " | ".join(dict.fromkeys(rows))[:1500] or "(no news context)"
    except Exception:
        return "(no news context)"


def _verdict_cache():
    """SNIPER 判決 cache (Commander 2026-08-30 修復 Gap 1): 攔截冇記低 →
    同一聚落 15 分鐘再鑑定一次燒 token。而家: cache 6h 內重用, 0-token。"""
    import os as _os
    path = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)),
                         "data", "sniper_verdict_cache.json")
    return path


def _cluster_key(members: list) -> str:
    import hashlib as _h
    return _h.md5("|".join(sorted(str(m) for m in (members or []))).encode()).hexdigest()[:16]


def _cache_get(members: list, ttl_hours: float = 6.0):
    """cache 命中 (ttl 內) -> verdict dict; 冇 -> None"""
    import json as _json
    import os as _os
    from datetime import datetime as _dt
    path = _verdict_cache()
    if not _os.path.exists(path):
        return None
    try:
        cache = _json.load(open(path, encoding="utf-8"))
    except Exception:
        return None
    key = _cluster_key(members)
    hit = cache.get(key)
    if not hit:
        return None
    try:
        age = (_dt.utcnow() - _dt.fromisoformat(hit.get("ts", ""))).total_seconds() / 3600
    except Exception:
        return None
    if age > ttl_hours:
        return None
    return hit.get("verdict")


def _cache_set(members: list, verdict: dict):
    """寫入判決 (cap 200 條, TTL 24h 自然老化 — 超過 cap 刪最舊)。"""
    import json as _json
    import os as _os
    from datetime import datetime as _dt, timedelta as _td
    path = _verdict_cache()
    try:
        if _os.path.exists(path):
            cache = _json.load(open(path, encoding="utf-8"))
        else:
            cache = {}
    except Exception:
        cache = {}
    key = _cluster_key(members)
    cache[key] = {"verdict": verdict, "ts": _dt.utcnow().isoformat()}
    # TTL 24h 老化 + cap 200
    cutoff = _dt.utcnow() - _td(hours=24)
    cache = {k: v for k, v in cache.items()
             if _dt.fromisoformat(v.get("ts", "")) > cutoff}
    if len(cache) > 200:
        cache = dict(sorted(cache.items(),
                            key=lambda kv: kv[1].get("ts", ""))[-200:])
    try:
        _json.dump(cache, open(path, "w", encoding="utf-8"))
    except Exception:
        pass


def snipe(cluster: dict, extra_news: list = None) -> dict:
    """SNIPER-V1 鑑定: 聚落 -> 機械前置 -> LLM JSON 判詞。
    extra_news: BigQuery news_map 嘅溯源 URL (最多 3 條)。
    回傳 {is_verified, confidence, auto_task_id, reasoning, recommended_keywords}
    v2 (Commander 2026-08-30 哲學修真): 機械前置 — 聚落新聞冇「物理破壞詞」
    -> 0-token 機械攔截 (唔叫 LLM); 有 -> LLM 深度判。"""
    members = cluster.get("members", [])
    # 判決 cache (Gap 1 修復): 6h 內鑑定過 -> 重用, 0-token
    cached = _cache_get(members)
    if cached is not None:
        cached["cached"] = True
        return cached
    news = _news_context(members)
    if extra_news:
        news = (news + " | Associated Sources: " + ", ".join(extra_news))[:1800]

    # 機械前置: 物理破壞詞檢查 (中斷/封鎖/漲價/破壞/斷供...)
    import re as _re
    PHYSICAL = [
        r"中斷|封鎖|漲價|斷供|破壞|停工|停產|關閉|封港|癱瘓|制裁|衝突|開戰|襲擊",
        r"disrupt|blockade|embargo|shortage|surge|price spike|halt|shutdown|strike",
        r"destroy|attack|war|military|sanction|collapse|outage|evacuat",
    ]
    _phys = _re.compile("|".join(PHYSICAL), _re.IGNORECASE)
    if not _phys.search(news or ""):
        # 冇物理破壞證據 — 機械攔截 (0-token)
        verdict = {"is_verified": False, "confidence": 0.50,
                   "auto_task_id": None,
                   "reasoning": "mechanical intercept: 聚落新聞冇物理破壞證據 "
                                "(no disruption/blockade/surge markers)",
                   "recommended_keywords": [], "mechanical": True}
        _cache_set(members, verdict)
        return verdict

    from intel_llm import IntelLLMClient
    prompt = SNIPER_PROMPT.format(
        cluster_entities=", ".join(members),
        news_context=news[:1800])
    client = IntelLLMClient(api_key=IntelLLMClient.resolve_api_key())

    async def _go():
        raw = await client._raw_generate(prompt, max_tokens=250, task="SNIPER")
        s = raw[raw.find("{"): raw.rfind("}") + 1]
        return json.loads(s)

    try:
        verdict = asyncio.run(_go())
        # schema 保險
        out = {
            "is_verified": bool(verdict.get("is_verified", False)),
            "confidence": float(verdict.get("confidence", 0.0)),
            "auto_task_id": str(verdict.get("auto_task_id", ""))[:50],
            "reasoning": str(verdict.get("reasoning", ""))[:120],
            "recommended_keywords": [str(k)[:30] for k in
                                     verdict.get("recommended_keywords", [])][:5],
        }
        _cache_set(members, out)
        return out
    except Exception as e:
        return {"is_verified": False, "confidence": 0.0,
                "auto_task_id": "", "reasoning": f"SNIPER LLM 失敗 ({type(e).__name__})",
                "recommended_keywords": []}


if __name__ == "__main__":
    import sys as _s
    test_cluster = {"members": ["Qatar", "Hormuz", "Helium", "HBM", "Samsung"],
                    "size": 5}
    v = snipe(test_cluster)
    print(json.dumps(v, ensure_ascii=False, indent=1)[:600])
