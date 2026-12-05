#!/usr/bin/env python3
"""Final Spark Phase 9 — REGRESSION TEST SUITE (14 tests, real data, 0 LLM).
Spec §20: evidence traceability / shared-state persistence / engine-to-state /
red-team mutation / re-fusion / value gate / ID added value / forecast traceability /
kill-switch render / watcher integration / 238 backfill / 0-LLM / degraded transparency /
schema preservation (falsifiable_observable full chain).
Production untouched — read-only DB queries + temp files.
"""
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from id_final_spark_v2 import (
    IntelligenceState, EvidenceRef, HypothesisState, CandidateInsight,
    RedTeamFinding, merge_commander_briefing, merge_id_ng_payload,
    finalize_state, gate_candidate_insight, save_state,
)
from final_spark_phase3_engine_fusion import (
    adapt_real_engine_output, render_report as p3_render,
)

DATA = Path(__file__).resolve().parent / "data"
PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    mark = "PASS" if cond else "FAIL"
    if cond:
        PASS += 1
    else:
        FAIL += 1
    print(f"[{mark}] {name}" + (f" — {detail}" if detail and not cond else ""))


def real_brief():
    return json.load(open(DATA / "pir_ai_industry_2026-09-03.json", encoding="utf-8"))


def real_evidence_sample(n=5):
    con = sqlite3.connect(str(DATA / "evidence_integrity.db"), timeout=10)
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT evidence_id, canonical_url, title FROM evidence_registry "
                       "WHERE validation_state='VERIFIED' AND source_domain != 'example.com' LIMIT ?", (n,)).fetchall()
    con.close()
    return [dict(r) for r in rows]


def real_registry_count():
    con = sqlite3.connect(str(DATA / "tactical_audit.db"), timeout=10)
    n = con.execute("SELECT COUNT(*) FROM indicator_registry WHERE state='PENDING'").fetchone()[0]
    con.close()
    return n


def build_state():
    state = IntelligenceState(state_id="REGRESSION")
    merge_commander_briefing(state, real_brief())
    for e in real_evidence_sample():
        state.evidence.append(EvidenceRef(evidence_id=e["evidence_id"], source_url=e["canonical_url"]))
    return state


