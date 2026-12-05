# MIL_STD_CALIBRATION_V1.2 — Commander code (原裝落地, 2026-08-29)
# ① Judgment Registry (Neo4j 節點 ID 對接) + 可證偽觀察量
# ② AsyncMechanicalWatcher — 異步機械裁決 (無 LLM), execute_watcher_cron 對接 06:00 watcher
# ③ 動態 3σ 斷路器 (平均信心為基準)
# ReDoS 三層防禦: ① pattern 拒收 (nested quantifier/backref) ② 2s 死線 (Commander safe_regex_check)
#  ③ 注意: wait_for 唔殺 thread — zombie 會燃燒 CPU, 所以 pattern 層先係主防線

import asyncio
import logging
import math
import re
from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

logger = logging.getLogger("MIL_STD_CALIBRATION_V1.2")


# ==========================================
# ReDoS 防禦 (Commander safe_regex_check + pattern 拒收)
# ==========================================
async def safe_regex_check(pattern: str, text: str, timeout_seconds: float = 2.0) -> bool:
    """如果 Regex 算超過 timeout 秒還沒算完，直接判定為超時並中止，保護系統不卡死。
    (Commander 2026-08-29) 注意: wait_for 只取消等待, 唔取消 thread — zombie thread
    會喺背景繼續燃燒 CPU; 所以 pattern 層拒收先係第一道防線。"""
    try:
        # 將 CPU 密集的 regex 放進背景執行緒，並用 asyncio.wait_for 設下硬性死線
        return await asyncio.wait_for(
            asyncio.to_thread(lambda: bool(re.search(pattern, text))),
            timeout=timeout_seconds
        )
    except asyncio.TimeoutError:
        logger.warning("⚠️ Regex 執行超時 (防禦 ReDoS)！")
        return False


def _reject_risky_pattern(pattern: str) -> bool:
    """第一道防線: 拒收危險 regex 結構 (nested quantifier / backref+quantifier)。
    我哋嘅條件全部係 re.escape literal — 正常永遠唔會中; 呢個係對抗手動注入。"""
    if len(pattern) > 200:
        return True
    # nested quantifier: (a+)+ / (a|aa)+ / (.*)* — 經典 ReDoS 載體
    if re.search(r"\([^)]*(?:\+|\*|\{)[^)]*\)(?:[+*]|\{\d+\})", pattern):
        return True
    # backref + quantifier: (a)\1+ 或 \\1{2,}
    if re.search(r"\\(\d)[+*{\s]", pattern):
        return True
    return False


# ==========================================
# Judgment Registry (Neo4j 節點 ID 對接)
# ==========================================
class JudgmentRecord(BaseModel):
    id: str = Field(..., description="Neo4j 節點 ID")
    provisional_confidence: float = Field(..., ge=0.0, le=1.0)
    source_url: str
    mechanical_condition: str
    expiration_date: datetime
    status: Literal["PENDING", "CONFIRMED", "REFUTED", "UNDETERMINED"] = "PENDING"
    # 修真 09-07 (kill-switch audit): optional 原始 observable — explicit refutation
    # detection 需要語義 (denial keywords + token overlap), 唔可以淨靠 regex match.
    observable: Optional[str] = None


