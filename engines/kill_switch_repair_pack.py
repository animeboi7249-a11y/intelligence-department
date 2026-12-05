
from __future__ import annotations

import re
import sqlite3
import unittest
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Mapping, Optional, Sequence

UTC = timezone.utc


class WatchVerdict(str, Enum):
    CONFIRMED = "CONFIRMED"
    REFUTED = "REFUTED"
    UNDETERMINED = "UNDETERMINED"


class SourceTier(str, Enum):
    UNKNOWN = "UNKNOWN"
    SOCIAL = "SOCIAL"
    MEDIA = "MEDIA"
    AUTHORITATIVE = "AUTHORITATIVE"
    OFFICIAL = "OFFICIAL"


@dataclass(frozen=True)
class FalsificationCondition:
    observable: str
    mechanical_condition: Optional[str] = None
    source_requirement: SourceTier = SourceTier.UNKNOWN
    confirm_semantics: Optional[str] = None
    refute_semantics: Optional[str] = None
    window_days: Optional[int] = None

    def full_matcher(self) -> Optional[str]:
        condition = (self.mechanical_condition or self.observable or "").strip()
        return re.escape(condition) if condition else None


@dataclass(frozen=True)
class AdjudicationResult:
    verdict: WatchVerdict
    reason: str
    evidence_hash: Optional[str] = None
    source_tier: SourceTier = SourceTier.UNKNOWN
    matched_condition: bool = False


OFFICIAL_DOMAINS = {
    "nvidia.com", "huggingface.co", "openai.com", "google.com",
    "microsoft.com", "apple.com",
}
AUTHORITATIVE_DOMAINS = {
    "reuters.com", "apnews.com", "sec.gov", "ec.europa.eu",
}
MEDIA_DOMAINS = {
    "axios.com", "cnn.com", "bbc.com", "nytimes.com",
    "ft.com", "wsj.com", "bloomberg.com", "cnbc.com",
    "techcrunch.com", "scmp.com",
}
SOCIAL_DOMAINS = {
    "x.com", "twitter.com", "telegram.me", "t.me",
}


def extract_domain(url: Optional[str]) -> str:
    if not url:
        return ""
    value = str(url).strip().lower()
    value = re.sub(r"^https?://", "", value)
    value = re.sub(r"^www\.", "", value)
    return value.split("/", 1)[0].split(":", 1)[0]


def classify_source_tier(url: Optional[str]) -> SourceTier:
    domain = extract_domain(url)
    if domain in OFFICIAL_DOMAINS:
        return SourceTier.OFFICIAL
    if domain in AUTHORITATIVE_DOMAINS:
        return SourceTier.AUTHORITATIVE
    if domain in MEDIA_DOMAINS:
        return SourceTier.MEDIA
    if domain in SOCIAL_DOMAINS:
        return SourceTier.SOCIAL
    return SourceTier.UNKNOWN


def tier_ok(actual: SourceTier, required: SourceTier) -> bool:
    rank = {
        SourceTier.UNKNOWN: 0,
        SourceTier.SOCIAL: 1,
        SourceTier.MEDIA: 2,
        SourceTier.AUTHORITATIVE: 3,
        SourceTier.OFFICIAL: 4,
    }
    return rank[actual] >= rank[required]


def token_set(text: str) -> set[str]:
    return {
        x.lower() for x in
        re.findall(r"[A-Za-z0-9\u4e00-\u9fff]+", text or "")
        if len(x) >= 2
    }


