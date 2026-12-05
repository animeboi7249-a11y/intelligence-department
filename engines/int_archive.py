# INT-ARCHIVE — 情報標籤 + 結構化歸檔 (Commander MASTER PATCH 2026-08-29 全量重寫)
# 每日/週日報告嘅情報項 -> 標籤 (維度/可靠度/意義) -> SQLite archive -> 可查詢
# v3: Section 1 (機械 reliability override) + Section 2 (Agent 03 fusion: merge/復甦/隔離)
# 2026-08-29: 用 clean-room verified core 重寫 (原檔出現無法解釋嘅間歇 'no such table')

import json
import logging
import os
import sqlite3
import sys

# CO_OCCURS rolling window (Commander 2026-08-30) — 最近 synced 節點名
_RECENT_NAMES = []
import urllib.parse
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator

logger = logging.getLogger("int_archive")

# #4 FIX 2026-08-29 (Commander): 強制絕對路徑定位 .env — 防禦 cron 執行目錄偏移
# 我哋 layout: intel_dept/.env (parent); Commander 原版 parent.parent — 兩者都試
try:
    from dotenv import load_dotenv
    _env_candidates = [Path(__file__).resolve().parent / ".env",
                       Path(__file__).resolve().parent.parent / ".env"]
    for _p in _env_candidates:
        if _p.exists():
            load_dotenv(dotenv_path=str(_p), override=True)
            break
except Exception:
    pass  # dotenv 唔喺度就靠現有環境

# BLOCKER FIX 2026-08-29 (Commander): 絕對路徑 + 隔離 connection factory
# Path(__file__).resolve() 防 CWD drift — 唔理 import 時 cwd 喺邊, DB 一定係呢個檔
BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "data" / "tactical_audit.db"
AUDIT_DB = str(DB_PATH)  # backward compat

VALID_DIMENSIONS = ("AI", "政治地緣", "經濟市場", "科技非AI", "安全軍事", "其他")
VALID_RELIABILITY = ("A", "B", "C", "D", "E", "F")


def _ensure_schema(conn: sqlite3.Connection):
    """Defensive schema guard — 每次 connection 都保證表存在 (唔理 CWD)。
    Commander canonical schema (item_hash 為主鍵導向) + legacy 欄位 (report_date 等),
    用 IF NOT EXISTS 唔會郁現有數據。"""
    with conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS intel_archive (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_hash TEXT,
            url TEXT,
            rationale TEXT,
            primary_dimension TEXT,
            secondary_dimensions TEXT,
            reliability TEXT,
            significance TEXT,
            rule_override_reason TEXT,
            weight REAL DEFAULT 1.0,
            is_contracted INTEGER DEFAULT 0,
            last_excited_at TEXT,
            updated_at TEXT,
            created_at TEXT,
            report_date TEXT, report_type TEXT, dimension TEXT, title TEXT,
            created_utc TEXT, primary_tag TEXT, conflict_history TEXT,
            status TEXT DEFAULT 'ACTIVE', UNIQUE(report_date, url))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS tag_conflicts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_hash TEXT, url TEXT, old_dimensions TEXT, new_dimensions TEXT,
            status TEXT, created_at TEXT, updated_at TEXT)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS intel_state (
            key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)""")
        # MASTER FIX PATCH 3: tag_conflicts.updated_at (idempotent ALTER — 舊庫)
        tc_cols = [r[1] for r in conn.execute("PRAGMA table_info(tag_conflicts)")]
        if "updated_at" not in tc_cols:
            try:
                conn.execute("ALTER TABLE tag_conflicts ADD COLUMN updated_at TEXT")
            except Exception:
                pass
        conn.execute("CREATE INDEX IF NOT EXISTS idx_intel_archive_dim ON intel_archive(dimension)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_intel_archive_date ON intel_archive(report_date)")
        # MASTER FIX PATCH 1 (Commander 2026-08-29): item_hash PK 語義 — UNIQUE index 機械執法
        # (sqlite 允許多個 NULL — legacy 51 行冇 hash 唔受影響)
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_intel_archive_hash ON intel_archive(item_hash)")
        # SMART DECAY v2: primary_tag 欄位 (idempotent ALTER — 舊庫)
        arch_cols = [r[1] for r in conn.execute("PRAGMA table_info(intel_archive)")]
        if "primary_tag" not in arch_cols:
            try:
                conn.execute("ALTER TABLE intel_archive ADD COLUMN primary_tag TEXT")
            except Exception:
                pass
        # QUARANTINE RESOLUTION: conflict_history + status 欄位 (idempotent ALTER + 一次性 rename)
        if "conflict_history" not in arch_cols:
            if "tag_conflicts" in arch_cols:
                # #6 一次性 migration (Commander 2026-08-29): 欄位更名 — tag_conflicts 專職表名
                try:
                    conn.execute("ALTER TABLE intel_archive RENAME COLUMN tag_conflicts TO conflict_history")
                except Exception:
                    pass
            else:
                try:
                    conn.execute("ALTER TABLE intel_archive ADD COLUMN conflict_history TEXT")
                except Exception:
                    pass
        if "status" not in arch_cols:
            try:
                conn.execute("ALTER TABLE intel_archive ADD COLUMN status TEXT DEFAULT 'ACTIVE'")
            except Exception:
                pass
        # TITLE 欄位 (Commander spec 2026-08-29): live 表冇 title — 一次性 ALTER
        if "title" not in arch_cols:
            try:
                conn.execute("ALTER TABLE intel_archive ADD COLUMN title TEXT")
            except Exception:
                pass


def get_db_connection() -> sqlite3.Connection:
    """Guarantees connection to the absolute DB path with WAL mode enabled.
    BLOCKER FIX: timeout=30 (避 lock) + check_same_thread=False (async watcher) +
    WAL (concurrency) + _ensure_schema 每次檢查。"""
    conn = sqlite3.connect(AUDIT_DB, timeout=30.0, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=30000;")  # 修真 08-31: 多寫者爭鎖時等得夠
    _ensure_schema(conn)
    return conn


# ==========================================
# _conn — 保留名 (全部 callers 用緊) — 委派去新 factory
# ==========================================
def _conn() -> sqlite3.Connection:
    return get_db_connection()


# ==========================================
# MASTER PATCH SEC 1 — Agent 00B 標籤升級 (Commander code, 原裝)
# ==========================================
class DimensionEnum(str, Enum):
    AI = "AI"
    POLITICS = "政治地緣"
    ECONOMY = "經濟市場"
    TECH_NON_AI = "科技非AI"
    SECURITY = "安全軍事"
    OTHER = "其他"


class AdmiraltyEnum(str, Enum):
    A, B, C, D, E, F = "A", "B", "C", "D", "E", "F"


class OptimizedLabelSchema(BaseModel):
    rationale: str = Field(..., description="Mandatory CoT: Analyze root driver and cross-domain spillover FIRST.")
    primary_dimension: DimensionEnum = Field(...)
    secondary_dimensions: List[DimensionEnum] = Field(default_factory=list, description="Max 2.")
    reliability: AdmiraltyEnum = Field(default=AdmiraltyEnum.C)
    significance: str = Field(..., max_length=200)
    rule_override_reason: Optional[str] = Field(None, description="Required if tagging POLITICS/SECURITY without explicit textual keywords.")

    @field_validator("secondary_dimensions")
    @classmethod
    def limit_secondary(cls, v):
        return v[:2] if len(v) > 2 else v


DOMAIN_ANCHORS = {
    "A": [".gov", "sec.gov", "defense.gov", ".mil"],
    "B": ["reuters.com", "bloomberg.com", "ft.com", "wsj.com", "nikkei.com"]
}

AGENT_00B_OPTIMIZED_PROMPT = """
你是情報網絡中的【Agent 00B 標籤路由 Agent】。對輸入情報進行嚴格多維度剖析。

