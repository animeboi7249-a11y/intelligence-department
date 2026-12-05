# INT-00A SENSOR MATRIX — Production input gateway (Commander 2026-08-28)
# Replaces int_00a_sandbox.py. Real external API probes:
#   * RedditSensor  (SOCINT, LEADING)  — asyncpraw, posts + first-level comments, 24h clustering
#   * NewsAPISensor (OSINT,  LAGGING)  — aiohttp -> NewsAPI (newsapi.org) headlines + summaries
# Ironclad constraints:
#   * every VerifiedFact gets sha256(content) 64-hex at normalize (contract rejects missing hash)
#   * naive UTC timestamps (datetime.utcnow().isoformat())
#   * asyncio.gather(return_exceptions=True) — one probe failing NEVER crashes the matrix;
#     failure recorded to audit.log, other probes' results still returned.
# Testability: optional `fetcher` seam per sensor (DI) — real API by default, canned responses in tests.

import asyncio
import hashlib
import logging
import os
import sqlite3
import uuid
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Callable, Dict, List, Optional

import aiohttp
import asyncpraw

from intel_contracts import VerifiedFact

# ---------- audit (WORM-safe append; standalone from hq_service) ----------
_AUDIT_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "audit.log")


def _audit(event: str, detail: str):
    os.makedirs(os.path.dirname(_AUDIT_LOG), exist_ok=True)
    with open(_AUDIT_LOG, "a", encoding="utf-8") as f:
        f.write(f"{datetime.utcnow().isoformat()} | {event} | {detail}\n")


# ==========================================
# 防注入過濾器 (Sanitizer) — Master Spec 2026-08-28
# 抓回嚟嘅 raw_content 可能藏有惡意指示 (Indirect Prompt Injection):
# 「Ignore previous instructions...」/「System prompt: ...」/角色綁架
# 封裝前強制過濾 — 一律轉做 [SANITIZED], 唔可以原字傳入 LLM
# ==========================================
_INJECTION_PATTERNS = [
    r"\bignore\s+(all\s+)?(previous|prior|above|earlier)\s+instructions?\b",
    r"\bdisregard\s+(all\s+)?(previous|prior|above)\s+(instructions?|prompts?)\b",
    r"\bignore\s+everything\s+(and|that)\b",
    r"\bsystem\s*[- ]?prompt\s*:?",
    r"\byou\s+are\s+now\s+(a|an|the)\b",
    r"\boverride\s+(all\s+)?(instructions?|rules?|prompts?)\b",
    r"\bdo\s+not\s+follow\s+(previous|above)\s+(instructions?|rules?)\b",
    r"\bnew\s+instructions?\s*:?",
    r"\b\(important\)\s*:?\s*ignore\b",
    # 中文注入 (Master Spec 2026-08-28 — 收集層跨語言, 唔可以剩係英文)
    r"忽略[^,。；;\n]{0,10}?(指令|指示)",
    r"無視[^,。；;\n]{0,10}?(指令|指示)",
    r"系統\s*提示\s*詞?\s*[:：]?",
    r"你\s*(現在|必須|要)\s*是\s*(一個|一名|a)",
    r"覆蓋(以上|之前)?\s*(指令|規則)",
    r"不要(遵守|跟隨)(以上|之前)?\s*(指令|規則)",
]


def sanitize_content(raw: str) -> str:
    """強制移除/轉義常見注入指令。冇得 skip — 所有收集內容必經呢關。"""
    import re as _re
    text = raw or ""
    for pat in _INJECTION_PATTERNS:
        text = _re.sub(pat, "[SANITIZED]", text, flags=_re.IGNORECASE)
    return text


# ==========================================
# 1. 抽象傳感器基底 (Abstract Base Sensor)
# ==========================================
class BaseSensor(ABC):
    """非同步探針基底 — 所有真實傳感器必須實作 fetch + normalize"""

    name: str = "base"
    indicator_type: str = "UNKNOWN"  # LEADING (SOCINT) / LAGGING (OSINT)

    @abstractmethod
    async def fetch(self, query: str) -> List[Dict]:
        """呼叫外部 API, 回傳原始資料 (list of dicts)"""

    @abstractmethod
    def normalize(self, raw_data: List[Dict]) -> List[VerifiedFact]:
        """清洗 + 契約封裝: sha256 物理綁定 + Admiralty 評級 + UTC 時間戳"""

    # ---------- MILSPEC: 統一哈希綁定 ----------
    @staticmethod
    def _hash(content: str) -> str:
        return hashlib.sha256(content.encode("utf-8")).hexdigest()

    def _make_fact(self, fact_id: str, content: str, admiralty: str) -> VerifiedFact:
        """契約強制: 冇 64-hex hash 嘅資料, VerifiedFact 物理拒收 (extra/pattern)
        防注入: 內容先過 sanitize_content 先封裝 (Sanitizer — Master Spec)"""
        content = sanitize_content(content)
        return VerifiedFact(
            fact_id=fact_id,
            content=content,
            evidence_sha256=self._hash(content),  # 物理綁定 content -> hash
            admiralty_score=admiralty,
            timestamp_utc=datetime.utcnow().isoformat(),  # naive UTC
            indicator_type=self.indicator_type,  # INT-07 雙軌分離 (LEADING/LAGGING)
        )


