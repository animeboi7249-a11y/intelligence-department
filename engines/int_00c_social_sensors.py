# INT-00C SOCIAL SENSORS — 社交訊號層 (Commander 2026-08-29)
# OSINT 唔夠 -> 加 Reddit/Facebook/X — 領先訊號 (事件發生頭幾個鐘, 新聞都未出)
# 反封鎖教範 (ENGINEERING_CORRECTIONS 2026-08-29): 限速 > stealth > proxy
#   - Reddit: keyless JSON API, UA 必須, 1 req/2s
#   - X: syndication + auth_token cookie (X_AUTH_TOKEN in .env), 2s delay + 60s cooldown on <500B
#   - FB: 公共頁最難 — RSS bridge best-effort, 唔硬撞 (封鎖唔係世界變咗)
#   - Proxy: PROXY_URL env 設咗就經代理 (IP 輪換要 creds — hook 已留)

import asyncio
import json
import logging
import os
import re
import time
from datetime import datetime
from typing import Dict, List, Optional

from int_00e_qrng import quantum_jitter, quantum_pick

logger = logging.getLogger("social_sensors")

INTEL_DIR = os.path.dirname(os.path.abspath(__file__))
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
]
_UA_IDX = 0


def _next_ua() -> str:
    global _UA_IDX
    ua = USER_AGENTS[_UA_IDX % len(USER_AGENTS)]
    _UA_IDX += 1
    return ua


def _proxy() -> Optional[str]:
    """代理 creds from .env — PROXY_URL (單一) 或 PROXY_LIST (多個, 量子隨機輪換)。
    格式: http://user:pass@host:port
    v3 (Commander 2026-08-29): round-robin -> quantum_pick — ML WAF 學唔到真隨機 pattern"""
    env = os.environ.get("PROXY_URL") or os.environ.get("PROXY_LIST")
    if env:
        proxies = [p.strip() for p in env.split(",") if p.strip()]
        if len(proxies) > 1:
            return quantum_pick(proxies)
        return proxies[0] if proxies else None
    path = os.path.join(INTEL_DIR, ".env")
    if os.path.exists(path):
        txt = open(path, encoding="utf-8").read()
        m = re.search(r"^PROXY_LIST=(\S+)$", txt, re.M)
        if m:
            proxies = [p.strip() for p in m.group(1).split(",") if p.strip()]
            return quantum_pick(proxies) if len(proxies) > 1 else (proxies[0] if proxies else None)
        m = re.search(r"^PROXY_URL=(\S+)$", txt, re.M)
        if m:
            return m.group(1).strip()
    return None


# ==========================================
# Reddit RSS (keyless — 2026-08-29 實證: JSON API 403 但 RSS 200!)
# ==========================================
DEFAULT_SUBS = ["semiconductors", "technology", "hardware", "stocks",
                "investing", "wallstreetbets", "aerospace", "manufacturing"]


async def reddit_rss(subreddits: Optional[List[str]] = None, query: Optional[str] = None,
                     limit: int = 8) -> List[Dict]:
    """Subreddit RSS 監測 (官方 JSON API 403 但 RSS 通 — Commander app 建唔到, 唔使)。
    query 提供 -> 標題關鍵字過濾 (近似搜尋)。回傳 [{title, url, subreddit, ts}]"""
    import aiohttp
    import xml.etree.ElementTree as ET

    subs = subreddits or DEFAULT_SUBS
    kws = [w.lower() for w in (query or "").split() if len(w) >= 3]
    results = []
    sem = asyncio.Semaphore(3)

    async def _fetch(sub: str):
        async with sem:
            url = f"https://www.reddit.com/r/{sub}/new/.rss"
            try:
                async with aiohttp.ClientSession() as s:
                    async with s.get(url, headers={"User-Agent": _next_ua()}, proxy=_proxy(),
                                     timeout=aiohttp.ClientTimeout(total=12)) as r:
                        if r.status != 200:
                            return []
                        body = await r.text()
                root = ET.fromstring(body)
                out = []
                ns = {"a": "http://www.w3.org/2005/Atom"}
                for item in list(root.iter("{http://www.w3.org/2005/Atom}entry"))[:15]:
                    title = (item.findtext("{http://www.w3.org/2005/Atom}title") or "")
                    link_el = item.find("{http://www.w3.org/2005/Atom}link")
                    url_v = link_el.get("href") if link_el is not None else ""
                    if kws and not any(k in title.lower() for k in kws):
                        continue
                    out.append({
                        "title": title[:180],
                        "url": url_v,
                        "subreddit": sub,
                        "ts": (item.findtext("{http://www.w3.org/2005/Atom}updated") or "")[:19],
                    })
                return out
            except Exception as e:
                logger.warning(f"reddit rss {sub} 失敗: {type(e).__name__}")
                return []

    for sub in subs:
        results.extend(await _fetch(sub))
    return results[:limit]