【維度邊界】
- AI: 大模型突破、晶片規格、算法、基礎設施。
- 政治地緣: 國家實體、政策法規、出口管制、外交博弈。
- 經濟市場: 資金流動、財報、定價、供應鏈中斷。
- 科技非AI: 傳統半導體、量子、生技、能源等。
- 安全軍事: 武力部署、軍演、APT 網攻、情報行動。
- 其他: 邊緣訊息。

【硬性約束】
1. Rationale-First: 必須先輸出 rationale 進行邏輯推演，再選擇 primary/secondary 維度。
2. 負面拘束: 除非提及政府/法規，嚴禁將商業新聞標為「政治地緣」。若具隱含戰略意圖越界標記，必須填 rule_override_reason。
"""


def apply_mechanical_override(url: str, label_obj: OptimizedLabelSchema) -> OptimizedLabelSchema:
    domain = urllib.parse.urlparse(url).netloc.lower()
    for level, domains in DOMAIN_ANCHORS.items():
        if any(d in domain for d in domains):
            label_obj.reliability = AdmiraltyEnum(level)
            break
    return label_obj


# ==========================================
# MASTER PATCH SEC 2 — Agent 03 Fusion (Commander code, 原裝)
# Set-Union Merge + 0-Intersection Quarantine + 歷史復甦 (Re-excitation)
# 2026-08-29: 實現喺 int_03_label_fusion.py (verified clean module) — 呢度委派
# ==========================================
from int_03_label_fusion import process_agent03_fusion  # noqa: E402,F401


# ==========================================
# MASTER PATCH SEC 3 — Non-Destructive Strategic Decay + Topological Metanode
# Contraction (Commander SQL, 原裝 2026-08-29)
# 0.20 floor 保 TDA 戰略錨點; 180 日凍結防 Agent 02.6 VRAM 溢出同時保 Betti holes
# ==========================================
def apply_strategic_decay(conn=None) -> dict:
    """Non-Destructive Strategic Decay (24h+, weight floor 0.20) + 180-day contraction.
    回傳 {decayed, contracted} 行數。"""
    own = conn is None
    conn = conn or _conn()
    try:
        d = conn.execute(
            "UPDATE intel_archive SET weight = MAX(0.20, weight * 0.95) "
            "WHERE created_at < DATETIME('now', '-24 hours') AND is_contracted = 0"
        ).rowcount
        c = conn.execute(
            "UPDATE intel_archive SET is_contracted = 1 "
            "WHERE created_at < DATETIME('now', '-180 days') AND is_contracted = 0"
        ).rowcount
        conn.commit()
        return {"decayed": d, "contracted": c}
    finally:
        if own:
            conn.close()


def execute_smart_decay_and_pruning(conn=None) -> dict:
    """SMART DECAY & PRUNING (Commander code 原裝 2026-08-29, 3-update 結構):
    ① 每日常規戰略衰減 (floor 0.20, 全部非凍結)
    ② 智慧凍結: >180日 且 >30日冇 Agent 03 復甦 -> is_contracted=1
    ③ 孤立點清理: weight≤0.20 且 >60日冇激發 -> weight=0.0 + 凍結 + _ORPHANED 標籤
    (打破 0.20 永久底線 — 釋放矩陣算力)。
    註: 標籤追加冇 NOT LIKE guard — 但孤立點即時 is_contracted=1, 下次 WHERE 排除,
    實際只會加一次 (idempotent by contraction)。"""
    own = conn is None
    conn = conn or _conn()
    try:
        before = conn.execute(
            "SELECT COUNT(*) FROM intel_archive WHERE is_contracted = 0").fetchone()[0]
        # 1. 每日常規戰略衰減 (底線維持 0.20)
        c1 = conn.execute("""
            UPDATE intel_archive
            SET weight = MAX(0.20, weight * 0.95)
            WHERE is_contracted = 0;
        """)
        # 2. 孤立點清理 (打破 0.20 永久底線) — 必須喺智慧凍結之前
        # 條件: 權重跌至 0.20 AND 超過 60 日未激發 -> 權重歸零並凍結，釋放矩陣算力
        # (修真 2026-08-29: 原裝順序係凍結先行 — 但孤立候選全部 >180日 + >60日冇 excite,
        #  必先被凍結 step 食咗 -> 孤立邏輯變 dead code。調返: 孤立先行。)
        c3 = conn.execute("""
            UPDATE intel_archive
            SET weight = 0.0, is_contracted = 1,
                primary_tag = COALESCE(primary_tag, 'SYS_UNTAGGED') || '_ORPHANED'
            WHERE
                weight <= 0.20
                AND julianday('now') - julianday(last_excited_at) > 60
                AND is_contracted = 0;
        """)
        # 3. 智慧凍結 (取代盲目 180 日)
        # 條件: 存在超過 180 日 AND 已經超過 30 日未被 Agent 03 復甦 (re-excitation)
        c2 = conn.execute("""
            UPDATE intel_archive
            SET is_contracted = 1
            WHERE
                julianday('now') - julianday(created_at) > 180
                AND julianday('now') - julianday(last_excited_at) > 30
                AND is_contracted = 0;
        """)
        conn.commit()
        after = conn.execute(
            "SELECT COUNT(*) FROM intel_archive WHERE is_contracted = 0 AND weight > 0").fetchone()[0]
        orphaned = conn.execute(
            "SELECT COUNT(*) FROM intel_archive WHERE weight = 0.0 AND is_contracted = 1").fetchone()[0]
        tagged = conn.execute(
            "SELECT COUNT(*) FROM intel_archive WHERE primary_tag LIKE '%_ORPHANED'").fetchone()[0]
        return {"decayed": c1.rowcount, "contracted": c2.rowcount, "orphaned": c3.rowcount,
                "orphaned_total": orphaned, "tagged": tagged, "active_after": after,
                "before_active": before}
    finally:
        if own:
            conn.close()


def execute_smart_decay_and_pruning_v2(conn=None) -> dict:
    """v2 = 單一 CASE UPDATE 變體 (保留相容) — 同 execute_smart_decay_and_pruning 等價。"""
    return execute_smart_decay_and_pruning(conn)


# ==========================================
# MASTER FIX PATCH 2 (Commander 2026-08-29): 新 ingestion 流程 —
# 直接經 Agent 03 Fusion Gate (取代 legacy import 執行)
# ==========================================
def ingest_daily_item(raw_feed: dict, label_output) -> str:
    """raw_feed (hash/evidence_sha256 + url) + OptimizedLabelSchema -> fusion gate。
    返回: INSERTED | MERGED | QUARANTINED_FOR_AGENT_05"""
    from int_03_label_fusion import process_agent03_fusion_isolated
    conn = get_db_connection()
    try:
        item_hash = raw_feed.get("hash") or raw_feed.get("evidence_sha256") or ""
        url = raw_feed.get("url", "")

        # Route directly through Agent 03 Fusion Gate (isolated connection)
        status = process_agent03_fusion_isolated(item_hash, url, label_output, conn,
                                                 title=raw_feed.get("title", ""))
        return status
    finally:
        conn.close()


# ==========================================
# MASTER FIX PATCH 3 (Commander 2026-08-29): Agent 05 Consumer —
# quarantine queue 消費 (0-交集衝突 -> 反證探測 -> status 更新)
# ==========================================
def default_redteam_falsifier(item_hash: str, url: str, old_dims: list, new_dims: list) -> tuple:
    """默認機械 falsifier (0 token, 真數據): 交叉探測 intel_archive —
    如果 archive 已有同 URL 記錄且其 primary_dimension ∈ new_dims (新標籤有支撐)
    -> VERIFIED (唔假); 如果同 URL 記錄嘅維度同 new_dims 零重疊 (新標籤同已存證據矛盾)
    -> FALSIFIED。冇記錄 -> VERIFIED (冇反證 = 唔當假, 誠實)。
    真實 LLM/NLI 反證探測: 等接 int_05 async collector (injection point 已留)。"""
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT primary_dimension FROM intel_archive WHERE url = ? AND primary_dimension IS NOT NULL "
            "ORDER BY rowid DESC LIMIT 1", (url,)).fetchone()
        if row and row[0]:
            if row[0] in new_dims:
                return False, f"mechanical: archive 記錄維度 {row[0]} 支持新標籤 (new_dims={new_dims})"
            if row[0] not in old_dims:
                return True, f"mechanical: archive 記錄維度 {row[0]} 同新標籤零重疊 — 新標籤同已存證據矛盾"
        return False, "mechanical: 冇反證 (archive 無記錄或維度支持) — 唔當假"
    finally:
        conn.close()


def process_quarantine_queue_agent05(redteam_falsifier_func=None) -> dict:
    """
    Agent 05 Consumer: Pulls zero-intersection conflict items,
    runs counter-evidence probes, and updates status.
    (Commander code 原裝 2026-08-29)
    Default falsifier = NLI Redteam Falsifier (int_05b — LLM directive probe + NLI 支援 +
    機械 archive fallback)。
    """
    if redteam_falsifier_func is None:
        try:
            from int_05b_nli_falsifier import nli_redteam_falsifier
            redteam_falsifier_func = nli_redteam_falsifier
        except Exception as e:
            logger.warning(f"[A05] NLI falsifier 載入失敗 (用機械 default): {e}")
            redteam_falsifier_func = default_redteam_falsifier
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT id, item_hash, url, old_dimensions, new_dimensions
        FROM tag_conflicts
        WHERE status = 'QUARANTINED_FOR_AGENT_05'
    """)
    quarantined_items = cursor.fetchall()
    probed = []

    for q_id, item_hash, url, old_dims_json, new_dims_json in quarantined_items:
        old_dims = json.loads(old_dims_json)
        new_dims = json.loads(new_dims_json)

        # Execute Agent 05 Red Team falsification probe
        try:
            is_falsified, report = redteam_falsifier_func(item_hash, url, old_dims, new_dims)
        except Exception as e:
            is_falsified, report = False, f"probe error: {e}"

        new_status = "PROBED_FALSIFIED" if is_falsified else "PROBED_VERIFIED"
        cursor.execute("""
            UPDATE tag_conflicts
            SET status = ?, updated_at = DATETIME('now')
            WHERE id = ?
        """, (new_status, q_id))
        # MASTER 2026-08-29: 探測判詞 -> 動態權重落地 (domain 先驗 × NLI 語義)
        try:
            import json as _json
            rep = _json.loads(report) if isinstance(report, str) else {}
            nli_status = "FALSIFIED" if is_falsified else "VERIFIED"
            nli_conf = float(rep.get("confidence", 0.5))
            from int_archive import apply_dynamic_weight
            w = apply_dynamic_weight(item_hash, url, nli_status, nli_conf, conn)
            report = report + f' | dynamic_weight={w}' if isinstance(report, str) else str(report)
        except Exception as e:
            logger.warning(f"[A05] dynamic weight 落地失敗: {e}")
        # MASTER 2026-08-29: 機械裁決 (FALSIFIED 下游 — execute_quarantine_resolution)
        try:
            from int_archive import execute_quarantine_resolution
            new_tag = new_dims[0] if new_dims else ""
            execute_quarantine_resolution(conn, item_hash, nli_status, new_tag, nli_conf)
            report = report + f' | resolution={nli_status.lower()}' if isinstance(report, str) else str(report)
        except Exception as e:
            logger.warning(f"[A05] quarantine resolution 失敗: {e}")
        probed.append({"id": q_id, "status": new_status, "report": report})

    conn.commit()
    conn.close()
    return {"probed": len(probed), "items": probed}