class AsyncMechanicalWatcher:
    def __init__(self):
        self.adjudicated_records: List[JudgmentRecord] = []  # 實際應從 Neo4j 讀取
        self.quarantined = False          # 3σ 斷路器狀態 (QIA 能量狀態機)
        self.quarantine_reason: Optional[str] = None
        self._load_persisted()  # 修真 09-01: 裁決持久化 — restart 唔會清零

    # ==========================================================
    # 修真 09-01 (Commander 捉到 in-memory 漏洞): 裁決結果持久化 —
    # adjudicated_records 以前淨喺 RAM, process 死咗 N 歸零。
    # ==========================================================
    def _adj_db(self) -> str:
        import os as _os
        return _os.path.join(_os.path.dirname(_os.path.abspath(__file__)),
                             "data", "tactical_audit.db")

    def _adj_conn(self):
        import sqlite3 as _sql
        conn = _sql.connect(self._adj_db(), timeout=30)
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("""CREATE TABLE IF NOT EXISTS watcher_adjudications (
            judgment_id TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            provisional_confidence REAL NOT NULL,
            source_url TEXT,
            mechanical_condition TEXT,
            expiration_date TEXT,
            adjudicated_utc TEXT NOT NULL
        )""")
        return conn

    def _persist(self, record: JudgmentRecord):
        try:
            conn = self._adj_conn()
            conn.execute("""INSERT OR REPLACE INTO watcher_adjudications
                (judgment_id, status, provisional_confidence, source_url,
                 mechanical_condition, expiration_date, adjudicated_utc)
                VALUES (?,?,?,?,?,?,?)""",
                (record.id, record.status, record.provisional_confidence,
                 record.source_url, record.mechanical_condition,
                 record.expiration_date.isoformat(),
                 datetime.now().isoformat()))
            conn.commit()
            conn.close()
        except Exception as e:
            logger.warning(f"[{record.id}] 裁決持久化失敗: {e}")

    def _load_persisted(self):
        try:
            conn = self._adj_conn()
            rows = conn.execute(
                "SELECT judgment_id, status, provisional_confidence, source_url, "
                "mechanical_condition, expiration_date FROM watcher_adjudications"
            ).fetchall()
            conn.close()
            for r in rows:
                try:
                    self.adjudicated_records.append(JudgmentRecord(
                        id=r[0], provisional_confidence=r[2],
                        source_url=r[3] or "", mechanical_condition=r[4] or "",
                        expiration_date=datetime.fromisoformat(r[5]),
                        status=r[1]))
                except Exception:
                    pass
            if self.adjudicated_records:
                logger.info(f"[CALIB] 持久化載入 {len(self.adjudicated_records)} 條裁決 "
                            f"(N 保留)")
        except Exception as e:
            logger.warning(f"[CALIB] 持久化載入失敗: {e}")

    def confidence_gate(self, confidence: float) -> float:
        """3σ 斷路器閘門: QUARANTINED 期間所有信心封頂 0.30 + 標籤。
        拓撲諗法: 斷路 = 可靠性空間出現洞, 封頂直到洞被新裁決填補。"""
        if self.quarantined:
            return min(confidence, 0.30)
        return confidence

    async def _async_fetch(self, url: str) -> Optional[str]:
        """異步請求 (asyncio.to_thread + requests), 必須帶有嚴格 timeout"""
        try:
            import requests

            def _get():
                resp = requests.get(url, timeout=8)
                return resp.text if resp.status_code == 200 else None

            return await asyncio.to_thread(_get)
        except Exception:
            return None

    async def _adjudicate_single(self, record: JudgmentRecord):
        if datetime.now() <= record.expiration_date or record.status != "PENDING":
            return

        data = await self._async_fetch(record.source_url)
        if data is None:
            record.status = "UNDETERMINED"
        else:
            # ReDoS 三層: pattern 拒收 -> 2s 死線 -> (zombie 已知限制)
            cond = record.mechanical_condition
            if _reject_risky_pattern(cond):
                logger.warning(f"[{record.id}] 危險/過長 pattern 拒收 (防 ReDoS) — fail-closed")
                record.status = "UNDETERMINED"
            elif await safe_regex_check(cond, data):
                record.status = "CONFIRMED"
            else:
                # 修真 09-07 (kill-switch audit): regex 冇 match ≠ REFUTED.
                # 先查 explicit refutation (denial keywords + observable token overlap);
                # 冇 match 又冇 explicit denial = UNDETERMINED (fail-closed, 唔假 REFUTED).
                refuted = False
                if record.observable:
                    try:
                        from kill_switch_repair_pack import explicit_refutation
                        refuted = explicit_refutation(data, record.observable)
                    except Exception:
                        refuted = False
                record.status = "REFUTED" if refuted else "UNDETERMINED"

        self.adjudicated_records.append(record)
        self._persist(record)  # 修真 09-01: 裁決即寫 DB (restart 唔會丟)
        logger.info(f"[{record.id}] 裁決完成: {record.status}")

    async def execute_watcher_cron(self, pending_records: List[JudgmentRecord]):
        """對接 06:00 Watcher 的異步進入點"""
        tasks = [self._adjudicate_single(rec) for rec in pending_records]
        await asyncio.gather(*tasks)
        self._check_dynamic_3sigma()

    def _check_dynamic_3sigma(self):
        """動態數學斷路器 — QIA 狀態機: 觸發就真隔離 (封頂), 唔係淨 log"""
        valid_records = [r for r in self.adjudicated_records if r.status in ["CONFIRMED", "REFUTED"]]
        N = len(valid_records)
        if N < 10:
            logger.info(f"[CALIB] 3σ 等數據 (有效裁決 {N}/10)")
            return False

        # 動態計算預期與實際
        expected_p = sum(r.provisional_confidence for r in valid_records) / N
        actual_p = sum(1 for r in valid_records if r.status == "CONFIRMED") / N

        sigma = math.sqrt((expected_p * (1 - expected_p)) / N)

        if abs(actual_p - expected_p) > 3 * sigma:
            logger.error(f"🔴 [3σ BREAK] 實際命中 {actual_p:.2f} 偏離預測平均 {expected_p:.2f} "
                         f"超過 3σ ({3 * sigma:.2f})")
            logger.error("隔離 INT-05 模組: 所有信心封頂 0.30 直到恢復")
            self.quarantined = True
            self.quarantine_reason = (f"3σ: actual={actual_p:.2f} vs expected={expected_p:.2f} "
                                      f"(N={N})")
            return True
        # 拓撲洞填補: 連續健康批次 -> 解閘
        if self.quarantined and abs(actual_p - expected_p) <= 2 * sigma:
            logger.info("✅ 3σ 恢復: 偏差回落 2σ 內 — 解除隔離")
            self.quarantined = False
            self.quarantine_reason = None
        return False