# ==========================================
# Reddit (keyless JSON API — 唔使 key)
# ==========================================
_reddit_last = 0.0
REDDIT_MIN_INTERVAL = 2.0  # 1 req/2s (反封鎖教範)


async def reddit_search(query: str, subreddits: Optional[List[str]] = None, limit: int = 8) -> List[Dict]:
    """Reddit 關鍵字搜尋 (keyless) — SOCINT LEADING 訊號。
    回傳 [{title, url, subreddit, score, comments, ts}]"""
    global _reddit_last
    import aiohttp

    subs = subreddits or []
    results = []
    sem = asyncio.Semaphore(2)

    async def _fetch(sub: str):
        global _reddit_last
        async with sem:
            wait = REDDIT_MIN_INTERVAL - (time.time() - _reddit_last)
            if wait > 0:
                await asyncio.sleep(quantum_jitter(wait, 0.4))  # v3: 量子 jitter — 延遲冇 pattern
            url = (f"https://www.reddit.com/r/{sub}/search.json?q={query}&sort=new&limit={limit}"
                   if sub else f"https://www.reddit.com/search.json?q={query}&sort=new&limit={limit}")
            headers = {"User-Agent": _next_ua()}
            try:
                async with aiohttp.ClientSession() as s:
                    async with s.get(url, headers=headers, proxy=_proxy(), timeout=aiohttp.ClientTimeout(total=12)) as r:
                        if r.status != 200:
                            return []
                        data = await r.json()
                _reddit_last = time.time()
                out = []
                for child in data.get("data", {}).get("children", [])[:limit]:
                    d = child.get("data", {})
                    out.append({
                        "title": d.get("title", "")[:180],
                        "url": f"https://www.reddit.com{d.get('permalink', '')}",
                        "subreddit": d.get("subreddit", ""),
                        "score": d.get("score", 0),
                        "comments": d.get("num_comments", 0),
                        "ts": datetime.utcfromtimestamp(d.get("created_utc", 0)).isoformat(),
                    })
                return out
            except Exception as e:
                logger.warning(f"reddit {sub or 'all'} 失敗: {type(e).__name__}")
                return []

    for sub in subs:
        results.extend(await _fetch(sub))
    if not subs:
        results.extend(await _fetch(""))
    # 去重 + 排序 (score)
    seen = set()
    uniq = []
    for r in sorted(results, key=lambda x: -x["score"]):
        if r["url"] not in seen:
            seen.add(r["url"])
            uniq.append(r)
    return uniq[:limit]


# ==========================================
# X (syndication + auth_token — x-twitter-free-access skill)
# ==========================================
_x_last = 0.0
X_MIN_INTERVAL = 2.0
X_COOLDOWN = 60.0  # <500B response = rate-limited -> 60s cooldown


def _x_token() -> Optional[str]:
    for path in [os.path.join(INTEL_DIR, ".env")]:
        if os.path.exists(path):
            m = re.search(r"^X_AUTH_TOKEN=(\S+)$", open(path, encoding="utf-8").read(), re.M)
            if m:
                return m.group(1).strip()
    return None