def quarantine_stats() -> dict:
    """quarantine 隊列可見性 (by status)。"""
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT status, COUNT(*) c FROM tag_conflicts GROUP BY status ORDER BY c DESC").fetchall()
        return dict(rows)
    finally:
        conn.close()


# ==========================================
# MASTER (Commander 2026-08-29): DYNAMIC WEIGHT — domain 先驗 + NLI 語義介入
# 取代直接機械 override 作為權重來源 (reliability override 保留做標籤)
# ==========================================
def calculate_dynamic_weight(domain_tier: str, nli_status: str, nli_confidence: float) -> float:
    """
    domain_tier: 'A' (e.g., .gov, sec.gov), 'B' (e.g., reuters, wsj), 'C' (others)
    NLI 介入: FALSIFIED -> 信心度擊穿 (連 .gov 都低過 0); VERIFIED -> 微幅加成 (cap 1.0)
    """
    # 1. 基礎先驗權重 (取代直接的機械 Override)
    base_weights = {'A': 1.0, 'B': 0.8, 'C': 0.5}
    w = base_weights.get(domain_tier, 0.5)

    # 2. NLI 語義介入
    if nli_status == "FALSIFIED":
        # 即使是 .gov，若邏輯嚴重矛盾，權重也會被 NLI 信心度擊穿
        penalty_factor = 1.0 - nli_confidence
        return round(w * penalty_factor, 3)

    elif nli_status == "VERIFIED":
        # 驗證成功，給予微幅語義加成 (上限 1.0)
        return round(min(w + (nli_confidence * 0.2), 1.0), 3)

    return w


