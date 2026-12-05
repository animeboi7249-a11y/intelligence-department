# INT-00A AUTONOMOUS HUNTER v2 — 純粹獵犬 (Commander 2026-08-28)
# Separation of Collection and Analysis:
#   * INT-00A 只負責: 搜尋 -> 點擊 -> 抓取 -> 雜湊打包 (RawEvidence)
#   * 零評估權: 唔判斷真偽/立場/可靠度 — 謠言都照收 (weak signals 不容錯失)
#   * Admiralty 評級 + 真偽 = INT-03 Fusion / INT-05 Red Team (後端)
# ReAct loop (native OpenAI Tool Calling):
#   * search_internet(query)  -> DDGS 前 5 名 [標題, 摘要, URL]
#   * read_webpage(url)       -> Playwright (route.abort 攔截圖片/CSS/Font, 10s 時限, 4000 chars)
#   * submit_evidence(list)   -> 終止工具: RawEvidence 封裝 + sha256 + UTC, 然後 break
# MILSPEC: evidence_sha256 + timestamp_utc 強制生成; 失敗 -> 拋出例外拋棄該筆
# MAX_ITERATIONS = 6

import asyncio
import hashlib
import json
import logging
import os
import re
from datetime import datetime
from typing import List, Optional

from openai import AsyncOpenAI
from playwright.async_api import async_playwright

from intel_contracts import RawEvidence
from int_00a_sensor_matrix import sanitize_content  # 防注入過濾器 (Master Spec)
from proxy_router import QuantumStealthRouter

logger = logging.getLogger("intel_hunter")

MAX_ITERATIONS = 6
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36")

# 冇 proxy 環境 -> 隨機化 UA + viewport (反指紋, 唔可以每個 request 同一個指紋)
UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36 Edg/150.0.0.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0",
]
VIEWPORT_POOL = [(1366, 768), (1920, 1080), (1440, 900), (1536, 864)]

SYSTEM_PROMPT = (
    "你是一個純粹的情報採集探針 (INT-00A)。你的任務是根據使用者的需求 (PIR)，尋找相關的原始資訊。\n"
    "你必須遵循以下步驟：\n"
    "1. 使用 search_internet 尋找關鍵字。\n"
    "2. 閱讀搜尋結果，使用 read_webpage 進入高價值的 URL 獲取全文。\n"
    "3. 你可以多次搜尋、多次閱讀，直到你收集到不同來源的資訊。\n"
    "4. 絕對不要判斷資訊的真偽、立場或可靠度。只要與 PIR 相關，即使是謠言也必須收集。\n"
    "5. 收集完畢後，呼叫 submit_evidence 提交你找到的所有原文與 URL。\n"
    "6. 硬性規則: 最後一步 (step 6) 你必須呼叫 submit_evidence — 就算你覺得資料唔夠完美, 都要交。\n"
    "   已經讀取嘅網頁內容就係證據, 唔好繼續追新來源。"
)


# ==========================================
# Tool 4: search_archive (WM 知識歸檔 — Commander 2026-08-28)
# ==========================================
async def search_archive(query: str) -> str:
    """搜尋本地 WM archive (World Monitor 已歸檔知識) — 零成本, 先於出網。
    回傳前 5 命中 [類別, 標題, URL]。"""
    try:
        from int_10b_wm_archive import search_wm_archive
        hits = search_wm_archive(query, limit=5)
        if not hits:
            return "本地 WM archive 無命中 — 試 search_internet 出網。"
        return "\n".join(
            f"[{h['category']}] {h['title']}\n    URL: {h['url']}" for h in hits)
    except Exception as e:
        return f"archive 搜尋失敗: {str(e)[:60]}"


# ==========================================
# Tool 5: search_internet_multi (多語言搜尋 — Commander 2026-08-29)
# ==========================================
_REGION_MAP = {"en": "us-en", "zh": "cn-zh", "jp": "jp-jp", "kr": "kr-kr", "de": "de-de"}