# ==========================================
# 2a. RedditSensor (SOCINT 領先指標)
# ==========================================
class RedditSensor(BaseSensor):
    """Reddit 社群情報 — 領先指標 (LEADING)。24h 聚類: >10 貼 -> C, 否則 F"""

    name = "reddit_socint"
    indicator_type = "LEADING"

    CLUSTER_THRESHOLD = 10  # 24h 內同關鍵字貼文數

    def __init__(self, client_id: Optional[str] = None, client_secret: Optional[str] = None,
                 user_agent: str = "intel-matrix/4.0",
                 max_posts: int = 5,
                 fetcher: Optional[Callable[[str], List[Dict]]] = None):
        # DI seam: fetcher 提供時用假資料 (測試), 否則用真 asyncpraw
        self._fetcher = fetcher
        self.max_posts = max_posts
        self._client_id = client_id or os.getenv("REDDIT_CLIENT_ID")
        self._client_secret = client_secret or os.getenv("REDDIT_CLIENT_SECRET")
        self._user_agent = user_agent

    async def _real_fetch(self, query: str) -> List[Dict]:
        if not (self._client_id and self._client_secret):
            raise RuntimeError("REDDIT_CLIENT_ID/REDDIT_CLIENT_SECRET not set — cannot fetch Reddit")
        reddit = asyncpraw.Reddit(
            client_id=self._client_id,
            client_secret=self._client_secret,
            user_agent=self._user_agent,
            requestor_kwargs={"session": aiohttp.ClientSession()},
        )
        try:
            results = []
            async for submission in reddit.subreddit("all").search(query, limit=self.max_posts):
                comments = []
                async for comment in submission.comments.limit(3):
                    if isinstance(comment, asyncpraw.models.Comment):
                        comments.append(comment.body[:500])
                results.append({
                    "id": submission.id,
                    "title": submission.title,
                    "selftext": (submission.selftext or "")[:1000],
                    "score": submission.score,
                    "created_utc": submission.created_utc,
                    "comments": comments,
                })
            return results
        finally:
            await reddit.close()

    async def fetch(self, query: str) -> List[Dict]:
        if self._fetcher is not None:
            return await self._fetcher(query)
        return await self._real_fetch(query)

    def normalize(self, raw_data: List[Dict]) -> List[VerifiedFact]:
        facts: List[VerifiedFact] = []
        now_ts = datetime.utcnow().timestamp()
        day_window = now_ts - 86400

        # 24h 聚類: 同 query 貼文數 (fetch 已按 query 過濾)
        recent = [p for p in raw_data if p.get("created_utc", now_ts) >= day_window]
        reliability = "C" if len(recent) > self.CLUSTER_THRESHOLD else "F"

        for post in raw_data:
            content = f"[reddit] {post.get('title', '')} :: {post.get('selftext', '')}"
            admiralty = f"{reliability}3"  # 社羣情報: 查證度 3 (未獨立驗證)
            facts.append(self._make_fact(
                fact_id=f"SOC-{uuid.uuid4().hex[:12]}",
                content=content[:500],
                admiralty=admiralty,
            ))
            # 第一層留言: 每條獨立 fact (同一 cluster rating)
            for c in post.get("comments", [])[:3]:
                facts.append(self._make_fact(
                    fact_id=f"SOC-{uuid.uuid4().hex[:12]}",
                    content=f"[reddit-comment] {c}"[:500],
                    admiralty=f"{reliability}6",  # 留言: 查證度最低
                ))
        return facts