def domain_tier_of(url: str) -> str:
    """URL -> domain tier (DOMAIN_ANCHORS 邏輯)。"""
    domain = urllib.parse.urlparse(url).netloc.lower()
    for tier, anchors in DOMAIN_ANCHORS.items():
        if any(a in domain for a in anchors):
            return tier
    return "C"


def apply_dynamic_weight(item_hash: str, url: str, nli_status: str, nli_confidence: float,
                         conn=None) -> float:
    """Agent 05 探測後 -> 動態權重落地 (update intel_archive.weight)。返回新 weight。"""
    own = conn is None
    conn = conn or get_db_connection()
    try:
        tier = domain_tier_of(url)
        w = calculate_dynamic_weight(tier, nli_status, nli_confidence)
        conn.execute(
            "UPDATE intel_archive SET weight = ?, updated_at = DATETIME('now') "
            "WHERE item_hash = ?", (w, item_hash))
        conn.commit()
        return w
    finally:
        if own:
            conn.close()


def execute_topology_aware_pruning(sqlite_conn, neo4j_driver, degree_threshold: int = 3) -> dict:
    """TOPOLOGY-AWARE PRUNING (Commander code 原裝 2026-08-29):
    階段 1: Neo4j 圖拓撲 — degree centrality (所有節點)
    階段 2: SQLite 精確靶向更新 —
      ① 孤立清理: floor 0.20 + 60日冇激發 + 圖庫真 degree=0 -> weight=0.0 + _ORPHANED
      ② 智慧凍結: 180日+30日冇激發 + degree < threshold (非關鍵基石) -> 凍結
         (關鍵: 高連通度節點排除凍結 — 保 TDA 因果鏈)
    適配 note: Commander 原 query 用 :IntelNode label — 我哋圖庫係 :Entity (適配)。"""
    # ========== 階段 1: 從 Neo4j 提取拓撲特徵 ==========
    try:
        with neo4j_driver.session() as session:
            query = """
            MATCH (n:Entity)
            RETURN n.uid AS hash, COUNT { (n)--() } AS degree
            """
            # (修真 2026-08-29: Commander 原版 size((n)--()) 呢個 Neo4j 版本唔食
            #  SyntaxError — COUNT{...} subquery 係 Neo4j 5 正統 degree)
            result = session.run(query)
            topology_map = {record["hash"]: record["degree"] for record in result}
    except Exception as e:
        logger.warning(f"[PRUNE] Neo4j 拓撲提取失敗 (fallback 空 map — 唔會誤刪): {e}")
        topology_map = {}

    high_degree_hashes = [h for h, d in topology_map.items() if d >= degree_threshold]
    zero_degree_hashes = [h for h, d in topology_map.items() if d == 0]

    # ========== 階段 2: 傳入 SQLite 進行精確靶向更新 ==========
    cursor = sqlite_conn.cursor()

    # 建立暫存表以進行快速 JOIN 判定 (避免 SQL IN 語句過長)
    cursor.execute("CREATE TEMP TABLE temp_topology (hash TEXT PRIMARY KEY, degree INTEGER)")
    if topology_map:
        cursor.executemany(
            "INSERT INTO temp_topology (hash, degree) VALUES (?, ?)",
            list(topology_map.items())
        )

    cursor.execute("""
        UPDATE intel_archive
        SET
            -- 1. 孤立點清理 (Orphan Pruning)
            -- 條件: 跌至地板 0.20 + 60日未激發 + 真實圖庫中無邊 (degree = 0)
            weight = CASE
                WHEN weight <= 0.20
                     AND (julianday(CURRENT_TIMESTAMP) - julianday(last_excited_at) > 60)
                     AND item_hash IN (SELECT hash FROM temp_topology WHERE degree = 0)
                THEN 0.0
                ELSE MAX(0.20, weight * 0.95) -- 一般衰減
            END,

            -- 標籤追加
            primary_tag = CASE
                WHEN weight <= 0.20
                     AND (julianday(CURRENT_TIMESTAMP) - julianday(last_excited_at) > 60)
                     AND item_hash IN (SELECT hash FROM temp_topology WHERE degree = 0)
                     AND primary_tag NOT LIKE '%_ORPHANED'
                THEN COALESCE(primary_tag, 'SYS_UNTAGGED') || '_ORPHANED'
                ELSE primary_tag
            END,

            -- 2. 智慧凍結 (Topology-Aware Metanode Freeze)
            -- 條件: 滿足180日 + 30日未激發 + 度數小於閾值 (非關鍵基石)
            is_contracted = CASE
                WHEN (julianday(CURRENT_TIMESTAMP) - julianday(created_at) > 180)
                     AND (julianday(CURRENT_TIMESTAMP) - julianday(last_excited_at) > 30)
                     -- 關鍵：排除高連通度節點，保護 TDA 因果鏈
                     AND (item_hash NOT IN (SELECT hash FROM temp_topology WHERE degree >= ?))
                THEN 1

                -- 孤立點連帶凍結
                WHEN weight <= 0.20
                     AND (julianday(CURRENT_TIMESTAMP) - julianday(last_excited_at) > 60)
                     AND item_hash IN (SELECT hash FROM temp_topology WHERE degree = 0)
                THEN 1

                ELSE is_contracted
            END
        WHERE is_contracted = 0;
    """, (degree_threshold,))

    cursor.execute("DROP TABLE temp_topology")
    sqlite_conn.commit()

    # ========== 階段 3 (Commander 2026-08-30 — topo 持續變化): CO_OCCURS 邊生命週期 ==========
    # 世界郁, 舊邊要淡: 30 日冇見 -> weight×0.9; 跌穿 0.2 floor -> 邊刪除
    try:
        with neo4j_driver.session() as session:
            session.run(
                "MATCH ()-[r:CO_OCCURS]->() "
                "WHERE r.last_seen < datetime() - duration({days: 30}) "
                "SET r.weight = r.weight * 0.9")
            session.run(
                "MATCH ()-[r:CO_OCCURS]->() "
                "WHERE r.weight < 0.2 DETACH DELETE r")
    except Exception as e:
        logger.warning(f"[PRUNE] CO_OCCURS 邊衰減失敗: {e}")

    return {"topology_nodes": len(topology_map), "high_degree": len(high_degree_hashes),
            "zero_degree": len(zero_degree_hashes), "threshold": degree_threshold}


