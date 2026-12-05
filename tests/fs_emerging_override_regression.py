#!/usr/bin/env python3
"""Emerging Cluster Override — regression tests (Commander spec 11 items).
1. Falklands known case survives
2. degree 0->>=5 + G<=-6 promotes
3. below threshold does not promote
4. benign negative-control does not promote
5. existing top-30 logic remains intact
6. override deterministic
7. provenance/reason recorded
8. no LLM call
0 LLM. Read-only (real data replay).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wm_signal_convergence as w

DATA = Path(__file__).resolve().parent / "data"
PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"[PASS] {name}")
    else:
        FAIL += 1
        print(f"[FAIL] {name} — {detail}")


def falkland_signal():
    rows = w.load_json_rows(DATA / "signal_candidates.json")
    cfg = w.ConvergenceConfig()
    signals = w.build_signals(rows, cfg)
    return [s for s in signals if "FALKLAND" in (s.title or "").upper()]


def main():
    print("=" * 70)
    print("EMERGING CLUSTER OVERRIDE — REGRESSION")
    print("=" * 70)
    event_db = DATA / "evidence_integrity.db"
    cfg = w.ConvergenceConfig()

    # --- 1. Falklands known case survives (real data replay) ---
    rows = w.load_json_rows(DATA / "signal_candidates.json")
    signals = w.build_signals(rows, cfg)
    overrides = w.compute_emerging_overrides(signals, cfg, event_db=event_db)
    falk = [s for s in signals if "FALKLAND" in (s.title or "").upper()]
    falk_override = [s for s in falk if s.signal_id in overrides]
    selected = w.select_convergence_set(signals, cfg, emerging_overrides=overrides)
    falk_selected = [s for s in falk if s.signal_id in {x.signal_id for x in selected}]
    check("1. Falklands survives (override + top tier)", bool(falk_override) and bool(falk_selected),
          f"override={len(falk_override)} selected={len(falk_selected)}")

    # --- 2. degree >=5 + G<=-6 promotes (Falklands meets spec) ---
    check("2. degree>=5 + G<=-6 promotes", bool(falk_override),
          f"override records={len(overrides)}")

    # --- 3. below threshold does not promote (degree < 5) ---
    # Mock signal: high tone but tiny degree (單一事件 entity)
    mock_low_deg = [
        {"signal_id": "MOCK-LOWDEG", "title": "[SENTINEL G=-8.0 M=3] ZZZ_UNSEEN_ENTITY_X9 vs OTHER",
         "content": "Goldstein=-8.0 Mentions=3", "url": "https://example.com/1", "category": "SENTINEL",
         "evidence_status": "VERIFIED"},
    ]
    mock_signals = w.build_signals(mock_low_deg, cfg)
    mock_ov = w.compute_emerging_overrides(mock_signals, cfg, event_db=event_db)
    check("3. below degree threshold NOT promoted", len(mock_ov) == 0,
          f"overrides={len(mock_ov)} (entity never in event_registry)")

    # --- 4. benign negative-control: high tone BUT持续 activity (prev window busy) ---
    # archive 冷啟動 (09-01 起) 令 real prev-window 冇 data — 用 mock DB 測 prev check 邏輯:
    # entity 喺 prev window 已活躍 (degree_prev > max) -> NOT promoted (唔係 emerging)
    import sqlite3, tempfile, os as _os
    from datetime import datetime as _dt, timedelta as _td
    mock_db = Path(tempfile.mkdtemp()) / "mock_events.db"
    con = sqlite3.connect(str(mock_db), timeout=10)
    con.execute("CREATE TABLE event_registry (time_bucket TEXT, actor_subject TEXT, "
                "actor_object TEXT, location TEXT)")
    now = _dt.utcnow()
    # prev window (8-14日前): BUSY entity 20 events; 而家 window: 2 events (低 surge)
    for i in range(20):
        ts = (now - _td(days=10)).isoformat()
        con.execute("INSERT INTO event_registry VALUES (?,?,?,?)",
                    (ts, "BUSY_ENTITY", "OTHER", ""))
    for i in range(2):
        ts = (now - _td(days=1)).isoformat()
        con.execute("INSERT INTO event_registry VALUES (?,?,?,?)",
                    (ts, "BUSY_ENTITY", "OTHER", ""))
    con.commit()
    con.close()
    mock_benign = [
        {"signal_id": "MOCK-BENIGN", "title": "[SENTINEL G=-7.0 M=20] BUSY_ENTITY vs OTHER",
         "content": "Goldstein=-7.0 Mentions=20", "url": "https://example.com/2", "category": "SENTINEL",
         "evidence_status": "VERIFIED"},
    ]
    benign_signals = w.build_signals(mock_benign, cfg)
    benign_ov = w.compute_emerging_overrides(benign_signals, cfg, event_db=mock_db)
    check("4. benign control (sustained activity not emerging)", len(benign_ov) == 0,
          f"promoted={len(benign_ov)} (prev-window busy -> 唔算 emerging)")

    # mock DB emerging case: prev 寂靜 + now surge -> promote (positive path with prev check)
    con = sqlite3.connect(str(mock_db), timeout=10)
    for i in range(6):
        ts = (now - _td(days=1)).isoformat()
        con.execute("INSERT INTO event_registry VALUES (?,?,?,?)",
                    (ts, "SURGE_ENTITY", "OTHER", ""))
    con.commit()
    con.close()
    mock_surge = [
        {"signal_id": "MOCK-SURGE", "title": "[SENTINEL G=-7.0 M=12] SURGE_ENTITY vs OTHER",
         "content": "Goldstein=-7.0 Mentions=12", "url": "https://example.com/3", "category": "SENTINEL",
         "evidence_status": "VERIFIED"},
    ]
    surge_signals = w.build_signals(mock_surge, cfg)
    surge_ov = w.compute_emerging_overrides(surge_signals, cfg, event_db=mock_db)
    check("4b. mock surge (prev quiet + now >=5) promotes", len(surge_ov) == 1,
          f"promoted={len(surge_ov)}")

    # --- 5. existing top-30 logic intact ---
    old = w.select_convergence_set(signals, cfg)  # 冇 override — 原 ranking
    new = w.select_convergence_set(signals, cfg, emerging_overrides=overrides)
    check("5. top-30 intact", len(old) == 30 and len(new) == 30,
          f"old={len(old)} new={len(new)}")

    # --- 6. override deterministic ---
    ov2 = w.compute_emerging_overrides(signals, cfg, event_db=event_db)
    check("6. deterministic", json.dumps(overrides, sort_keys=True) == json.dumps(ov2, sort_keys=True))

    # --- 7. provenance/reason recorded ---
    if overrides:
        rec = next(iter(overrides.values()))
        has_trail = all(k in rec for k in ("trigger_type", "entity", "degree_in_window",
                                           "goldstein_tone", "window_hours", "reason"))
        check("7. provenance/reason recorded", has_trail, f"keys={list(rec.keys())}")
    else:
        check("7. provenance/reason recorded", False, "no overrides to inspect")

    # --- 8. no LLM call (module has no LLM refs) ---
    src = open(str(Path(__file__).resolve().parent / "wm_signal_convergence.py"), encoding="utf-8").read()
    llm_refs = [x for x in ("IntelLLMClient", "chat.completions", "raw_generate", "OPENAI") if x in src]
    check("8. no LLM call", not llm_refs, f"refs={llm_refs}")

    print("=" * 70)
    print(f"EMERGING OVERRIDE REGRESSION: {PASS}/{PASS+FAIL} passed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