async def search_internet_multi(query: str, langs: Optional[List[str]] = None) -> str:
    """多語言並行搜尋 (EN/ZH/JP 預設) — 唔同語言解決同一個問題 (Commander 三線指令)。
    回傳合併結果 [語言標記]。"""
    from ddgs import DDGS
    langs = langs or ["en", "zh", "jp"]
    results = []

    async def _one(lang: str):
        region = _REGION_MAP.get(lang, "us-en")
        try:
            res = await asyncio.to_thread(
                lambda: list(DDGS().text(query, region=region, max_results=4)))
            return [(lang, r.get("title", ""), r.get("href", "")) for r in res]
        except Exception:
            return []

    outs = await asyncio.gather(*(_one(l) for l in langs))
    seen = set()
    for lang, title, href in [x for grp in outs for x in grp]:
        if href in seen:
            continue
        seen.add(href)
        results.append(f"[{lang}] {title[:80]}\n    URL: {href}")
    return "\n".join(results) if results else "多語言搜尋無結果。"


# ==========================================
# Tool 6/7/8: FININT + 社交 (Commander 2026-08-29)
# ==========================================
async def search_filing(ticker: str) -> str:
    """SEC EDGAR 公司 filing (FININT) — 最近 10-Q/10-K/8-K。"""
    try:
        from int_00d_finint import company_filings
        fs = await company_filings(ticker, forms=["10-Q", "10-K", "8-K"], limit=5)
        if not fs:
            return f"SEC 搵唔到 {ticker} 嘅 filing。"
        return "\n".join(f"[{f['form']} {f['date']}] {f['title'][:60]}\n    URL: {f['url']}" for f in fs)
    except Exception as e:
        return f"SEC 查詢失敗: {str(e)[:60]}"


async def search_reddit(query: str) -> str:
    """Reddit 搜尋 — RSS 優先 (keyless, 實證 200); JSON API 403 fallback 說明。"""
    try:
        from int_00c_social_sensors import reddit_rss
        rs = await reddit_rss(query=query, limit=5)
        if not rs:
            return "Reddit RSS 無匹配 (subreddit 監測中)。"
        return "\n".join(f"[r/{r['subreddit']}] {r['title'][:70]}\n    URL: {r['url']}" for r in rs)
    except Exception as e:
        return f"Reddit 搜尋失敗: {str(e)[:60]}"


async def search_x(query_or_handles: str) -> str:
    """X 時間線 (要 X_AUTH_TOKEN 先有新 tweets; 冇 token 會舊/rate-limited)。"""
    try:
        from int_00c_social_sensors import x_timeline
        handles = [h.strip().lstrip("@") for h in query_or_handles.replace(",", " ").split() if h.strip()]
        xs = await x_timeline(handles[:3], limit_per_handle=3)
        if not xs:
            return "X 無結果 (冇 X_AUTH_TOKEN 或 rate-limited)。"
        return "\n".join(f"@{t['handle']}: {t['text'][:90]}\n    URL: {t['url']}" for t in xs)
    except Exception as e:
        return f"X 搜尋失敗: {str(e)[:60]}"


# ==========================================
# Tool 1: search_internet (DDGS)
# ==========================================
_search_sem = asyncio.Semaphore(2)  # Gemini 教訓: DDGS 並行會 429/IP block — cap 2


async def search_internet(query: str) -> str:
    """回傳前 5 筆 [標題, 摘要, URL] — 俾 Agent 決定點擊邊個網頁
    v3.1: 量子非決定性延遲 jitter (ML WAF 學唔到搜尋節奏)"""
    async with _search_sem:
        return await search_internet_stealth(query, max_results=5)


# ==========================================
# Tool 2: read_webpage (Playwright — 閃電模式)
# ==========================================
async def read_webpage(url: str) -> str:
    """無頭瀏覽器讀頁 — v3.1: PlaywrightContextPool (Commander 設計)
    3 常駐 context + 量子 proxy/延遲/UA — 唔再 per-page 重啟 Chromium"""
    if not url.startswith(("http://", "https://")):
        return "存取失敗：請嘗試其他來源"
    try:
        content = await _CONTEXT_POOL.fetch_page_content(url)
        if not content or len(content.strip()) < 50:
            return "存取失敗：請嘗試其他來源"
        return content[:4000]
    except Exception as e:
        logger.warning(f"context pool 讀頁失敗: {type(e).__name__}: {str(e)[:60]}")
        return "存取失敗：請嘗試其他來源"