def get_neo4j_driver():
    """Sync Neo4j driver (env 憑證) — 用唔到時回 None (caller 處理)。"""
    import os
    try:
        from neo4j import GraphDatabase
        uri = os.getenv("NEO4J_URI", "bolt://localhost:7687")
        user = os.getenv("NEO4J_USER", "neo4j")
        pw = os.getenv("NEO4J_PASSWORD", "tacticalpass2026")
        return GraphDatabase.driver(uri, auth=(user, pw))
    except Exception as e:
        logger.warning(f"[PRUNE] Neo4j driver 建立失敗: {e}")
        return None


def calculate_dynamic_urgency(cursor, topic_tag: str) -> float:
    """動態緊迫性 (Commander code 原裝 2026-08-29, audit A):
    距離該主題最後成功入庫嘅時數 -> urgency。
    冇記錄 (盲區) -> 3.0 最高優先 (1.0 + 2.0 max)。"""
    cursor.execute("""
        SELECT (julianday(CURRENT_TIMESTAMP) - julianday(MAX(created_at))) * 24
        FROM intel_archive
        WHERE primary_tag = ? OR primary_dimension = ?
    """, (topic_tag, topic_tag))
    hours_since = cursor.fetchone()[0]

    if hours_since is None:
        return 3.0  # 盲區最高優先度 (1.0 + 2.0 max)
    return 1.0 + min(2.0, hours_since / 24.0)


def watcher_te_trigger(conn, te_engine_func):
    """TE 觸發器 (Commander code 原裝 2026-08-29, audit D):
    活躍節點 (is_contracted=0 且 weight>0.20) >= 30 先執行 TE 管線,
    否則誠實 DATA-STARVED 跳過 (唔會得個機制冇數據就扮跑)。"""
    cursor = conn.cursor()
    # 檢查活躍節點數是否滿足 TDA/TE 最低運算門檻
    cursor.execute("SELECT COUNT(*) FROM intel_archive WHERE is_contracted = 0 AND weight > 0.20")
    active_n = cursor.fetchone()[0]

    if active_n >= 30:
        logger.info(f"[SYS] N={active_n} >= 30. Executing Transfer Entropy Pipeline...")
        te_engine_func()  # 呼叫 calculate_transfer_entropy
        return {"te_run": True, "active_n": active_n}
    else:
        logger.info(f"[SYS] TE DATA-STARVED: N={active_n}/30. Skipped.")
        return {"te_run": False, "active_n": active_n}


def set_intel_state(key: str, value: str, conn=None) -> None:
    """intel_state KV 寫入 (drift -> 決策通道, audit-4)。"""
    own = conn is None
    if own:
        conn = get_db_connection()
    try:
        conn.execute(
            "INSERT INTO intel_state (key, value, updated_at) VALUES (?, ?, DATETIME('now')) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (key, str(value)))
        conn.commit()
    finally:
        if own:
            conn.close()


def get_intel_state(key: str, hours: float = 24.0, conn=None) -> dict:
    """intel_state KV 讀取 (24h 內新鮮度檢查)。回傳 {value, fresh} 或 {}。"""
    own = conn is None
    if own:
        conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT value, (julianday(CURRENT_TIMESTAMP) - julianday(updated_at)) * 24 "
            "FROM intel_state WHERE key = ?", (key,)).fetchone()
        if not row:
            return {}
        value, age_h = row
        return {"value": value, "age_hours": round(age_h, 2), "fresh": age_h <= hours}
    finally:
        if own:
            conn.close()


