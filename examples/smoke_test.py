#!/usr/bin/env python3
"""Smoke test: exercise the parts of the stack that run without the deployment's data layer.

    python examples/smoke_test.py

Every check prints PASS/FAIL and a one-line observation. Exit code 1 on any failure.
"""
from __future__ import annotations

import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engines"))

FAILS: list[str] = []


def check(name: str, cond: bool, note: str = "") -> None:
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"   [{note}]" if note else ""))
    if not cond:
        FAILS.append(name)


# --- 1. number traceability gate ---------------------------------------------------------------
import claim_gate

payload = {"collected": [{"value": 41}, {"value": 7}]}
clean = "The dataset has 41 items across 7 regions."
dirty = "The dataset has 41 items across 99 regions."

violations_clean = claim_gate.check_report_numbers(clean, payload)
violations_dirty = claim_gate.check_report_numbers(dirty, payload)
check("claim_gate: traceable numbers pass", len(violations_clean) == 0, str(violations_clean))
check("claim_gate: untraceable number is caught", len(violations_dirty) >= 1, str(violations_dirty)[:90])
annotated = claim_gate.annotate(dirty, violations_dirty)
check("claim_gate: annotates instead of dropping the report",
      dirty.split(".")[0] in annotated and len(annotated) > len(dirty), f"+{len(annotated)-len(dirty)} chars")

# --- 2. entity canonicalisation ---------------------------------------------------------------
import entity_canonical

variants = ["USA", "US", "U.S.", "UNITED STATES"]
keys = {entity_canonical.normalize_entity_name(v) for v in variants}
check("entity_canonical: country variants collapse to one key", keys == {"UNITED STATES"}, str(keys))
case_pair = {"syrian army", "Syrian Army", "SYRIAN ARMY"}
check("entity_canonical: case variants merge",
      len({entity_canonical.normalize_entity_name(x) for x in case_pair}) == 1,
      entity_canonical.normalize_entity_name("syrian army"))
check("entity_canonical: prefix-only token is an artifact",
      entity_canonical.is_artifact("[GDELT-Q4]") is True,
      f"is_artifact('[GDELT-Q4]')={entity_canonical.is_artifact('[GDELT-Q4]')}")
check("entity_canonical: prefix WITH an actor is not an artifact",
      entity_canonical.is_artifact("[GDELT-Q4] PRISON") is False)

# --- 3. source provenance ---------------------------------------------------------------------
import source_provenance

for url in ["https://www.reuters.com/world/x", "https://t.me/s/channel", "https://example.gov/report.pdf"]:
    prov = source_provenance.provenance_of_url(url)
    check(f"source_provenance: classifies {url.split('/')[2]}", bool(prov), str(prov)[:60])

# --- 4. ReDoS guard ---------------------------------------------------------------------------
import int_09_calibration

import asyncio

t0 = time.time()
benign = asyncio.run(int_09_calibration.safe_regex_check(r"^[a-z]+$", "hello"))
check("calibration: benign regex accepted", benign is True, f"{time.time()-t0:.3f}s")

risky = int_09_calibration._reject_risky_pattern(r"(a+)+$")
check("calibration: nested-quantifier ReDoS pattern refused at the pattern layer", risky is True)
safe = int_09_calibration._reject_risky_pattern(r"^[a-z]+$")
check("calibration: benign pattern passes the ReDoS pre-filter", safe is False)

# --- 5. QUBO hypothesis matrix ----------------------------------------------------------------
import int_03b_ach as ach

items = [
    {"id": "H1", "fields": ["A", "B"], "score": 0.9},
    {"id": "H2", "fields": ["C", "D", "E"], "score": 0.4},
]
try:
    q = ach.build_qubo_matrix(items)
    shape = (len(q), sum(len(v) if hasattr(v, "__len__") else 1 for v in q.values()))
    check("ach: QUBO matrix built from hypotheses", isinstance(q, dict) and len(q) > 0, f"keys={list(q)[:4]}")
except Exception as e:
    check("ach: QUBO matrix built from hypotheses", False, f"{type(e).__name__}: {e}")

# --- 6. QIA kernel demo -----------------------------------------------------------------------
import qia_core

try:
    out = qia_core.demo()
    check("qia_core: kernel demo returns a structured result", isinstance(out, dict) and len(out) > 0,
          f"keys={list(out)[:5]}")
except Exception as e:
    check("qia_core: kernel demo returns a structured result", False, f"{type(e).__name__}: {e}")

print()
if FAILS:
    print(f"FAILED ({len(FAILS)}): " + "; ".join(FAILS))
    raise SystemExit(1)
print("ALL SMOKE CHECKS PASS")