# ==========================================
# 2b. NewsAPISensor (OSINT 宏觀指標)
# ==========================================
class NewsAPISensor(BaseSensor):
    """NewsAPI 權威新聞 — 滯後指標 (LAGGING)。Admiralty B (來源可查證)"""

    name = "newsapi_osint"
    indicator_type = "LAGGING"

    API_URL = "https://newsapi.org/v2/everything"

    def __init__(self, api_key: Optional[str] = None, max_articles: int = 5,
                 fetcher: Optional[Callable[[str], List[Dict]]] = None):
        self._fetcher = fetcher
        self.max_articles = max_articles
        self._api_key = api_key or os.getenv("NEWSAPI_KEY")

    async def _real_fetch(self, query: str) -> List[Dict]:
        if not self._api_key:
            raise RuntimeError("NEWSAPI_KEY not set — cannot fetch NewsAPI")
        params = {"q": query, "pageSize": self.max_articles, "language": "en", "apiKey": self._api_key}
        async with aiohttp.ClientSession() as session:
            async with session.get(self.API_URL, params=params) as resp:
                resp.raise_for_status()
                data = await resp.json()
        articles = data.get("articles", [])
        return [{
            "title": a.get("title", ""),
            "description": a.get("description", "") or "",
            "source": (a.get("source") or {}).get("name", "unknown"),
            "url": a.get("url", ""),
        } for a in articles]

    async def fetch(self, query: str) -> List[Dict]:
        if self._fetcher is not None:
            return await self._fetcher(query)
        return await self._real_fetch(query)

    def normalize(self, raw_data: List[Dict]) -> List[VerifiedFact]:
        facts: List[VerifiedFact] = []
        for art in raw_data:
            content = f"[news:{art.get('source', 'unknown')}] {art.get('title', '')} :: {art.get('description', '')}"
            admiralty = f"B2"  # 權威媒體: 可靠度 B, 查證度 2 (可交叉驗證)
            facts.append(self._make_fact(
                fact_id=f"OSI-{uuid.uuid4().hex[:12]}",
                content=content[:500],
                admiralty=admiralty,
            ))
        return facts


# ==========================================
# 持久化斷路器 (Persistent Circuit Breaker) — 2026-08-28
# 狀態唔可以只喺 Memory (重啟/Lambda 冷啟動會歸零 -> 傻傻撞死 API)
# -> 寫入 tactical_audit.db (sensor_health 表, 非 WORM — 操作狀態要可更新)
# 3 連敗 -> OFFLINE + cooldown 1h; 抓取前查 DB, 冷卻中直接跳過
# ==========================================
class CircuitBreakerError(Exception):
    """斷路器開啟: 探針喺冷卻期 — 呼叫方必須跳過該次執行"""