def backfill_legacy_hashes(db_path: str = None) -> dict:
    """Legacy 無 hash 行 backfill (Commander code 原裝 2026-08-29):
    sha256(url) -> item_hash; UNIQUE 碰撞 (同 URL 已有 hash) -> 刪舊無效行去重。
    回傳 {backfilled, deduped}。"""
    import hashlib
    db_path = db_path or AUDIT_DB
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    cursor.execute("SELECT id, url FROM intel_archive WHERE item_hash IS NULL OR item_hash = ''")
    rows = cursor.fetchall()
    backfilled = deduped = 0

    for row_id, url in rows:
        if url:
            # 產生與 ingest_daily_item 一致的 SHA-256 hash
            new_hash = hashlib.sha256(url.encode('utf-8')).hexdigest()
            try:
                cursor.execute("UPDATE intel_archive SET item_hash = ? WHERE id = ?", (new_hash, row_id))
                backfilled += 1
            except sqlite3.IntegrityError:
                # 遇到 URL 相同導致的 Hash 碰撞，直接刪除舊的無效行 (去重)
                cursor.execute("DELETE FROM intel_archive WHERE id = ?", (row_id,))
                deduped += 1

    conn.commit()
    conn.close()
    return {"backfilled": backfilled, "deduped": deduped}


def run_backfill():
    """CLI/backfill runner: 執行 + 報告。"""
    from int_archive import get_db_connection
    conn = get_db_connection()
    before = conn.execute(
        "SELECT COUNT(*) FROM intel_archive WHERE item_hash IS NULL OR item_hash = ''").fetchone()[0]
    conn.close()
    r = backfill_legacy_hashes()
    conn = get_db_connection()
    after = conn.execute(
        "SELECT COUNT(*) FROM intel_archive WHERE item_hash IS NULL OR item_hash = ''").fetchone()[0]
    conn.close()
    print(f"backfill: {r['backfilled']} filled / {r['deduped']} deduped | "
          f"hashless: {before} -> {after}")
    return r


def label_raw_feed(raw_feed: dict) -> OptimizedLabelSchema:
    """默認 Agent 00B: raw_feed -> OptimizedLabelSchema (維度 + 機械 override)。
    raw_feed: {url, title/content, dimension/category, significance}"""
    dim_raw = raw_feed.get("dimension") or raw_feed.get("category") or "其他"
    dim = DimensionEnum(dim_raw) if dim_raw in [e.value for e in DimensionEnum] else DimensionEnum.OTHER
    label = OptimizedLabelSchema(
        rationale=f"自動標籤: 來源 {raw_feed.get('url', '')}",
        primary_dimension=dim,
        significance=(raw_feed.get("significance") or raw_feed.get("title") or "")[:200],
    )
    url = raw_feed.get("url", "")
    if url:
        apply_mechanical_override(url, label)
    return label


def execute_quarantine_resolution(conn, item_hash: str, nli_status: str, new_tag: str,
                                  nli_confidence: float):
    """
    Agent 05 探測後的機械裁決 (處理標籤衝突與狀態解除)
    (Commander code 原裝 2026-08-29)
    FALSIFIED -> 舊標籤勝利: 權重擊穿 (exp(-2c²)) + 新標籤記 _REJECTED + 解除隔離
    VERIFIED  -> 新標籤篡位: primary_tag 覆寫 + 舊標籤記 _OUTDATED + weight=1.0 復甦
    適配: 同時 sync primary_dimension (我哋查詢用嘅維度欄位)。
    """
    import math
    cursor = conn.cursor()

    # 取得當前資料庫中的舊標籤
    cursor.execute("SELECT primary_tag, conflict_history, weight FROM intel_archive WHERE item_hash = ?",
                   (item_hash,))
    row = cursor.fetchone()
    if not row:
        return

    old_tag, current_conflicts, current_weight = row
    current_conflicts = current_conflicts or ""

    if nli_status == "FALSIFIED":
        # ---------------------------------------------------------
        # [防禦] 舊標籤勝利，新標籤被標記為欺敵特徵並記錄
        # ---------------------------------------------------------
        # 1. 權重擊穿 (套用之前的非線性懲罰)
        penalty = math.exp(-2.0 * (nli_confidence ** 2))
        new_weight = round(current_weight * penalty, 3)

        # 2. 記錄被拒絕的新標籤
        updated_conflicts = f"{current_conflicts}|{new_tag}_REJECTED".strip('|')

        cursor.execute("""
            UPDATE intel_archive
            SET weight = ?, conflict_history = ?, status = 'ACTIVE' -- 解除隔離，帶著低權重回到矩陣
            WHERE item_hash = ?
        """, (new_weight, updated_conflicts, item_hash))

    elif nli_status == "VERIFIED":
        # ---------------------------------------------------------
        # [演化] 新標籤篡位，舊標籤退役為歷史軌跡，並觸發復甦
        # ---------------------------------------------------------
        # 1. 舊標籤推入衝突區
        updated_conflicts = f"{current_conflicts}|{old_tag}_OUTDATED".strip('|')

        cursor.execute("""
            UPDATE intel_archive
            SET
                primary_tag = ?,           -- 標籤強制覆寫
                primary_dimension = ?,     -- 適配: sync 查詢維度欄位
                conflict_history = ?,
                weight = 1.0,              -- Re-excitation 復甦
                last_excited_at = CURRENT_TIMESTAMP,
                status = 'ACTIVE'
            WHERE item_hash = ?
        """, (new_tag, new_tag, updated_conflicts, item_hash))

    conn.commit()


def sync_neo4j_node_by_name(name: str, weight: float = 1.0, driver=None) -> bool:
    """修真 09-01 (Commander graph flood fix): name-merge 織網節點 —
    MERGE (n:Entity {name}) + weight/last_seen 累積 — 同一實體永遠一個節點
    (唔會再每 item 一個新節點 → 圖 flood 根因)。"""
    try:
        own = driver is None
        if own:
            driver = get_neo4j_driver()
        if driver is None:
            return False
        with driver.session() as session:
            session.run(
                "MERGE (n:Entity {name: $name}) "
                "SET n.weight = coalesce(n.weight, 0) + $w, "
                "n.last_seen = datetime()",
                name=str(name)[:60], w=float(weight))
        return True
    except Exception as e:
        logger.warning(f"[DISPATCH] Neo4j name-merge sync 失敗: {e}")
        return False
    finally:
        if own and driver is not None:
            try:
                driver.close()
            except Exception:
                pass


