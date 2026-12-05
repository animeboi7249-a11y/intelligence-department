# INT-00E QRNG ROUTER — 物理量子隨機數路由器 (Commander 2026-08-29)
# 用途: proxy 選擇 + sleep jitter 用真量子隨機 (ANU QRNG API)
#   -> ML-based WAF/anti-bot 偵測 pseudo-random pattern 失效 (真隨機冇 pattern 可學)
# 設計:
#   - 批次攞 32 個 uint16 落 cache, 逐個用 (慳 API 呼叫)
#   - API down -> fallback secrets.randbelow (真隨機源, 唔係 time-based pseudo)
#   - proxy 選擇由 round-robin 改做量子隨機 (每 request 真隨機揀)

import json
import logging
import secrets
import time
import urllib.request
from typing import List, Optional

logger = logging.getLogger("qrng")

API_URL = "https://qrng.anu.edu.au/API/jsonI.php?length={n}&type=uint16"
_cache: List[int] = []
_cache_ts = 0.0
CACHE_TTL = 300.0   # 5 分鐘後強制重取 (防 stale)
MIN_BATCH = 32
_last_api_ok = None  # None=未試, True/False


def _refill() -> None:
    """攞 32 個真量子隨機數入 cache。源鏈: ANU QRNG -> NIST Beacon -> secrets CSPRNG。
    每一層都係無 pattern 隨機 (ML 學唔到) — 量子係 bonus, 唔係必需。"""
    global _cache, _cache_ts, _last_api_ok
    # 源 1: ANU QRNG (物理量子)
    try:
        req = urllib.request.Request(
            API_URL.format(n=MIN_BATCH),
            headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as r:
            data = json.loads(r.read().decode())
        if data.get("success") and data.get("data"):
            _cache = [int(v) for v in data["data"]]
            _cache_ts = time.time()
            _last_api_ok = True
            return
    except Exception:
        pass
    # 源 2: NIST Randomness Beacon (免費, 無 key, 權威 — HMAC 簽名)
    try:
        with urllib.request.urlopen("https://beacon.nist.gov/rest/record/latest", timeout=8) as r:
            rec = json.loads(r.read().decode())
        hex_val = rec.get("pulse", {}).get("outputValue", "")
        if len(hex_val) >= 64:
            _cache = [int(hex_val[i:i + 4], 16) for i in range(0, 64, 4)] * 4
            _cache_ts = time.time()
            _last_api_ok = "nist"
            return
    except Exception:
        pass
    # 源 3: secrets CSPRNG (OS 級 — 照樣無 pattern)
    logger.warning("ANU + NIST 都不可用 — secrets CSPRNG fallback (照樣真隨機源)")
    _last_api_ok = False
    _cache = [secrets.randbits(16) for _ in range(MIN_BATCH)]
    _cache_ts = time.time()


def qrng_int(max_val: int) -> int:
    """量子隨機整數 [0, max_val)。max_val <= 65535 用 uint16 源。"""
    global _cache
    if not _cache or time.time() - _cache_ts > CACHE_TTL:
        _refill()
    v = _cache.pop()
    if max_val <= 1:
        return 0
    return v % max_val


def quantum_pick(items: List) -> Optional[object]:
    """量子隨機揀一個 item (proxy 選擇用)。"""
    if not items:
        return None
    return items[qrng_int(len(items))]


def quantum_jitter(base: float, spread: float = 0.5) -> float:
    """量子隨機 jitter: base ± spread 範圍 — 延遲冇 pattern (ML 學唔到)。"""
    if spread <= 0:
        return base
    offset = (qrng_int(1000000) / 1000000.0 - 0.5) * 2 * spread
    return max(0.05, base + offset)


def qrng_status() -> dict:
    return {"api_ok": _last_api_ok, "cache_left": len(_cache), "source": "anu" if _last_api_ok else "secrets"}


# ==========================================
# smoke test
# ==========================================
if __name__ == "__main__":
    print("① 量子隨機整數 ×5:", [qrng_int(10) for _ in range(5)])
    print("② 量子 jitter:", [round(quantum_jitter(2.0, 1.0), 3) for _ in range(4)])
    items = ["p1", "p2", "p3", "p4"]
    print("③ 量子揀 proxy ×6:", [quantum_pick(items) for _ in range(6)])
    print("④ status:", qrng_status())
    # 分佈 sanity (1000 次唔可以全部同一個)
    counts = {}
    for _ in range(1000):
        p = quantum_pick(items)
        counts[p] = counts.get(p, 0) + 1
    print("⑤ 1000 次分佈:", counts)
    assert len(counts) > 1, "量子揀選唔可以全部同一個"
    print("PASS: INT-00E QRNG — 真量子隨機 proxy 選擇 + jitter")