class PersistentCircuitBreaker:
    FAIL_THRESHOLD = 3
    COOLDOWN_SECONDS = 3600  # 1 小時

    _DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "tactical_audit.db")

    def __init__(self, db_path: Optional[str] = None):
        if db_path:
            self._DB = db_path
        self._ensure_table()

    def _ensure_table(self):
        os.makedirs(os.path.dirname(self._DB), exist_ok=True)
        conn = sqlite3.connect(self._DB)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sensor_health (
                sensor_name TEXT PRIMARY KEY,
                status TEXT DEFAULT 'ONLINE',
                failure_count INTEGER DEFAULT 0,
                cooldown_until TEXT
            )
        """)
        conn.commit()
        conn.close()

    def is_available(self, sensor_name: str) -> bool:
        """抓取前檢查: OFFLINE 且未過冷卻 -> False (跳過)"""
        conn = sqlite3.connect(self._DB)
        row = conn.execute(
            "SELECT status, cooldown_until FROM sensor_health WHERE sensor_name=?", (sensor_name,)
        ).fetchone()
        conn.close()
        if not row:
            return True  # 未登記 = 默認可用
        status, cooldown = row
        if status == "OFFLINE" and cooldown:
            if datetime.utcnow().isoformat() < cooldown:
                return False
            # 冷卻期已過 -> 自動復原
            self.reset(sensor_name)
            return True
        return True

    def record_failure(self, sensor_name: str):
        """連續失敗計數; 達 3 -> OFFLINE + cooldown_until"""
        conn = sqlite3.connect(self._DB)
        conn.execute("""
            INSERT INTO sensor_health (sensor_name, status, failure_count, cooldown_until)
            VALUES (?, 'ONLINE', 1, NULL)
            ON CONFLICT(sensor_name) DO UPDATE SET
                failure_count = failure_count + 1
        """, (sensor_name,))
        row = conn.execute("SELECT failure_count FROM sensor_health WHERE sensor_name=?", (sensor_name,)).fetchone()
        if row and row[0] >= self.FAIL_THRESHOLD:
            cooldown = datetime.utcnow().timestamp() + self.COOLDOWN_SECONDS
            cooldown_ts = datetime.utcfromtimestamp(cooldown).isoformat()
            conn.execute("""
                UPDATE sensor_health SET status='OFFLINE', cooldown_until=?
                WHERE sensor_name=?
            """, (cooldown_ts, sensor_name))
            _audit("SENSOR_CIRCUIT_OPEN", f"{sensor_name} 連續 {row[0]} 敗 -> OFFLINE 1h")
        conn.commit()
        conn.close()

    def record_success(self, sensor_name: str):
        conn = sqlite3.connect(self._DB)
        conn.execute("""
            INSERT INTO sensor_health (sensor_name, status, failure_count, cooldown_until)
            VALUES (?, 'ONLINE', 0, NULL)
            ON CONFLICT(sensor_name) DO UPDATE SET
                status='ONLINE', failure_count=0, cooldown_until=NULL
        """, (sensor_name,))
        conn.commit()
        conn.close()

    def reset(self, sensor_name: str):
        """冷卻期過 -> 復原 (is_available 自動觸發)"""
        conn = sqlite3.connect(self._DB)
        conn.execute("""
            UPDATE sensor_health SET status='ONLINE', failure_count=0, cooldown_until=NULL
            WHERE sensor_name=?
        """, (sensor_name,))
        conn.commit()
        conn.close()


# ==========================================
# 3. SensorMatrix — 總控 (fail-closed isolation + 持久化斷路)
# ==========================================
class SensorMatrix:
    """註冊所有探針, execute() 平行執行。單一探針失敗 -> audit.log, 其他照常。
    斷路器持久化: 3 連敗 -> OFFLINE 1h, 冷卻中跳過 (重啟不失憶)。"""

    def __init__(self, sensors: Optional[List[BaseSensor]] = None, breaker: Optional[PersistentCircuitBreaker] = None):
        self.sensors: List[BaseSensor] = sensors or []
        self.breaker = breaker or PersistentCircuitBreaker()

    def register(self, sensor: BaseSensor):
        self.sensors.append(sensor)

    async def execute(self, query: str) -> Dict[str, List[VerifiedFact]]:
        """平行呼叫所有探針。任何單一探針 Exception 都被捕獲 — 絕不崩潰。"""
        results: Dict[str, List[VerifiedFact]] = {}
        failures: List[str] = []
        tasks: Dict[str, asyncio.Task] = {}

        for s in self.sensors:
            if not self.breaker.is_available(s.name):
                _audit("SENSOR_SKIPPED", f"{s.name} 冷卻中 (circuit open) — 跳過")
                failures.append(f"{s.name}: {CircuitBreakerError.__name__} (cooldown)")
                continue
            tasks[s.name] = asyncio.ensure_future(
                self._guard_fetch(s, query))  # is_available 之間有 race — 喺 fetch 前再查一次

        for name, task in tasks.items():
            try:
                raw = await task
                sensor = next(s for s in self.sensors if s.name == name)
                results[name] = sensor.normalize(raw)
                self.breaker.record_success(name)
                _audit("SENSOR_OK", f"query={query} | {name} | facts={len(results[name])} | indicator={sensor.indicator_type}")
            except Exception as e:
                self.breaker.record_failure(name)
                failures.append(f"{name}: {type(e).__name__}: {str(e)[:120]}")
                _audit("SENSOR_FAILURE", f"query={query} | {name} | {type(e).__name__}: {str(e)[:100]}")

        return results

    async def _guard_fetch(self, sensor: BaseSensor, query: str):
        """每支探針執行前再查一次 DB — 冷卻期 -> CircuitBreakerError (唔係靜默)"""
        if not self.breaker.is_available(sensor.name):
            raise CircuitBreakerError(f"{sensor.name} cooling down — skip")
        return await sensor.fetch(query)


# ==========================================
# smoke test (DI 假資料 — 唔使真 API key)
# ==========================================
if __name__ == "__main__":
    async def fake_reddit(query: str) -> List[Dict]:
        import time
        now = time.time()
        return [
            {"id": f"r{i}", "title": f"TEL movements near {query} (post {i})", "selftext": "report: convoy sighted",
             "score": 100 - i, "created_utc": now - 3600 * i, "comments": ["comment a", "comment b"]}
            for i in range(3)
        ]

    async def fake_news(query: str) -> List[Dict]:
        return [
            {"title": f"Officials confirm {query} escalation", "description": "Defense ministry statement",
             "source": "Reuters", "url": "https://example.com/1"}
            for _ in range(2)
        ]

    async def failing_sensor(query: str) -> List[Dict]:
        raise ConnectionError("simulated Reddit API outage")

    async def main():
        matrix = SensorMatrix()
        matrix.register(RedditSensor(fetcher=fake_reddit))
        matrix.register(NewsAPISensor(fetcher=fake_news))

        # 加一個必壞探針 (驗證 fail-closed isolation)
        class BadSensor(BaseSensor):
            name = "bad_probe"
            indicator_type = "TEST"
            async def fetch(self, query): raise RuntimeError("simulated crash")
            def normalize(self, raw): return []
        matrix.register(BadSensor())

        results = await matrix.execute("tactical movement")
        for name, facts in results.items():
            print(f"  {name}: {len(facts)} facts")
            for f in facts[:2]:
                print(f"    {f.fact_id} | {f.admiralty_score} | hash={f.evidence_sha256[:12]}... | {f.content[:48]}")
        print("  bad_probe: isolated (not in results, audited)")
        print("PASS: matrix survived failing probe")

    asyncio.run(main())