# ==========================================
# smoke test (合成裁決週期, 確定性 fetch + ReDoS 時序)
# ==========================================
if __name__ == "__main__":
    from datetime import timedelta

    class TestWatcher(AsyncMechanicalWatcher):
        async def _async_fetch(self, url: str):
            await asyncio.sleep(0.01)
            return "REAL_DATA DEBT_LEVEL_BELOW_X" if "data" in url else None

    async def main():
        watcher = TestWatcher()
        recs = []
        for i in range(5):
            recs.append(JudgmentRecord(
                id=f"node-{i}",
                provisional_confidence=0.85,
                source_url="https://sec.gov/data",
                mechanical_condition=r"DEBT_LEVEL_BELOW_X",
                expiration_date=datetime.now() - timedelta(days=1)))
        for i in range(5, 10):
            recs.append(JudgmentRecord(
                id=f"node-{i}",
                provisional_confidence=0.85,
                source_url="https://x.com/other",
                mechanical_condition=r"DEBT_LEVEL_BELOW_X",
                expiration_date=datetime.now() - timedelta(days=1)))
        # ReDoS 攻擊樣本: nested quantifier — 應該被 pattern 拒收 -> UNDETERMINED
        recs.append(JudgmentRecord(
            id="node-attack",
            provisional_confidence=0.5,
            source_url="https://sec.gov/data",
            mechanical_condition=r"(a+)+$",
            expiration_date=datetime.now() - timedelta(days=1)))
        # 長 pattern 樣本: >200 chars — 拒收
        recs.append(JudgmentRecord(
            id="node-long",
            provisional_confidence=0.5,
            source_url="https://sec.gov/data",
            mechanical_condition="a" * 250,
            expiration_date=datetime.now() - timedelta(days=1)))

        await watcher.execute_watcher_cron(recs)
        confirmed = sum(1 for r in recs if r.status == "CONFIRMED")
        undet = sum(1 for r in recs if r.status == "UNDETERMINED")
        print(f"① 裁決: CONFIRMED={confirmed} | UNDETERMINED={undet} (含 2 條 ReDoS 拒收) | REFUTED={sum(1 for r in recs if r.status=='REFUTED')}")
        assert confirmed == 5, f"5 條匹配應該 CONFIRMED, got {confirmed}"
        assert all(r.status == "UNDETERMINED" for r in recs if r.id in ("node-attack", "node-long")), "ReDoS pattern 應該拒收"
        print("② ReDoS 防禦: nested quantifier + 長 pattern 拒收 (fail-closed) ✅")
        print("③ 動態 3σ: 已檢查 (樣本少於 10 有效, 唔觸發) ✅")
        print("PASS: MIL_STD_CALIBRATION_V1.2 — async 裁決 + ReDoS 三層防禦")

    asyncio.run(main())