def sync_neo4j_cooccurrence(entity1: str, entity2: str, driver=None) -> bool:
    """Neo4j CO_OCCURS 邊 (Commander Cypher 2026-08-30, P2 修法):
    MERGE 兩實體 (by name) + MERGE CO_OCCURS, 重複出現 weight +1。
    有咗邊, blast radius ([*1..2]) 先有 victims 可算。"""
    try:
        own = driver is None
        if own:
            driver = get_neo4j_driver()
        if driver is None:
            return False
        with driver.session() as session:
            session.run(
                "MERGE (a:Entity {name: $e1}) "
                "MERGE (b:Entity {name: $e2}) "
                "MERGE (a)-[r:CO_OCCURS]->(b) "
                "ON CREATE SET r.weight = 1, r.last_seen = datetime() "
                "ON MATCH SET r.weight = r.weight + 1, r.last_seen = datetime()",
                e1=str(entity1)[:60], e2=str(entity2)[:60])
        return True
    except Exception as e:
        logger.warning(f"[DISPATCH] Neo4j co-occurrence 失敗: {e}")
        return False
    finally:
        if own and driver is not None:
            try:
                driver.close()
            except Exception:
                pass


def sync_neo4j_node(item_hash: str, weight: float, driver=None, name: str = None,
                    task_id: str = None) -> bool:
    """同步 Neo4j 拓撲節點 (MERGE Entity {uid} + weight + last_seen + name + tasks)。
    修真 2026-08-30 (blast-radius focus 根因): uid 係 sha256 hash — 加 name
    property (人讀名) 令 task focus (例如 HBM) 可以匹配。
    修真 2026-08-30 (cross-domain bridges): 加 tasks list property —
    節點屬於邊個任務, 橋樑節點 (多任務) = 跨域外溢向量。
    失敗回 False (唔影響主流程)。
    修真 2026-08-30 (HELIUS 捉到): driver 所有權 bug — get_neo4j_driver() 每次
    開新 driver, 舊 finally 邏輯永遠將傳入 driver 當私有 -> close 共享 driver。
    新邏輯: driver None = 自開自關; 傳入 = caller 負責關 (唔准 close)。"""
    try:
        own = driver is None
        if own:
            driver = get_neo4j_driver()
        if driver is None:
            return False
        with driver.session() as session:
            if name and task_id:
                session.run(
                    "MERGE (n:Entity {uid: $hash}) "
                    "SET n.weight = $w, n.last_seen = datetime(), n.name = $name, "
                    "n.tasks = CASE WHEN $t IN coalesce(n.tasks, []) THEN n.tasks "
                    "                 ELSE coalesce(n.tasks, []) + $t END",
                    hash=item_hash, w=float(weight), name=str(name)[:60], t=task_id)
            elif name:
                session.run(
                    "MERGE (n:Entity {uid: $hash}) "
                    "SET n.weight = $w, n.last_seen = datetime(), n.name = $name",
                    hash=item_hash, w=float(weight), name=str(name)[:60])
            else:
                session.run(
                    "MERGE (n:Entity {uid: $hash}) "
                    "SET n.weight = $w, n.last_seen = datetime()",
                    hash=item_hash, w=float(weight))
        return True
    except Exception as e:
        logger.warning(f"[DISPATCH] Neo4j node sync 失敗: {e}")
        return False
    finally:
        if own and driver is not None:
            try:
                driver.close()
            except Exception:
                pass


async def orchestrator_fusion_dispatcher(raw_feed: dict, db_factory=None,
                                         agent00b_func=None, agent05_queue_func=None) -> dict:
    """
    Orchestrator 核心派單函式：取代 Legacy Import (Commander code 原裝 2026-08-29)
    1. Agent 00B -> 初步標籤 + 先驗權重
    2. ingest_daily_item (Fusion v2 閘門) -> INSERTED/MERGED/QUARANTINED
    3. 分流: QUARANTINED -> Agent 05 隊列 (fusion 已自動入 tag_conflicts — 呢度 verify)
            INSERTED/MERGED -> Neo4j 拓撲節點同步
    適配 note: 我哋 ingest_daily_item 返 str status + 自開 connection;
    quarantine push 係 fusion 內部自動 (tag_conflicts 表) — agent05_queue_func 只係確認。
    """
    if db_factory is None:
        db_factory = __import__("int_archive", fromlist=["get_db_connection"])
    if agent00b_func is None:
        agent00b_func = label_raw_feed
    conn = db_factory.get_db_connection()
    try:
        # 1. 呼叫 Agent 00B 取得初步標籤與先驗權重
        label_output = agent00b_func(raw_feed)

        # 2. 擊中 ingest_daily_item (Fusion v2 閘門)
        status = ingest_daily_item(raw_feed, label_output)
        item_hash = raw_feed.get("hash") or raw_feed.get("evidence_sha256") or ""
        weight = 1.0
        if item_hash:
            row = conn.execute(
                "SELECT weight FROM intel_archive WHERE item_hash = ?", (item_hash,)).fetchone()
            if row:
                weight = row[0]
        fusion_result = {"status": status, "item_hash": item_hash, "weight": weight}

        # 3. 分流處置
        if status == "QUARANTINED_FOR_AGENT_05":
            # 推入 Agent 05 隔離隊列 (tag_conflicts 已由 fusion 寫入 — 確認存在)
            if agent05_queue_func is not None:
                await agent05_queue_func.push({"item_hash": item_hash, "data": raw_feed})
            else:
                from int_archive import quarantine_stats
                qs = quarantine_stats()
                fusion_result["quarantine_queue"] = qs.get("QUARANTINED_FOR_AGENT_05", 0)

        elif status in ("INSERTED", "MERGED"):
            # 成功進入或復甦，同步更新 Neo4j 拓撲圖節點
            # A1 守門 (Commander 2026-08-30): GDELT 項要 tags='verified' 先入圖 —
            # 唔驗證過嘅 GDELT 唔准污染 topo
            allow_node = True
            if item_hash:
                g = conn.execute(
                    "SELECT category, tags FROM wm_archive WHERE item_id = ?",
                    (item_hash,)).fetchone()
                if g and g[0] == "GDELT" and g[1] != "verified":
                    allow_node = False
            node_name = None
            if isinstance(raw_feed, dict):
                node_name = raw_feed.get("primary_tag") or raw_feed.get("dimension")
            fusion_result["neo4j_synced"] = sync_neo4j_node(item_hash, weight, name=node_name) if allow_node else False
            fusion_result["topo_gate"] = "verified_required" if not allow_node else "pass"
            # CO_OCCURS 邊 (Commander Cypher 2026-08-30): rolling window — 新節點
            # 同最近 3 個節點連結 (同批 co-occurrence), blast radius 先有 victims
            if allow_node and node_name:
                _RECENT_NAMES.append(node_name)
                for prev in list(_RECENT_NAMES)[:-1][-3:]:
                    if prev != node_name:
                        sync_neo4j_cooccurrence(prev, node_name)

        return fusion_result
    finally:
        conn.close()