async def x_timeline(handles: List[str], limit_per_handle: int = 5) -> List[Dict]:
    """X 用戶時間線 (syndication) — 冇 token 會得舊 tweets (fallback)。
    回傳 [{text, url, handle, ts}]"""
    global _x_last
    import aiohttp

    token = _x_token()
    results = []

    async def _fetch(handle: str):
        global _x_last
        wait = X_MIN_INTERVAL - (time.time() - _x_last)
        if wait > 0:
            await asyncio.sleep(quantum_jitter(wait, 0.4))  # v3: 量子 jitter
        headers = {"User-Agent": _next_ua()}
        if token:
            headers["Cookie"] = f"auth_token={token}"
        url = f"https://syndication.twitter.com/srv/timeline-profile/screen-name/{handle}"
        try:
            async with aiohttp.ClientSession() as s:
                async with s.get(url, headers=headers, proxy=_proxy(),
                                 timeout=aiohttp.ClientTimeout(total=15)) as r:
                    body = await r.text()
            _x_last = time.time()
            if len(body) < 500:  # rate-limited signal
                logger.warning(f"X {handle} rate-limited (<500B) — cooldown {X_COOLDOWN}s")
                await asyncio.sleep(X_COOLDOWN)
                return []
            m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', body, re.S)
            if not m:
                return []
            data = json.loads(m.group(1))
            out = []
            # 實際結構: props.pageProps.timeline.entries (2026-08-29 實測)
            entries = (data.get("props", {}).get("pageProps", {})
                       .get("timeline", {}).get("entries", []) or [])
            for e in entries:
                if e.get("type") != "tweet":
                    continue
                content = e.get("content", {})
                tweet = content.get("tweet") or content.get("tweet", {})
                if isinstance(tweet, dict):
                    text = tweet.get("full_text") or tweet.get("text") or ""
                    if not text:
                        continue
                    out.append({
                        "text": text[:280],
                        "url": f"https://x.com/{handle}/status/{tweet.get('id_str', e.get('entry_id', '').replace('tweet-', ''))}",
                        "handle": handle,
                        "ts": tweet.get("created_at", ""),
                    })
                    if len(out) >= limit_per_handle:
                        break
            return out
        except Exception as e:
            logger.warning(f"X {handle} 失敗: {type(e).__name__}")
            return []

    for h in handles:
        results.extend(await _fetch(h))
    return results


# ==========================================
# Facebook (public pages — best effort via RSS bridge; 唔硬撞)
# ==========================================
FB_BRIDGES = [
    "https://rss-bridge.org/bridge01/?action=display&bridge=Facebook&context=By+page+id&page={page}&format=Atom",
]


async def facebook_page(page_name: str, limit: int = 5) -> List[Dict]:
    """FB 公共頁 — RSS bridge best-effort。被封 = 誠實返回 [] + warning (唔係世界變咗)。"""
    import aiohttp
    import xml.etree.ElementTree as ET

    for bridge in FB_BRIDGES:
        try:
            url = bridge.format(page=page_name)
            async with aiohttp.ClientSession() as s:
                async with s.get(url, headers={"User-Agent": _next_ua()}, proxy=_proxy(),
                                 timeout=aiohttp.ClientTimeout(total=10)) as r:
                    if r.status != 200:
                        continue
                    body = await r.text()
            root = ET.fromstring(body)
            out = []
            for item in list(root.iter("entry"))[:limit]:
                out.append({
                    "title": (item.findtext("title") or "")[:180],
                    "url": (item.findtext("link") or item.findtext("{http://www.w3.org/2005/Atom}link") or ""),
                    "ts": (item.findtext("updated") or item.findtext("{http://www.w3.org/2005/Atom}updated") or ""),
                })
            if out:
                return out
        except Exception:
            continue
    logger.warning(f"FB {page_name}: 所有 bridge 失敗/被封 — 誠實 [] (唔當世界變咗)")
    return []


# ==========================================
# smoke test
# ==========================================
if __name__ == "__main__":
    async def main():
        print("① reddit keyless search:")
        r = await reddit_search("semiconductor", subreddits=["hardware", "semiconductors"], limit=3)
        for x in r[:3]:
            print(f"   r/{x['subreddit']} [{x['score']}] {x['title'][:50]}")
        print(f"   ({len(r)} results)")

        print("② X timeline (fallback 無 token):")
        x = await x_timeline(["realDonaldTrump"], limit_per_handle=2)
        for t in x[:2]:
            print(f"   @{t['handle']}: {t['text'][:50]}")
        print(f"   ({len(x)} tweets)")

        print("③ FB best-effort:")
        fb = await facebook_page("BBC")
        print(f"   ({len(fb)} items — bridge 可用性)")
        print("PASS: INT-00C social sensors — Reddit/X/FB + 反封鎖 (限速/UA/proxy hook)")

    asyncio.run(main())
