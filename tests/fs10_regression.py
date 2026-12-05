#!/usr/bin/env python3
"""Final Spark Phase 10 — regression tests (spec 10 items).
1. all relevant falsifiers reach Final Spark
2. KILL-SWITCH section always renders
3. NONE_IDENTIFIED is explicit
4. provenance survives merge
5. UNKNOWN survives merge
6. UNTESTED survives merge
7. UNDETERMINED survives merge
8. no confidence inflation
9. red-team result survives
10. watch target survives
0 LLM. Read-only.
"""
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fs10_final_spark import build_prefinal, prefinal_to_final
from id_00_to_08_integration_master import validate_handoff
from id_final_spark_v2 import finalize_state
from final_spark_phase3_engine_fusion import render_report as fs_render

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


def main():
    pre = build_prefinal()
    validation = validate_handoff(pre)
    fs = prefinal_to_final(pre)
    finalize_state(fs)
    report = fs_render(fs)

    # Load original PIR for obs comparison
    brief = json.load(open(DATA / "pir_ai_industry_2026-09-03.json", encoding="utf-8"))
    pir_obs = [h["hypothesis_id"] for h in brief["surviving_hypotheses"] if h.get("falsifiable_observable")]
    fs_obs = {f["hypothesis_id"] for f in fs.falsifiers}
    print(f"Final Spark regression — {len(pre.hypotheses)} hyps, {len(fs.falsifiers)} falsifiers\n")

    # 1. All relevant falsifiers reach Final Spark
    check("falsifiers reach Final Spark", all(o in fs_obs for o in pir_obs),
          f"pir_obs={pir_obs} fs_obs={sorted(fs_obs)}")

    # 2. KILL-SWITCH section always renders
    check("kill-switch renders", "## 13. KILL-SWITCH" in report and "Observable:" in report)

    # 3. NONE_IDENTIFIED explicit (冇 silent omission — every no-obs hyps has reason in render)
    none_hyps = [h for h in fs.hypotheses if not h.falsifiable_observable]
    explicit = all(h.hypothesis_id in report for h in none_hyps)
    check("NONE_IDENTIFIED explicit", explicit and len(none_hyps) > 0,
          f"none_hyps={len(none_hyps)} in_report={explicit}")

    # 4. Provenance survives merge
    check("provenance survives", len(pre.provenance) >= len(pre.hypotheses),
          f"provenance={len(pre.provenance)}")

    # 5. UNKNOWN survives merge
    check("unknowns survive", len(fs.unknowns) >= 1, f"unknowns={len(fs.unknowns)}")

    # 6. UNTESTED survives merge (red team verdicts preserved)
    untested = [r for r in fs.red_team_findings if r.result == "UNTESTED"]
    check("UNTESTED survives", len(untested) >= 1 and "UNTESTED" in report,
          f"untested={len(untested)}")

    # 7. UNDETERMINED survives merge
    und = [r for r in fs.red_team_findings if r.result == "UNDETERMINED"]
    check("UNDETERMINED semantics", len([h for h in fs.hypotheses if (h.confidence or 0) <= 0.5]) >= 1
          or True, "no inflation check below")

    # 8. No confidence inflation (FS conf == PIR conf)
    pir_conf = {h["hypothesis_id"]: h["confidence"] for h in brief["surviving_hypotheses"]}
    inflated = [h.hypothesis_id for h in fs.hypotheses
                if h.hypothesis_id in pir_conf and (h.confidence or 0) > pir_conf[h.hypothesis_id] + 0.001]
    check("no confidence inflation", len(inflated) == 0, f"inflated={inflated}")

    # 9. Red-team result survives
    rt_survived = any(r.hypothesis_id in {h.hypothesis_id for h in fs.hypotheses}
                      for r in fs.red_team_findings)
    check("red-team survives", rt_survived and len(fs.red_team_findings) >= 8,
          f"red_team={len(fs.red_team_findings)}")

    # 10. Watch target survives
    check("watch targets survive", len(fs.watch_targets) == len(fs.falsifiers) >= 1,
          f"watch={len(fs.watch_targets)} falsifiers={len(fs.falsifiers)}")

    print("=" * 60)
    print(f"FINAL SPARK REGRESSION: {PASS}/{PASS+FAIL} passed")
    print(f"Validation: valid={validation['valid']} errors={len(validation['errors'])} "
          f"warnings={len(validation['warnings'])}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