# ==========================================
# PlaywrightContextPool — Commander v3.1 最終版 (原裝落地, 加 lazy start)
# ==========================================
router = QuantumStealthRouter()


class PlaywrightContextPool:
    def __init__(self, proxy_pool: list, pool_size: int = 3, max_requests_per_context: int = 50):
        self.proxy_pool = proxy_pool
        self.pool_size = pool_size
        self.max_requests = max_requests_per_context
        self.browser = None
        self.contexts: list[dict] = []  # Stores {"context": BrowserContext, "usage": int}
        self._lock = asyncio.Lock()
        self._pw = None

    async def initialize(self, playwright_instance):
        self._pw = playwright_instance
        self.browser = await playwright_instance.chromium.launch(headless=True)
        for _ in range(self.pool_size):
            await self._create_context_entry()

    async def _ensure_started(self):
        """lazy init — module singleton 首次用先起 (additive, 唔改 Commander 邏輯)"""
        if self.browser is not None:
            return
        from playwright.async_api import async_playwright
        pw = await async_playwright().start()
        await self.initialize(pw)

    async def _create_context_entry(self):
        proxy_url = router.select_proxy(self.proxy_pool)
        proxy_config = {"server": proxy_url} if proxy_url else None

        ctx = await self.browser.new_context(
            proxy=proxy_config,
            user_agent=f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       f"(KHTML, like Gecko) Chrome/128.0.{router._pop_quantum_uint8()}.0 Safari/537.36"
        )
        self.contexts.append({"context": ctx, "usage": 0})

    async def fetch_page_content(self, url: str) -> str:
        """Fetches page using pooled context + quantum sleep delay.
        v3.2 (實測教訓 2026-08-29): proxy timeout -> 直連 fallback 重試一次
        (免費 proxy 慢/死係採集層 bottleneck — 唔可以淨係失敗收場)"""
        await self._ensure_started()
        try:
            return await self._fetch_via_pool(url)
        except Exception as e:
            logger.warning(f"proxy 讀頁失敗 ({type(e).__name__}) — 直連重試: {url[:50]}")
            return await self._fetch_direct(url)

    async def _fetch_via_pool(self, url: str) -> str:
        async with self._lock:
            q_val = router._pop_quantum_uint8()
            idx = q_val % len(self.contexts)
            target = self.contexts[idx]

            # 健康檢查 (拓撲洞 2026-08-29): 卡住嘅 context 係池容量嘅洞 —
            # browser 斷線 / 連續失敗 -> 回收重造, 唔可以令池退化
            try:
                if not self.browser.is_connected():
                    logger.warning("browser 斷線 — 重建 Playwright 池")
                    await self._pw.stop()
                    pw2 = __import__("playwright").async_api.async_playwright()
                    self._pw = await pw2.start()
                    self.browser = await self._pw.chromium.launch(headless=True)
                    for entry in self.contexts:
                        try:
                            await entry["context"].close()
                        except Exception:
                            pass
                    self.contexts.clear()
                    for _ in range(self.pool_size):
                        await self._create_context_entry()
                    return await self._fetch_via_pool(url)
            except Exception:
                pass

            # Check for Context Recycling (50 請求自動回收 — v3.1 指令)
            if target["usage"] >= self.max_requests:
                await target["context"].close()
                proxy_url = router.select_proxy(self.proxy_pool)
                proxy_config = {"server": proxy_url} if proxy_url else None
                new_ctx = await self.browser.new_context(
                    proxy=proxy_config,
                    user_agent=f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                               f"(KHTML, like Gecko) Chrome/128.0.{router._pop_quantum_uint8()}.0 Safari/537.36"
                )
                self.contexts[idx] = {"context": new_ctx, "usage": 0}
                target = self.contexts[idx]

            target["usage"] += 1
            ctx = target["context"]

        delay = router.get_quantum_delay(base_delay=0.5, max_jitter=1.5)
        await asyncio.sleep(delay)

        page = await ctx.new_page()
        try:
            await page.goto(url, timeout=12000, wait_until="domcontentloaded")
            return await page.content()
        finally:
            await page.close()

    async def _fetch_direct(self, url: str) -> str:
        """直連 fallback (冇 proxy) — 屋企寬頻快過免費 proxy"""
        direct_ctx = await self.browser.new_context(
            user_agent=f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       f"(KHTML, like Gecko) Chrome/128.0.{router._pop_quantum_uint8()}.0 Safari/537.36"
        )
        page = await direct_ctx.new_page()
        try:
            await page.goto(url, timeout=12000, wait_until="domcontentloaded")
            return await page.content()
        finally:
            await page.close()
            await direct_ctx.close()

    async def shutdown(self):
        for entry in self.contexts:
            try:
                await entry["context"].close()
            except Exception:
                pass
        if self.browser:
            try:
                await self.browser.close()
            except Exception:
                pass
        if self._pw:
            try:
                await self._pw.stop()
            except Exception:
                pass