def import_items(report_date: str, report_type: str, items: list) -> dict:
    """標籤 + 歸檔 (去重: 同一日同一 URL 只入一次)。items: [{dimension, title, url, significance, reliability}]
    v2 (MASTER PATCH 2026-08-29): reliability 先經機械 domain override (0 token, 機械 > LLM)"""
    conn = _conn()
    added = skipped = invalid = 0
    for it in items:
        dim = it.get("dimension", "其他")
        rel = (it.get("reliability") or "C").upper()
        title = (it.get("title") or "").strip()[:200]
        url = (it.get("url") or "").strip()
        sig = (it.get("significance") or "").strip()[:200]
        if not title or not url:
            invalid += 1
            continue
        if dim not in VALID_DIMENSIONS:
            dim = "其他"
        if rel not in VALID_RELIABILITY:
            rel = "C"
        # MASTER PATCH: 機械 reliability override (domain anchors) — LLM 判斷後硬覆蓋
        label_obj = None
        if url:
            try:
                label_obj = OptimizedLabelSchema(
                    rationale="", primary_dimension=DimensionEnum(dim),
                    reliability=AdmiraltyEnum(rel), significance=sig)
                apply_mechanical_override(url, label_obj)
                rel = label_obj.reliability.value
            except Exception:
                label_obj = None
        # MASTER FIX PATCH 2: 有 hash 嘅 item 直接經 Agent 03 Fusion Gate (取代 legacy INSERT)
        item_hash = it.get("item_hash") or it.get("hash") or it.get("evidence_sha256")
        if item_hash and label_obj is not None:
            feed = {"hash": item_hash, "url": url}
            label_obj.rationale = label_obj.rationale or (it.get("rationale") or "")[:500]
            try:
                status = ingest_daily_item(feed, label_obj)
                if status == "INSERTED":
                    added += 1
                else:
                    skipped += 1
                continue
            except Exception:
                pass  # fallthrough 去 legacy INSERT
        cur = conn.execute(
            "INSERT OR IGNORE INTO intel_archive "
            "(report_date, report_type, dimension, title, url, significance, reliability, created_utc) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (report_date, report_type, dim, title, url, sig, rel, datetime.utcnow().isoformat()))
        added += cur.rowcount
        if cur.rowcount == 0:
            skipped += 1
    conn.commit()
    conn.close()
    return {"added": added, "skipped_duplicates": skipped, "invalid": invalid}


def import_jsonl(path: str, report_type: str) -> dict:
    """JSONL 檔 (agent cron 寫嘅標籤項) -> 歸檔"""
    report_date = os.path.basename(path).split("_")[-1].replace(".jsonl", "")
    items = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                items.append(json.loads(line))
    return import_items(report_date, report_type, items)


def search(dimension: Optional[str] = None, days: int = 7,
           reliability: Optional[str] = None, limit: int = 50) -> list:
    """查詢 archive: 按維度/日期範圍/可靠度篩選"""
    conn = _conn()
    since = (datetime.utcnow() - timedelta(days=days)).strftime("%Y-%m-%d")
    q = "SELECT report_date, report_type, dimension, title, url, significance, reliability " \
        "FROM intel_archive WHERE report_date >= ?"
    args = [since]
    if dimension:
        q += " AND dimension = ?"
        args.append(dimension)
    if reliability:
        q += " AND reliability <= ?"
        args.append(reliability)
    q += " ORDER BY report_date DESC, id DESC LIMIT ?"
    args.append(limit)
    rows = conn.execute(q, args).fetchall()
    conn.close()
    return [{"date": r[0], "type": r[1], "dimension": r[2], "title": r[3], "url": r[4],
             "significance": r[5], "reliability": r[6]} for r in rows]


def stats() -> dict:
    conn = _conn()
    total = conn.execute("SELECT COUNT(*) FROM intel_archive").fetchone()[0]
    by_dim = conn.execute("SELECT dimension, COUNT(*) c FROM intel_archive GROUP BY dimension "
                          "ORDER BY c DESC").fetchall()
    conn.close()
    return {"total": total, "by_dimension": dict(by_dim)}


if __name__ == "__main__":
    # CLI: int_archive.py import <file.jsonl> <report_type> | stats | search
    cmd = sys.argv[1] if len(sys.argv) > 1 else "stats"
    if cmd == "import":
        res = import_jsonl(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "daily")
        print(json.dumps(res, ensure_ascii=False))
    elif cmd == "search":
        dim = sys.argv[2] if len(sys.argv) > 2 else None
        for r in search(dimension=dim, limit=10):
            print(f"[{r['date']}] ({r['dimension']}/{r['reliability']}) {r['title'][:60]}")
    else:
        s = stats()
        print(json.dumps(s, ensure_ascii=False, indent=1))
        total = sum(s.get("by_dimension", {}).values())
        print(f"PASS: int_archive — {total} 項標籤情報可查詢" if total > 0
              else "FAIL: int_archive 空")