def explicit_refutation(content: str, observable: str) -> bool:
    """語義否認偵測 — 修真 09-08: JS/HTML code 嘅技術性 keyword
    (return false; 等) 唔係語義否認。先剝 script/style, 再要求:
    (a) >=2 token overlap (唔係 1), (b) denial 語句結構 (verb + 主語關聯).
    """
    text = str(content or "")
    # 剝離 JS/CSS/HTML tags — anti-bot code 嘅 "return false" 唔算否認
    text = re.sub(r"<script\b[^>]*>.*?</script>", " ", text, flags=re.I | re.S)
    text = re.sub(r"<style\b[^>]*>.*?</style>", " ", text, flags=re.I | re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.lower()
    if not text.strip():
        return False
    overlap = token_set(observable) & token_set(text)
    # 修真: 至少 2 token 語義關聯先當「同一主題嘅否認」
    if len(overlap) < 2:
        return False
    patterns = (
        # 語義否定語句 (verb/結構式) — 唔係任何 keyword 出現
        r"\b(?:has|have|officially|already)\s+denied\b",
        r"\bdenied\b",
        r"\bdenies\b",
        r"\bdeny\b",
        r"\bis\s+not\s+(?:true|real|accurate|correct)\b",
        r"\bare\s+not\s+(?:true|real|accurate|correct)\b",
        r"\bno such\b",
        r"\bfalse\s+(?:claims?|reports?|rumou?rs?|allegations?|news)\b",
        r"\bclaims?\s+(?:are|is)\s+false\b",
        r"\breports?\s+(?:are|is)\s+false\b",
        r"\bsaid\s+it\s+was\s+false\b",
        r"\bcategorically\s+denied\b",
        r"\bcancelled\b",
        r"\bcanceled\b",
        r"\bwithdrawn\b",
        r"\b否認\b",
        r"\b否定\b",
        r"\b取消\b",
        r"\b撤回\b",
        r"\b不實\b",
        r"\b不存在\b",
    )
    return any(re.search(p, text, re.I) for p in patterns)


def positive_observation(content: str, observable: str) -> bool:
    text = str(content or "").lower()
    target = token_set(observable)
    if not text.strip() or not target:
        return False
    overlap = target & token_set(text)
    return len(overlap) >= min(3, len(target))


def adjudicate(
    condition: FalsificationCondition,
    content: str,
    *,
    source_url: Optional[str] = None,
    evidence_hash: Optional[str] = None,
) -> AdjudicationResult:
    if not str(content or "").strip():
        return AdjudicationResult(
            WatchVerdict.UNDETERMINED,
            "empty_or_unavailable_source",
            evidence_hash,
        )

    tier = classify_source_tier(source_url)

    if not tier_ok(tier, condition.source_requirement):
        return AdjudicationResult(
            WatchVerdict.UNDETERMINED,
            "source_tier_below_required_threshold",
            evidence_hash,
            tier,
        )

    if explicit_refutation(content, condition.observable):
        return AdjudicationResult(
            WatchVerdict.REFUTED,
            "explicit_refutation_signal_present",
            evidence_hash,
            tier,
            True,
        )

    if positive_observation(content, condition.observable):
        return AdjudicationResult(
            WatchVerdict.CONFIRMED,
            "positive_observable_signal_present",
            evidence_hash,
            tier,
            True,
        )

    # CRITICAL: absence of a match is NOT refutation.
    return AdjudicationResult(
        WatchVerdict.UNDETERMINED,
        "no_relevant_evidence_on_checked_source",
        evidence_hash,
        tier,
        False,
    )


def persist_watch_result(
    conn: sqlite3.Connection,
    *,
    table: str,
    judgment_id: str,
    result: AdjudicationResult,
    interval_days: int = 1,
) -> None:
    """
    Persist EVERY verdict and advance the schedule.

    CONFIRMED / REFUTED:
        state changes accordingly.

    UNDETERMINED:
        state remains PENDING, but the check is still recorded and the next
        check is scheduled. This prevents the dead-loop found in the audit.
    """
    now = datetime.now(UTC)
    next_check = now + timedelta(days=max(1, interval_days))

    state = (
        result.verdict.value
        if result.verdict in (
            WatchVerdict.CONFIRMED,
            WatchVerdict.REFUTED,
        )
        else "PENDING"
    )

    cols = {
        row[1]
        for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    }

    updates: dict[str, Any] = {}
    for column, value in (
        ("state", state),
        ("last_check_utc", now.isoformat()),
        ("next_check_utc", next_check.isoformat()),
        ("last_verdict", result.verdict.value),
        ("last_evidence_hash", result.evidence_hash),
    ):
        if column in cols and value is not None:
            updates[column] = value

    if "flip_count" in cols and result.verdict in (
        WatchVerdict.CONFIRMED,
        WatchVerdict.REFUTED,
    ):
        row = conn.execute(
            f'SELECT flip_count FROM "{table}" WHERE judgment_id=?',
            (judgment_id,),
        ).fetchone()
        updates["flip_count"] = (int(row[0]) if row and row[0] is not None else 0) + 1

    if not updates:
        raise RuntimeError("No compatible persistence columns found.")

    assignments = ", ".join(f'"{k}"=?' for k in updates)
    params = list(updates.values()) + [judgment_id]
    cur = conn.execute(
        f'UPDATE "{table}" SET {assignments} WHERE judgment_id=?',
        params,
    )
    if cur.rowcount != 1:
        raise RuntimeError(
            f"Expected one watcher row update, got {cur.rowcount}: {judgment_id}"
        )
    conn.commit()


def validate_falsification_completeness(
    hypotheses: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    results = []
    for h in hypotheses:
        hid = str(h.get("hypothesis_id", h.get("id", "")))
        material = bool(h.get("material", h.get("is_material", True)))
        observable = str(h.get("falsifiable_observable") or "").strip()
        status = str(h.get("falsification_condition_status") or "").strip()
        reason = str(h.get("falsification_condition_reason") or "").strip()

        if not material:
            result = "NON_MATERIAL"
        elif observable:
            result = "OBSERVABLE"
        elif status == "NONE_IDENTIFIED" and reason:
            result = "NONE_IDENTIFIED"
        else:
            result = "FAIL"

        results.append({
            "hypothesis_id": hid,
            "status": result,
            "reason": reason or None,
        })
    return results


def assert_falsification_completeness(
    hypotheses: Sequence[Mapping[str, Any]],
) -> None:
    failures = [
        x for x in validate_falsification_completeness(hypotheses)
        if x["status"] == "FAIL"
    ]
    if failures:
        raise AssertionError(
            "Missing falsification condition: "
            + "; ".join(x["hypothesis_id"] for x in failures)
        )


def render_kill_switch_section(
    hypotheses: Sequence[Mapping[str, Any]],
) -> str:
    findings = validate_falsification_completeness(hypotheses)
    lines = [
        "## KILL-SWITCH / FALSIFICATION",
        "",
        "> Structured reversal conditions. Absence of evidence is not refutation.",
        "",
    ]
    for h, finding in zip(hypotheses, findings):
        hid = finding["hypothesis_id"]
        lines.append(f"### {hid}")
        if finding["status"] == "OBSERVABLE":
            lines.append(
                f"- Condition: {h.get('falsifiable_observable')}"
            )
            lines.append(
                f"- Source requirement: "
                f"`{h.get('falsification_source_requirement', 'UNKNOWN')}`"
            )
            lines.append(
                f"- Recheck window: "
                f"`{h.get('falsification_window_days', h.get('window_days', 'n/a'))}` days"
            )
            lines.append(
                f"- Confirmation action: "
                f"{h.get('confirm_action', 're-evaluate / upgrade as appropriate')}"
            )
            lines.append(
                f"- Refutation action: "
                f"{h.get('refute_action', 'downgrade / reopen as appropriate')}"
            )
        elif finding["status"] == "NONE_IDENTIFIED":
            lines.append("- FALSIFICATION_CONDITION: `NONE_IDENTIFIED`")
            lines.append(f"- Reason: {finding['reason']}")
        else:
            lines.append("- **ERROR: missing falsification condition**")
        lines.append("")
    return "\n".join(lines)


class RepairRegressionTests(unittest.TestCase):
    def test_absence_is_not_refutation(self):
        c = FalsificationCondition(
            "NVIDIA issues an official statement",
            source_requirement=SourceTier.OFFICIAL,
        )
        r = adjudicate(
            c,
            "This unrelated article discusses football results.",
            source_url="https://www.axios.com/example",
        )
        self.assertEqual(r.verdict, WatchVerdict.UNDETERMINED)

    def test_media_cannot_prove_official(self):
        c = FalsificationCondition(
            "NVIDIA issues an official statement",
            source_requirement=SourceTier.OFFICIAL,
        )
        r = adjudicate(
            c,
            "NVIDIA officially announced a statement.",
            source_url="https://www.axios.com/example",
        )
        self.assertEqual(r.verdict, WatchVerdict.UNDETERMINED)

    def test_denial_can_refute(self):
        c = FalsificationCondition(
            "NVIDIA Hugging Face acquisition",
            source_requirement=SourceTier.OFFICIAL,
        )
        r = adjudicate(
            c,
            "NVIDIA denied the Hugging Face acquisition.",
            source_url="https://www.nvidia.com/example",
        )
        self.assertEqual(r.verdict, WatchVerdict.REFUTED)

    def test_no_truncation(self):
        text = "官方公告/否認/取消交易的完整可觀測條件"
        c = FalsificationCondition(text)
        self.assertEqual(c.mechanical_condition, None)
        self.assertEqual(c.full_matcher(), re.escape(text))

    def test_completeness_requires_explicit_none(self):
        with self.assertRaises(AssertionError):
            assert_falsification_completeness([
                {"hypothesis_id": "H1", "material": True}
            ])

    def test_renderer_is_deterministic(self):
        rendered = render_kill_switch_section([
            {
                "hypothesis_id": "H1",
                "material": True,
                "falsifiable_observable": "Official denial appears",
                "falsification_source_requirement": "OFFICIAL",
                "falsification_window_days": 7,
            }
        ])
        self.assertIn("KILL-SWITCH / FALSIFICATION", rendered)
        self.assertIn("Official denial appears", rendered)

    def test_undetermined_persists_and_reschedules(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("""
            CREATE TABLE watcher (
                judgment_id TEXT PRIMARY KEY,
                state TEXT NOT NULL,
                last_check_utc TEXT,
                next_check_utc TEXT,
                last_verdict TEXT,
                last_evidence_hash TEXT,
                flip_count INTEGER DEFAULT 0
            )
        """)
        conn.execute(
            "INSERT INTO watcher(judgment_id,state) VALUES (?,?)",
            ("J1", "PENDING"),
        )

        persist_watch_result(
            conn,
            table="watcher",
            judgment_id="J1",
            result=AdjudicationResult(
                WatchVerdict.UNDETERMINED,
                "no_relevant_evidence",
                "hash123",
            ),
        )

        row = conn.execute("""
            SELECT state,last_check_utc,next_check_utc,last_verdict
            FROM watcher WHERE judgment_id='J1'
        """).fetchone()

        self.assertEqual(row[0], "PENDING")
        self.assertIsNotNone(row[1])
        self.assertIsNotNone(row[2])
        self.assertEqual(row[3], "UNDETERMINED")
        conn.close()


INTEGRATION_CONTRACT = """
Production wiring requirements:

1. orchestrator.py
   Replace any:
       re.escape((observable or "")[:40])
   with the COMPLETE observable/matcher. Never truncate.

2. int_09 adjudication
   CONFIRMED  = explicit positive evidence on an eligible source
   REFUTED    = explicit refutation evidence on an eligible source
   UNDETERMINED = unrelated page, no match, unavailable evidence,
                  insufficient source semantics
   NEVER:
       no-match -> REFUTED

3. Source semantics
   If observable requires OFFICIAL evidence, media/social sources cannot
   satisfy it.

4. int_10 watcher
   For ALL verdicts:
       persist last_check_utc
       persist next_check_utc
       persist last_verdict
       persist evidence reference when available

   UNDETERMINED:
       keep hypothesis state PENDING (or explicit UNDETERMINED if schema
       supports it), but always reschedule.

5. Completeness
   Every material hypothesis must have:
       falsifiable_observable
   OR:
       falsification_condition_status = NONE_IDENTIFIED
       + non-empty reason

6. PIR rendering
   Final report must deterministically render structured falsification state.
   Do not depend on agent prose.

7. Regression acceptance
   - unrelated source -> UNDETERMINED
   - official confirmation fixture -> CONFIRMED
   - official denial fixture -> REFUTED
   - watcher check advances last/next check
   - all material hypotheses accounted for
"""


def run_tests() -> int:
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(
        RepairRegressionTests
    )
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(run_tests())