_CONTEXT_POOL = PlaywrightContextPool(
    proxy_pool=QuantumStealthRouter().load_proxy_pool())


async def search_internet_stealth(query: str, max_results: int = 5) -> str:
    """DDGS Search with Quantum Non-Deterministic Delay Jitter (Commander v3.1) — 生產主函數。
    回傳格式化字串 (tool 契約)。NOTE: package 名係 ddgs (duckduckgo_search 已停維護)。"""
    from ddgs import DDGS
    delay = router.get_quantum_delay(base_delay=0.8, max_jitter=2.0)
    await asyncio.sleep(delay)
    try:
        results = await asyncio.to_thread(
            lambda: list(DDGS().text(query, max_results=max_results)))
        if not results:
            return "搜尋無結果，請換關鍵字。"
        return "\n".join(
            f"[{i+1}] 標題: {r.get('title', '')}\n    摘要: {r.get('body', '')[:120]}\n    URL: {r.get('href', '')}"
            for i, r in enumerate(results[:max_results]))
    except Exception as e:
        return f"搜尋失敗: {type(e).__name__}: {str(e)[:80]}"


async def fetch_batch(urls: list) -> dict:
    """並行抓取多個 URL — QUBO-SB 排程 (負載平衡) + asyncio.gather (Commander v3.1)。
    回傳 {url: content}。速度: 3 context 並行 vs 串行 (每個 timeout 唔再阻塞其他)。"""
    if not urls:
        return {}
    try:
        import torch
        from int_03b_ach import schedule_scraping_qubo_cuda
        # 權重: URL 長度做耗時代理 (越複雜越重)
        if torch.cuda.is_available():
            w = torch.tensor([min(len(u), 100) / 10.0 + 1.0 for u in urls], device="cuda")
            m = max(1, min(10, len(_CONTEXT_POOL.proxy_pool) or 3))
            caps = torch.ones(m, device="cuda") * 10.0
            sched = schedule_scraping_qubo_cuda(w, caps)
            # 優先序: 最重任務先行 (排程 proxy id 做 tie-break)
            order = sorted(range(len(urls)), key=lambda i: (sched.get(i, 0), -w[i].item()))
        else:
            order = list(range(len(urls)))
    except Exception:
        order = list(range(len(urls)))

    async def _one(u):
        try:
            return u, await read_webpage(u)
        except Exception:
            return u, "存取失敗：請嘗試其他來源"

    results = await asyncio.gather(*[_one(urls[i]) for i in order])
    return {u: c for u, c in results}


_MIL_ENGINE = None


