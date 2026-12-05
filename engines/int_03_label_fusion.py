# int_03_label_fusion.py — Agent 03 標籤融合 (MASTER PATCH SEC 2, Commander code)
# v2 2026-08-29: process_agent03_fusion_isolated — 原子融合 (自帶 lookup + 顯式 commit)
# 表名: intel_archive (我哋 canonical — Commander 原 code 寫 int_archive, 已根治對齊)
# BLOCKER FIX: 獨立 connection factory (absolute path + WAL) — 唔依賴外部 cursor。
import json
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "data" / "tactical_audit.db"


def get_db_connection() -> sqlite3.Connection:
    """隔離 factory — absolute path + WAL + timeout + 防禦 schema guard。"""
    conn = sqlite3.connect(str(DB_PATH), timeout=30.0, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    with conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS intel_archive (
            id INTEGER PRIMARY KEY AUTOINCREMENT, item_hash TEXT, url TEXT,
            rationale TEXT, primary_dimension TEXT, secondary_dimensions TEXT,
            reliability TEXT, significance TEXT, rule_override_reason TEXT,
            weight REAL DEFAULT 1.0, is_contracted INTEGER DEFAULT 0,
            last_excited_at TEXT, updated_at TEXT, created_at TEXT,
            report_date TEXT, report_type TEXT, dimension TEXT, title TEXT,
            created_utc TEXT, UNIQUE(report_date, url))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS tag_conflicts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, item_hash TEXT, url TEXT,
            old_dimensions TEXT, new_dimensions TEXT, status TEXT, created_at TEXT)""")
    return conn


SQL_INSERT = (
    "INSERT INTO intel_archive (item_hash, url, title, rationale, primary_dimension, "
    "primary_tag, secondary_dimensions, reliability, significance, rule_override_reason, "
    "weight, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, DATETIME('now'))"
)
SQL_QUARANTINE = (
    "INSERT INTO tag_conflicts (item_hash, url, old_dimensions, new_dimensions, status, created_at) "
    "VALUES (?, ?, ?, ?, 'QUARANTINED_FOR_AGENT_05', DATETIME('now'))"
)
SQL_ITEM_QUARANTINE = (
    "UPDATE intel_archive SET status = 'QUARANTINED' WHERE item_hash = ?"
)
SQL_REEXCITE = (
    "UPDATE intel_archive SET secondary_dimensions = ?, reliability = ?, "
    "weight = CASE "
    "    WHEN conflict_history LIKE '%_REJECTED%' THEN MIN(0.5, weight + 0.2) "
    "    ELSE 1.0 "
    "END, "
    "is_contracted = 0, last_excited_at = DATETIME('now'), updated_at = DATETIME('now') "
    "WHERE item_hash = ?"
)


def _initial_weight(url: str) -> float:
    """#7 (Commander 2026-08-29): INSERT 用 domain 先驗權重取代 1.0 —
    calculate_dynamic_weight(domain_tier, nli_status='NONE') = base (A=1.0/B=0.8/C=0.5)。
    Lazy import 避 circular。"""
    try:
        from int_archive import calculate_dynamic_weight, domain_tier_of
        return calculate_dynamic_weight(domain_tier_of(url), "NONE", 0.0)
    except Exception:
        return 1.0


def process_agent03_fusion_isolated(item_hash: str, url: str, new_label,
                                    conn: sqlite3.Connection = None, title: str = "") -> str:
    """
    Atomic Fusion Process using isolated connection and explicit transaction control.
    (Commander v2 原裝, 2026-08-29)
    - Lookup: item_hash OR url (跨 hash 去重)
    - 0 intersection -> quarantine for Agent 05
    - Intersection -> set-union merge + RE-EXCITE (weight = 1.0)
    Return: "INSERTED" | "QUARANTINED_FOR_AGENT_05" | "MERGED"
    """
    close_conn_on_exit = False
    if conn is None:
        conn = get_db_connection()
        close_conn_on_exit = True

    try:
        cursor = conn.cursor()

        # 1. Fetch Existing Record
        cursor.execute(
            "SELECT primary_dimension, secondary_dimensions FROM intel_archive "
            "WHERE item_hash = ? OR url = ?",
            (item_hash, url)
        )
        existing = cursor.fetchone()

        if not existing:
            # DIRECT INSERT (weight = domain 先驗 — #7; primary_tag 對齊 — #C; title — Commander spec)
            cursor.execute(SQL_INSERT, (
                item_hash, url, title or "", new_label.rationale, new_label.primary_dimension.value,
                new_label.primary_dimension.value,  # primary_tag = primary_dimension
                json.dumps([d.value for d in new_label.secondary_dimensions]),
                new_label.reliability.value, new_label.significance, new_label.rule_override_reason,
                _initial_weight(url),
            ))
            conn.commit()
            return "INSERTED"

        # 2. Existing Record -> Check Intersection
        old_primary, old_secondary_json = existing[0], existing[1]
        old_secondaries = json.loads(old_secondary_json) if old_secondary_json else []

        old_dims = set([old_primary] + old_secondaries)
        new_dims = set([new_label.primary_dimension.value] + [d.value for d in new_label.secondary_dimensions])

        intersection = old_dims.intersection(new_dims)

        if not intersection:
            # ZERO INTERSECTION -> Quarantine
            cursor.execute(SQL_QUARANTINE, (
                item_hash, url, json.dumps(list(old_dims)), json.dumps(list(new_dims))))
            cursor.execute(SQL_ITEM_QUARANTINE, (item_hash,))  # #5: item.status -> QUARANTINED
            conn.commit()
            return "QUARANTINED_FOR_AGENT_05"
        else:
            # SET UNION MERGE & RE-EXCITE
            merged_secondaries = list((old_dims.union(new_dims)) - {new_label.primary_dimension.value})[:2]
            cursor.execute(SQL_REEXCITE, (
                json.dumps(merged_secondaries), new_label.reliability.value, item_hash))
            conn.commit()
            return "MERGED"

    finally:
        if close_conn_on_exit:
            conn.close()


# ==========================================
# v1 compat (cursor + existing_record 形式) — 舊 callers 用
# ==========================================
def process_agent03_fusion(cursor, item_hash: str, url: str, new_label,
                           existing_record: tuple, title: str = "") -> str:
    """v1 核心 — Handles Set Union Merging, Intersection Check Quarantine,
    and Historical Re-excitation. existing_record format: (old_primary, old_secondary_json)
    Return: 'inserted' | 'merged' | 'quarantined'"""
    if not existing_record:
        cursor.execute(SQL_INSERT, (
            item_hash, url, title or "", new_label.rationale, new_label.primary_dimension.value,
            new_label.primary_dimension.value,  # primary_tag = primary_dimension (#C)
            json.dumps([d.value for d in new_label.secondary_dimensions]),
            new_label.reliability.value, new_label.significance, new_label.rule_override_reason,
            _initial_weight(url),
        ))
        return "inserted"
    else:
        old_primary, old_secondary_json = existing_record[0], existing_record[1]
        old_secondaries = json.loads(old_secondary_json) if old_secondary_json else []

        old_dims = set([old_primary] + old_secondaries)
        new_dims = set([new_label.primary_dimension.value] + [d.value for d in new_label.secondary_dimensions])

        if not old_dims.intersection(new_dims):
            cursor.execute(SQL_QUARANTINE, (
                item_hash, url, json.dumps(list(old_dims)), json.dumps(list(new_dims))))
            return "quarantined"
        else:
            merged_secondaries = list((old_dims.union(new_dims)) - {new_label.primary_dimension.value})[:2]
            cursor.execute(SQL_REEXCITE, (
                json.dumps(merged_secondaries), new_label.reliability.value, item_hash))
            return "merged"


def run_fusion(item_hash: str, url: str, new_label, existing_record: tuple = None) -> dict:
    """v1 包裝 — 隔離執行 (自開 connection), 返回 {action, ...} 帶驗證。"""
    conn = get_db_connection()
    try:
        with conn:
            action = process_agent03_fusion(conn.cursor(), item_hash, url, new_label, existing_record)
        result = {"action": action}
        if action in ("inserted", "merged"):
            row = conn.execute(
                "SELECT weight, last_excited_at, secondary_dimensions FROM intel_archive "
                "WHERE item_hash = ? OR url = ?", (item_hash, url)).fetchone()
            if row:
                result.update({"weight": row[0], "last_excited_at": row[1],
                               "secondary_dimensions": row[2]})
        elif action == "quarantined":
            row = conn.execute(
                "SELECT status FROM tag_conflicts WHERE item_hash = ? OR url = ? "
                "ORDER BY rowid DESC LIMIT 1", (item_hash, url)).fetchone()
            if row:
                result["status"] = row[0]
        return result
    finally:
        conn.close()
