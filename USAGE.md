# Usage

Two questions: **does it run**, and **how do I use it**. Both answered below with measured results.

Tested 2026-12-05 on Windows 11 / Python 3.11 (numpy, dimod, networkx, pydantic, torch present).

---

## 1. Does it work?

### Import check — measured

All **42 engine modules import successfully**:

```
IMPORT OK: 42/42
```

### Behaviour check — measured

`python examples/smoke_test.py` runs 15 assertions across six engines:

```
PASS  claim_gate: traceable numbers pass
PASS  claim_gate: untraceable number is caught            [token '99']
PASS  claim_gate: annotates instead of dropping the report [+112 chars]
PASS  entity_canonical: country variants collapse to one key   [{'UNITED STATES'}]
PASS  entity_canonical: case variants merge               [SYRIAN ARMY]
PASS  entity_canonical: prefix-only token is an artifact  [is_artifact('[GDELT-Q4]')=True]
PASS  entity_canonical: prefix WITH an actor is not an artifact
PASS  source_provenance: classifies www.reuters.com       [wire]
PASS  source_provenance: classifies t.me                  [unknown]
PASS  source_provenance: classifies example.gov           [unknown]
PASS  calibration: benign regex accepted                  [0.007s]
PASS  calibration: nested-quantifier ReDoS pattern refused at the pattern layer
PASS  calibration: benign pattern passes the ReDoS pre-filter
PASS  ach: QUBO matrix built from hypotheses              [keys=[(0, 0), (1, 1)]]
PASS  qia_core: kernel demo returns a structured result   [keys=['verification', 'evaluation_overall', 'health']]

ALL SMOKE CHECKS PASS
```

### What does NOT run standalone

- The four fixtures in `tests/` — they open the deployment's SQLite store (see `tests/README.md`).
- Engines that read the graph or the judgment registry (Neo4j), local NLI model files, or feed readers.
  They import fine; they need data before they do anything.

## 2. How to use it

### Install

```bash
pip install -r requirements.txt          # heavy group optional
```

Minimum for the gates and the solver: `numpy`, `dimod`, `networkx`, `pydantic`.

### The number-traceability gate (the most reusable piece)

```python
import sys; sys.path.insert(0, "engines")
import claim_gate

payload = {"collected": [{"value": 41}, {"value": 7}]}
report  = "The dataset has 41 items across 99 regions."

violations = claim_gate.check_report_numbers(report, payload)
# [{'kind': 'untraced_number', 'line': 1, 'token': '99', 'context': '...'}]

annotated = claim_gate.annotate(report, violations)
# the report is returned WITH an annotation block; nothing is dropped
```

Rules it enforces: a number in prose must appear in the payload; the failure is **annotated**, so a
reader sees both the claim and the fact that it could not be traced.

### Entity canonicalisation (stop one entity becoming five nodes)

```python
import entity_canonical as ec
ec.normalize_entity_name("USA")        # 'UNITED STATES'
ec.normalize_entity_name("United States")  # 'UNITED STATES'
ec.normalize_entity_name("syrian army")    # 'SYRIAN ARMY'
ec.is_artifact("[GDELT-Q4]")               # True  (prefix only, no actor)
ec.is_artifact("[GDELT-Q4] PRISON")        # False
```

### Source provenance

```python
import source_provenance as sp
sp.provenance_of_url("https://www.reuters.com/world/x")   # 'wire'
sp.provenance_of_url("https://t.me/s/channel")            # 'unknown'
```

### ReDoS-safe regex (calibration engine)

```python
import asyncio, int_09_calibration as cal
asyncio.run(cal.safe_regex_check(r"^[a-z]+$", "hello"))   # True
cal._reject_risky_pattern(r"(a+)+$")                      # True  (refused at the pattern layer)
```

Two layers: the pattern pre-filter rejects nested quantifiers outright, and the async deadline (2 s)
stops anything that slips through. The comment in the source is honest about why: `asyncio.wait_for`
cancels the *wait*, not the thread, so the pattern layer is the real defence.

### Competing-hypothesis analysis (ACH → QUBO)

```python
import int_03b_ach as ach
items = [{"id": "H1", "fields": ["A", "B"], "score": 0.9},
         {"id": "H2", "fields": ["C", "D", "E"], "score": 0.4}]
q = ach.build_qubo_matrix(items)      # dict keyed by (i, j)
```

Solves with `dimod` simulated annealing — no per-cell LLM scoring, so the result is reproducible.

### QIA kernel

```python
import qia_core
result = qia_core.demo()   # {'verification': ..., 'evaluation_overall': ..., 'health': ...}
```

## 3. Honest limits

- These are deployed engine files, sanitised — not a library with a stable API. Function names may change
  upstream.
- Several engines assume a schema (Neo4j labels, SQLite tables) that is not published. Read the module
  header comments before wiring them.
- The smoke test asserts the behaviour I could verify here; it is not a substitute for the deployment's
  own fixtures.