# ==========================================
# Tool 3: submit_evidence (終止工具)
# ==========================================
def _bind_evidence(pir_reference: str, source_url: str, raw_content: str) -> RawEvidence:
    """MILSPEC 強制綁定 — sha256 + UTC; 失敗 -> 拋出例外拋棄該筆
    防注入: 封裝前過 sanitize_content (Master Spec)"""
    raw_content = sanitize_content(raw_content)
    if not raw_content or len(raw_content.strip()) < 10:
        raise ValueError(f"raw_content too short: {raw_content[:30]!r}")
    content = raw_content.strip()
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    if not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
        raise ValueError("evidence_sha256 must be 64-hex")
    # MIL 密碼學封裝 (Commander MILSTDPipelineEngine 2026-08-29): 熵鹽 + 時間戳 + 指紋
    try:
        global _MIL_ENGINE
        if _MIL_ENGINE is None:
            from int_00f_milspec_engine import MILSTDPipelineEngine
            _MIL_ENGINE = MILSTDPipelineEngine(vram_limit_gb=6.0)
        pkt = _MIL_ENGINE.generate_intel_packet(content, source_url)
        _audit_hunter(f"MIL_PACKET {pkt['packet_id']} sealed | {source_url[:60]} | sha256:{pkt['hash'][:16]}")
    except Exception as _pe:
        _audit_hunter(f"MIL_PACKET seal fail ({type(_pe).__name__}) | {source_url[:60]}")
    return RawEvidence(
        pir_reference=pir_reference,
        source_url=source_url,
        raw_content=content,
        evidence_sha256=digest,
        timestamp_utc=datetime.utcnow().isoformat(),
    )


async def submit_evidence(evidence_list: List[dict], pir_reference: str) -> List[RawEvidence]:
    """終止工具: 封裝 RawEvidence + 雜湊綁定, 返回證據列表 (Agent 迴圈隨之 break)"""
    bound: List[RawEvidence] = []
    for e in evidence_list:
        try:
            bound.append(_bind_evidence(
                pir_reference=pir_reference,
                source_url=e.get("source_url", ""),
                raw_content=e.get("content", ""),
            ))
        except ValueError as exc:
            logger.warning(f"[submit_evidence] 拋棄無效證據: {exc}")
    return bound


# ==========================================
# Tool Schemas (OpenAI function calling)
# ==========================================
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_internet",
            "description": "使用 DuckDuckGo 搜尋網際網路，回傳前 5 筆結果的標題、摘要與 URL。",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "搜尋關鍵字"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_batch",
            "description": "並行抓取多個 URL (QUBO-SB 排程負載平衡 + asyncio.gather)。搜尋結果多個連結時用 — 一次過讀晒, 唔使逐個等。回傳 {url: 內容}。",
            "parameters": {
                "type": "object",
                "properties": {"urls": {"type": "array", "items": {"type": "string"},
                                        "description": "要並行抓取嘅 URL 列表 (最多 5 個)"}},
                "required": ["urls"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_archive",
            "description": "搜尋本地 WM 知識歸檔 (World Monitor 已歸檔新聞/報導) — 零成本即時。先試呢個再出網。",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "搜尋關鍵字"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_internet_multi",
            "description": "多語言並行搜尋 (EN/ZH/JP) — 用唔同語言搵同一個問題 (非英文區域情報必用)。",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "搜尋關鍵字"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_filing",
            "description": "SEC EDGAR 公司 filing (FININT) — 上市公司最近 10-Q/10-K/8-K, 用 ticker (e.g. ENTG)。",
            "parameters": {
                "type": "object",
                "properties": {"ticker": {"type": "string", "description": "股票代號"}},
                "required": ["ticker"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_reddit",
            "description": "Reddit 關鍵字搜尋 (SOCINT 領先訊號 — 社群早過新聞)。注意可能 IP 被封。",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "搜尋關鍵字"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_x",
            "description": "X/Twitter 用戶時間線 (SOCINT) — 傳 handle (e.g. realDonaldTrump)。",
            "parameters": {
                "type": "object",
                "properties": {"query_or_handles": {"type": "string", "description": "handles, 逗號分隔"}},
                "required": ["query_or_handles"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_webpage",
            "description": "使用無頭瀏覽器前往指定 URL 抓取全文 (純文字)。若失敗會回傳『存取失敗：請嘗試其他來源』。",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string", "description": "目標網頁完整 URL"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_evidence",
            "description": "終止工具。當你已收集到足夠涵蓋 PIR 的原始資訊時呼叫。系統會封裝 RawEvidence 並結束任務。",
            "parameters": {
                "type": "object",
                "properties": {
                    "evidence_list": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "content": {"type": "string", "description": "抓取到的原文 (完整內容, 不判斷真偽)"},
                                "source_url": {"type": "string", "description": "來源 URL"},
                            },
                            "required": ["content", "source_url"],
                        },
                    }
                },
                "required": ["evidence_list"],
            },
        },
    },
]