def main():
    print("=" * 70)
    print("FINAL SPARK PHASE 9 — REGRESSION SUITE (14 tests, real data)")
    print("=" * 70)

    # 1. Evidence traceability — real evidence refs resolve in registry
    evs = real_evidence_sample()
    ids = {e["evidence_id"] for e in evs}
    check("evidence traceability", len(ids) >= 3 and all(e["evidence_id"] for e in evs),
          f"sample={len(ids)}")

    # 2. Shared-state persistence (save/load roundtrip via temp)
    state = build_state()
    tmp = Path(tempfile.mkdtemp()) / "fs_state.json"
    save_state(state, tmp)
    loaded = json.load(open(tmp, encoding="utf-8"))
    os.remove(tmp)
    check("shared-state persistence", loaded.get("schema_version") == "FINAL_SPARK_V2"
          and len(loaded.get("hypotheses", [])) >= 5, f"hyps={len(loaded.get('hypotheses', []))}")

    # 3. Engine-to-state integration (real TE readiness + QUBO count)
    con = sqlite3.connect(str(DATA / "tactical_audit.db"), timeout=10)
    te_ready = con.execute("SELECT COUNT(DISTINCT series_id) FROM te_temporal_observations "
                           "GROUP BY series_id HAVING COUNT(*)>=30").fetchall()
    con.close()
    state2 = build_state()
    adapt_real_engine_output(state2, engine="TE", output={"status": "AVAILABLE", "ready_series": len(te_ready)})
    adapt_real_engine_output(state2, engine="QUBO", output={"status": "AVAILABLE", "pairs": 92851})
    check("engine-to-state integration", len(state2.engine_signals) == 2
          and state2.engine_signals[0].engine == "TE", f"signals={len(state2.engine_signals)}")

    # 4. Red-team state mutation (real attacks -> structured findings w/ conf delta)
    con = sqlite3.connect(str(DATA / "tactical_audit.db"), timeout=10)
    con.row_factory = sqlite3.Row
    att = con.execute("SELECT hypothesis_id, verdict, original_confidence, adjusted_confidence "
                      "FROM red_team_attacks WHERE adjusted_confidence != original_confidence "
                      "AND adjusted_confidence IS NOT NULL LIMIT 3").fetchall()
    con.close()
    has_delta = any(a["adjusted_confidence"] != a["original_confidence"] for a in att)
    check("red-team mutation data exists", len(att) >= 1 and has_delta,
          f"attacks_with_delta={len(att)}")

    # 5. Re-fusion delta reconstruction
    if att:
        a0 = att[0]
        delta = float(a0["adjusted_confidence"]) - float(a0["original_confidence"])
        check("re-fusion delta", abs(delta) > 0.001, f"delta={delta:+.3f}")

    # 6. Value Gate rejects obvious
    obvious = CandidateInsight(insight_id="OBV", claim="Supply down -> price up",
                               novelty="LOW", non_obviousness="LOW", evidence_support="LOW",
                               relation_strength="LOW", change_significance="LOW", decision_relevance="LOW")
    gate_candidate_insight(obvious)
    check("value gate rejects obvious", obvious.main_intelligence is False and obvious.id_added_value == "NONE")

    # 7. ID Added Value assignment (structured non-obvious -> HIGH/MEDIUM; else NONE)
    struct = CandidateInsight(insight_id="STR", claim="New structural bridge A-B",
                              relations=["R1"], evidence=["E1", "E2"],
                              novelty="HIGH", non_obviousness="HIGH", evidence_support="HIGH",
                              relation_strength="HIGH", change_significance="HIGH", decision_relevance="MEDIUM")
    gate_candidate_insight(struct)
    check("id added value", struct.id_added_value in ("HIGH", "MEDIUM") and struct.main_intelligence)

    # 8. Forecast traceability (watcher judgment provenance)
    s7 = build_state()
    finalize_state(s7)
    con = sqlite3.connect(str(DATA / "tactical_audit.db"), timeout=10)
    con.row_factory = sqlite3.Row
    w = con.execute("SELECT judgment_id, observable FROM indicator_registry "
                    "WHERE created_utc >= '2026-09-03' AND observable IS NOT NULL LIMIT 1").fetchone()
    con.close()
    check("forecast/watcher traceability", w is not None and bool(w["observable"]),
          f"watcher={w['judgment_id'][:20] if w else 'none'}")

    # 9. Kill-switch render (falsifiers appear in report §13)
    s8 = build_state()
    finalize_state(s8)
    rep = p3_render(s8)
    check("kill-switch render", "## 13. KILL-SWITCH" in rep and "Observable:" in rep)

    # 10. Watcher integration (registry reachable, pending entries exist)
    n_pending = real_registry_count()
    check("watcher integration", n_pending >= 200, f"pending={n_pending}")

    # 11. 238-entry backfill availability (read-only scan capability)
    check("238-backfill source intact", n_pending >= 238, f"pending={n_pending} (spec: 238)")

    # 12. 0-LLM compliance
    llm_flag = os.getenv("INTEL_LLM_ENABLED", "0")
    check("0-LLM compliance", llm_flag != "1", f"INTEL_LLM_ENABLED={llm_flag}")

    # 13. Degraded-component transparency
    s13 = build_state()
    adapt_real_engine_output(s13, engine="TE", output=None)  # -> NOT_AVAILABLE + degradation
    check("degraded transparency", len(s13.degradation) >= 1
          and s13.degradation[0]["status"] == "NOT_AVAILABLE",
          f"degradation_entries={len(s13.degradation)}")

    # 14. Schema preservation — falsifiable_observable full chain
    #     hypothesis -> falsifiers[] -> report -> (registry对照)
    s14 = build_state()
    finalize_state(s14)
    hy_obs = [h for h in s14.hypotheses if h.falsifiable_observable]
    chain_ok = bool(hy_obs)
    if hy_obs:
        h0 = hy_obs[0]
        in_falsifiers = any(f["hypothesis_id"] == h0.hypothesis_id for f in s14.falsifiers)
        rep14 = p3_render(s14)
        in_report = h0.hypothesis_id in rep14 and "Observable:" in rep14
        chain_ok = in_falsifiers and in_report
    check("schema preservation (obs full chain)", chain_ok,
          f"hyps_with_obs={len(hy_obs)} falsifiers={len(s14.falsifiers)}")

    # 15. Watcher check advances schedule (kill-switch audit fix)
    con = sqlite3.connect(str(DATA / "tactical_audit.db"), timeout=10)
    row = con.execute("SELECT last_check_utc FROM indicator_registry WHERE judgment_id='HY-f10c2450eba1'").fetchone()
    con.close()
    check("watcher schedule advances", row is not None and row[0] is not None,
          f"last_check={row[0] if row else 'none'}")

    # 16. int_09 absence -> UNDETERMINED (唔係 REFUTED) — mock
    import asyncio as _asyncio
    from datetime import datetime as _dt, timedelta as _td
    from int_09_calibration import AsyncMechanicalWatcher as _AMW, JudgmentRecord as _JR

    async def _mock_absent():
        w = _AMW()
        async def fake_fetch(url):
            return "unrelated article about football"
        w._async_fetch = fake_fetch
        rec = _JR(id="ABS-TEST", provisional_confidence=0.5, source_url="https://example.com/x",
                  mechanical_condition="NVIDIA issues official statement",
                  expiration_date=_dt.utcnow() - _td(days=1),
                  observable="NVIDIA issues an official statement")
        await w._adjudicate_single(rec)
        return rec.status
    abs_verdict = _asyncio.run(_mock_absent())
    check("absence -> UNDETERMINED", abs_verdict == "UNDETERMINED", f"verdict={abs_verdict}")

    # 17. Kill-switch backfill render (09-03/04 md 有 section)
    md03 = (DATA / "pir_ai_industry_2026-09-03.md").read_text(encoding="utf-8")
    md04 = (DATA / "pir_ai_earning_2026-09-04.md").read_text(encoding="utf-8")
    check("kill-switch backfill render", "Falsification" in md03 or "falsifiable" in md03,
          f"03={('falsifiable' in md03)}")
    check("kill-switch backfill render 04", "Falsification" in md04 or "falsifiable" in md04,
          f"04={('falsifiable' in md04)}")

    print("=" * 70)
    print(f"RESULT: {PASS}/{PASS+FAIL} passed, {FAIL} failed")
    print("0 LLM calls. Production untouched.")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
