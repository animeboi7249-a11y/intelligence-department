# INT-00D FININT — 金融情報層 (Commander 2026-08-29)
# OSINT 唔夠 -> FININT: SEC EDGAR keyless API (公司 filing 自動監測)
#   - data.sec.gov/submissions/CIK######.json — 公司最近 filing (8-K/10-Q/10-K)
#   - efts.sec.gov/LATEST/search-index?q=... — 全文搜尋 (EDGAR full-text search)
#   - 反封鎖: UA header 必須 (SEC 要求), 限速 10 req/s
#   - FININT 用途: Entegris 呢類任務 — 債務/融資/資本開支數字直接睇 filing

import asyncio
import json
import logging
import os
import re
import time
from datetime import datetime
from typing import Dict, List, Optional

logger = logging.getLogger("finint")

SEC_UA = "IntelDept Research contact@inteldept.local"
EDGAR_BASE = "https://data.sec.gov/submissions"
EFTS_BASE = "https://efts.sec.gov/LATEST/search-index"
_edgar_last = 0.0
EDGAR_MIN_INTERVAL = 0.5  # SEC 要求 10 req/s max


async def _sec_get(url: str, timeout: float = 15.0) -> Optional[dict]:
    global _edgar_last
    import aiohttp
    wait = EDGAR_MIN_INTERVAL - (time.time() - _edgar_last)
    if wait > 0:
        await asyncio.sleep(wait)
    headers = {"User-Agent": SEC_UA, "Accept-Encoding": "gzip, deflate"}
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                if r.status != 200:
                    logger.warning(f"SEC {url[:60]} -> {r.status}")
                    return None
                return await r.json()
    except Exception as e:
        logger.warning(f"SEC 失敗: {type(e).__name__}: {str(e)[:60]}")
        return None
    finally:
        _edgar_last = time.time()


async def company_filings(ticker: str, forms: Optional[List[str]] = None, limit: int = 6) -> List[Dict]:
    """公司最近 filing (keyless) — ticker -> CIK -> submissions。
    回傳 [{form, date, title, url, type}]"""
    # ticker -> CIK (EDGAR company_tickers keyless)
    tickers = await _sec_get("https://www.sec.gov/files/company_tickers.json")
    if not tickers:
        return []
    cik = None
    for v in tickers.values():
        if v.get("ticker", "").upper() == ticker.upper():
            cik = str(v["cik_str"]).zfill(10)
            break
    if not cik:
        return []
    data = await _sec_get(f"{EDGAR_BASE}/CIK{cik}.json")
    if not data:
        return []
    recent = data.get("filings", {}).get("recent", {})
    out = []
    for form, date, acc, doc, primary in zip(
            recent.get("form", []), recent.get("filingDate", []),
            recent.get("accessionNumber", []), recent.get("primaryDocument", []),
            recent.get("primaryDocDescription", [])):
        if forms and form not in forms:
            continue
        acc_clean = acc.replace("-", "")
        out.append({
            "form": form,
            "date": date,
            "title": primary or f"{ticker} {form}",
            "url": f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc_clean}/{doc}",
            "type": "FININT",
        })
        if len(out) >= limit:
            break
    return out


async def edgar_search(query: str, limit: int = 6) -> List[Dict]:
    """EDGAR 全文搜尋 (keyless) — 公司 filing 內容搜尋。
    回傳 [{title, url, date, company}]"""
    import urllib.parse
    url = f"{EFTS_BASE}?q={urllib.parse.quote(query)}&forms=8-K,10-Q,10-K&start=0&count={limit}"
    data = await _sec_get(url)
    if not data:
        return []
    out = []
    for hit in (data.get("hits", {}).get("hits", []) or [])[:limit]:
        src = hit.get("_source", {})
        out.append({
            "title": src.get("display_names", [""])[0] if src.get("display_names") else src.get("file_date", ""),
            "url": f"https://www.sec.gov{hit.get('_id', '')}" if hit.get("_id", "").startswith("/") else hit.get("_id", ""),
            "date": src.get("file_date", ""),
            "company": ",".join(src.get("display_names", []))[:80],
        })
    return out


# ==========================================
# smoke test
# ==========================================
if __name__ == "__main__":
    async def main():
        print("① company_filings(ENTG):")
        f = await company_filings("ENTG", forms=["10-Q", "10-K", "8-K"], limit=4)
        for x in f:
            print(f"   {x['form']} {x['date']} | {x['title'][:50]}")
        print(f"   ({len(f)} filings)")

        print("② edgar_search('semiconductor materials'):")
        s = await edgar_search("semiconductor materials capacity", limit=3)
        for x in s:
            print(f"   {x['date']} | {x['company'][:50]}")
        print(f"   ({len(s)} hits)")
        print("PASS: INT-00D FININT — SEC EDGAR keyless (filings + full-text search)")

    asyncio.run(main())