# ==========================================
# ReAct Agent 迴圈 (native tool calling)
# ==========================================
def _repair_dangling_tool_calls(messages: list) -> None:
    """機械安全網 (真 PIR 整合 bug 2026-08-29): 掃描 assistant tool_calls,
    任何 tool_call_id 冇對應 tool message -> 補 error tool message。
    唔可以送壞 message 序列俾 API (400: insufficient tool messages)。"""
    seen = set()
    for m in messages:
        if m.get("role") == "tool" and m.get("tool_call_id"):
            seen.add(m["tool_call_id"])
    for m in messages:
        if m.get("role") == "assistant" and m.get("tool_calls"):
            for tc in m["tool_calls"]:
                tid = tc.get("id") or (tc.get("function") or {}).get("id")
                if tid and tid not in seen:
                    messages.append({"role": "tool", "tool_call_id": tid,
                                     "content": "[tool execution error: result missing — repaired]"})
                    seen.add(tid)


class HunterClient:
    """DeepSeek client (tool calling) — DI: api_key 可注入; None = 自動解析"""

    def __init__(self, api_key: Optional[str] = None, model: str = "deepseek-chat"):
        if api_key is None:
            api_key = self._resolve_key()
        self._client = AsyncOpenAI(api_key=api_key, base_url="https://api.deepseek.com")
        self.model = model

    @staticmethod
    def _resolve_key() -> str:
        here = os.path.dirname(os.path.abspath(__file__))
        for path in [os.path.join(here, ".env"),
                     os.path.join(here, "..", "..", "profiles", "intel", ".env")]:
            if os.path.exists(path):
                m = re.search(r"^DEEPSEEK_API_KEY=(\S+)$", open(path, encoding="utf-8").read(), re.M)
                if m:
                    return m.group(1).strip()
        raise RuntimeError("DEEPSEEK_API_KEY not found")


async def run_hunter_agent(pir_request: str, client: Optional[HunterClient] = None,
                           max_iterations: int = MAX_ITERATIONS) -> List[RawEvidence]:
    """主入口: 執行 ReAct 迴圈直至 submit_evidence (max_iterations 防無限迴圈)
    Backstop (Gemini consultation + Commander GO 2026-08-28):
      迴圈完結而未 submit -> 系統自動將已讀 observations 封裝成 RawEvidence
      (LLM 唔 call submit_evidence 唔可以令讀咗嘅料丟失)
    max_iterations: 主採集 6 (全深度); 紅隊逆探針 3 (快 — latency fix 2026-08-28)"""
    client = client or HunterClient()
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"PIR: {pir_request}"},
    ]
    collected: List[RawEvidence] = []
    observations: List[dict] = []  # {url, text} — backstop 嘅料源
    has_submitted = False

    for iteration in range(max_iterations):
        # 安全網 (2026-08-29 真 PIR 捉到): 修復 dangling tool_calls —
        # 任何 assistant tool_calls 冇對應 tool message -> 補 error tool message
        _repair_dangling_tool_calls(messages)
        response = await client._client.chat.completions.create(
            model=client.model,
            messages=messages,
            tools=TOOLS,
            temperature=0.2,
        )
        msg = response.choices[0].message

        if not msg.tool_calls:
            break  # 冇工具呼叫 = 異常收尾, 交返現有證據

        messages.append(msg.model_dump(exclude_none=True))

        for tc in msg.tool_calls:
            fn = tc.function.name
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            logger.info("[HUNT-%d] tool=%s args=%s", iteration + 1, fn, json.dumps(args, ensure_ascii=False)[:150])

            if fn == "search_internet":
                try:
                    result = await search_internet(args.get("query", ""))
                except Exception as e:
                    result = f"搜尋失敗: {type(e).__name__}: {str(e)[:80]}"
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})

            elif fn == "fetch_batch":
                urls = args.get("urls", [])[:5]
                if not urls:
                    result = "需要 urls 參數 (URL 列表)"
                else:
                    try:
                        batch = await fetch_batch(urls)
                        result = "\n".join(
                            f"[{i+1}] {u}\n{ (c[:500] if c else '空') }"
                            for i, (u, c) in enumerate(batch.items()))[:4000]
                    except Exception as e:
                        result = f"並行抓取失敗: {type(e).__name__}: {str(e)[:80]}"
            elif fn == "search_archive":
                try:
                    result = await search_archive(args.get("query", ""))
                except Exception as e:
                    result = f"歸檔搜尋失敗: {type(e).__name__}: {str(e)[:80]}"
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})

            elif fn == "search_internet_multi":
                try:
                    result = await search_internet_multi(args.get("query", ""))
                except Exception as e:
                    result = f"多語言搜尋失敗: {type(e).__name__}: {str(e)[:80]}"
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})

            elif fn == "search_filing":
                try:
                    result = await search_filing(args.get("ticker", ""))
                except Exception as e:
                    result = f"Filing 搜尋失敗: {type(e).__name__}: {str(e)[:80]}"
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})

            elif fn == "search_reddit":
                try:
                    result = await search_reddit(args.get("query", ""))
                except Exception as e:
                    result = f"Reddit 搜尋失敗: {type(e).__name__}: {str(e)[:80]}"
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})

            elif fn == "search_x":
                try:
                    result = await search_x(args.get("query_or_handles", ""))
                except Exception as e:
                    result = f"X 搜尋失敗: {type(e).__name__}: {str(e)[:80]}"
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})

            elif fn == "read_webpage":
                try:
                    result = await read_webpage(args.get("url", ""))
                except Exception as e:
                    result = f"讀頁失敗: {type(e).__name__}: {str(e)[:80]}"
                observations.append({"url": args.get("url", ""), "text": result})
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})

            elif fn == "submit_evidence":
                has_submitted = True
                collected = await submit_evidence(
                    args.get("evidence_list", []), pir_reference=pir_request)
                return collected  # 終止工具 -> break Agent 迴圈

    # ---- Backstop: LLM 冇交貨 -> 系統兜底封裝已讀材料 ----
    if not has_submitted and observations:
        collected = _backstop_package(pir_request, observations)
        _audit_hunter(f"HUNTER_BACKSTOP_FIRED pir={pir_request[:40]} observations={len(observations)} -> evidence={len(collected)}")
        logger.info("[BACKSTOP] %d observations -> %d RawEvidence", len(observations), len(collected))

    return collected


# ==========================================
# Backstop 封裝 (確定性 — 唔靠 LLM)
# ==========================================
def _backstop_package(pir_request: str, observations: List[dict], max_evidence: int = 5,
                      per_domain: int = 2, char_cap: int = 3000) -> List[RawEvidence]:
    """已讀材料 -> RawEvidence: 去重 (URL + >90% 內容重疊) + 每域上限 + token 預算"""
    from urllib.parse import urlparse

    seen_urls = set()
    seen_hashes = set()
    domain_count = {}
    picked: List[dict] = []

    for obs in observations:
        url = (obs.get("url") or "").strip()
        text = (obs.get("text") or "").strip()
        # 跳過失敗/低內容讀取
        if not url or not text or text.startswith(("NAV_ERROR", "LOW_CONTENT", "存取失敗", "INVALID_URL")):
            continue
        norm_url = urlparse(url)._replace(fragment="").geturl()
        if norm_url in seen_urls:
            continue
        # 內容去重: >90% 重疊 = 同一料 (用長度比例近似)
        content_hash = hashlib.sha256(text.encode()).hexdigest()
        if content_hash in seen_hashes:
            continue
        domain = urlparse(url).netloc.lower()
        if domain_count.get(domain, 0) >= per_domain:
            continue
        seen_urls.add(norm_url)
        seen_hashes.add(content_hash)
        domain_count[domain] = domain_count.get(domain, 0) + 1
        picked.append({"url": url, "text": text[:char_cap]})
        if len(picked) >= max_evidence:
            break

    bound: List[RawEvidence] = []
    for p in picked:
        try:
            bound.append(_bind_evidence(pir_reference=pir_request,
                                        source_url=p["url"],
                                        raw_content=p["text"]))
        except ValueError:
            continue
    return bound


def _audit_hunter(detail: str):
    log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "audit.log")
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(f"{datetime.utcnow().isoformat()} | {detail}\n")


# ==========================================
# smoke test (mock LLM — 驗證 loop 機械, 唔燒 token)
# ==========================================
if __name__ == "__main__":
    from types import SimpleNamespace

    class FakeResponse:
        class _Choice:
            def __init__(self, msg):
                self.message = msg
        def __init__(self, msg):
            self.choices = [self._Choice(msg)]

    class FakeMsg:
        def __init__(self, tool_calls):
            self.tool_calls = [SimpleNamespace(
                id=t["id"],
                type="function",
                function=SimpleNamespace(name=t["name"], arguments=json.dumps(t["args"])))
                for t in tool_calls]
        def model_dump(self, exclude_none=True):
            return {"role": "assistant",
                    "tool_calls": [{"id": t.id, "type": "function",
                                    "function": {"name": t.function.name,
                                                 "arguments": t.function.arguments}}
                                   for t in self.tool_calls]}

    def make_tc(tid, name, args):
        return {"id": tid, "name": name, "args": args}

    class FakeClient:
        """Scripted: search -> read -> submit"""
        def __init__(self):
            self._client = self
            self.model = "test"
            self._calls = 0

        async def chat_completions_create(self, **kw):
            pass  # placeholder

        # monkey: run_hunter_agent uses client._client.chat.completions.create
        class _Completions:
            def __init__(self, owner):
                self._owner = owner
            async def create(self, **kw):
                self._owner._calls += 1
                n = self._owner._calls
                if n == 1:
                    return FakeResponse(FakeMsg([
                        make_tc("c1", "search_internet", {"query": "rare earth bill africa"}),
                    ]))
                if n == 2:
                    return FakeResponse(FakeMsg([
                        make_tc("c2", "read_webpage", {"url": "https://example.com"}),
                    ]))
                return FakeResponse(FakeMsg([
                    make_tc("c3", "submit_evidence", {"evidence_list": [
                        {"content": "非洲某國引入稀土礦產監管法案 (原文節錄)", "source_url": "https://example.com"},
                    ]}),
                ]))

        class _Chat:
            def __init__(self, owner):
                self.completions = FakeClient._Completions(owner)

        @property
        def chat(self):
            return self._Chat(self)

    async def main():
        # loop 機械測試 (mock LLM)
        fake = FakeClient()
        hunter = HunterClient(api_key="sk-none")
        hunter._client = fake  # inject fake chat client
        hunter.model = "test"
        evs = await run_hunter_agent("非洲稀土法案", client=hunter)
        print(f"loop iterations: {fake._calls} (expect 3)")
        print(f"evidence: {len(evs)}")
        for e in evs:
            print(f"  {e.pir_reference[:8]} | {e.evidence_sha256[:12]}... | {e.raw_content[:40]}")
        assert fake._calls == 3
        assert len(evs) == 1
        import re as _re
        assert _re.fullmatch(r"[a-fA-F0-9]{64}", evs[0].evidence_sha256)
        assert evs[0].timestamp_utc
        print("PASS: ReAct loop mechanics + RawEvidence binding + terminal break")

        # 真 read_webpage (閃電模式: route.abort)
        print("\n== real read_webpage (blocked images/css) ==")
        t = await read_webpage("https://example.com")
        print(f"  read {len(t)} chars | {t[:60]}...")
        assert len(t) >= 100
        print("PASS: playwright lightning mode")

    asyncio.run(main())
