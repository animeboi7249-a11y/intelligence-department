# Intelligence Department

An evidence-first analysis stack for agents that have to produce claims someone can check.

The department runs six engines over a stream of collected material and refuses to emit a conclusion it
cannot trace back to evidence. The interesting parts are the gates, not the collectors: what happens when
a claim has no source, when two hypotheses both fit, when a red team finds nothing, or when the data is
too thin to say anything at all.

Code comments are originally written in Chinese (Cantonese) — the design documents in `docs/` are too,
with English framing in this README.

---

## The six engines

| Engine | Module(s) | What it does | The refusal |
|---|---|---|---|
| **QIA core** | `qia_core.py`, `qia_memory_v1.py` | domain-neutral kernel: identity, goals, perception, reasoning, uncertainty, planning, decision, verification, evaluation, capability | an unverified memory never reaches retrieval |
| **ACH / QUBO** | `int_03b_ach.py`, `int_03b_ach_dynamic.py` | competing-hypothesis analysis as a QUBO, solved by simulated annealing (dimod) instead of per-cell LLM scoring — milliseconds, reproducible | a hypothesis matrix with no evidence cell is not scored |
| **Transfer Entropy** | `te_estimator_v1_ironclad.py`, `intel_te_engine_domain_agnostic.py` | direction of causality between series, with surrogate testing | a TE value below the surrogate band is reported as "no direction", never as a weak effect |
| **Topology / Sentinel** | `int_00s_shadow_sentinel.py`, `sentinel_*.py` | graph structure anomalies on a *shadow* graph, promoted to the main graph only after verification | noise stays in the shadow; the main graph is never polluted |
| **Evidence integrity** | `claim_gate.py`, `source_provenance.py`, `entity_canonical.py` | every number in a report must be traceable to a source; semantic gate + traceability gate | the report is **annotated**, never silently dropped |
| **Calibration** | `int_09_calibration.py` | judgment registry, async mechanical watcher (no LLM), dynamic 3σ circuit breaker | confidence is capped while the system is quarantined |

Supporting: `int_05_red_team.py` (generates counter-queries, forces re-collection, scores deterministically
— the LLM never decides the verdict), `int_05_nli_onnx.py` (offline NLI, ONNX), `int_08_analyst.py`
(mechanical score + source support), `int_03_fusion_engine.py`, `token_budget_gate.py`, `int_archive.py`.

## Design principles (from `docs/ID_ARCHITECTURE_THEORY_2026-09-11.md`)

1. **A claim without a source is not a finding.** The traceability gate annotates rather than deletes, so
   the failure stays visible.
2. **The LLM never decides a verdict.** It generates queries and prose; scoring, counting and thresholds
   are code.
3. **Falsification is mandatory.** A red team run that executes nothing produces no verdict — it is void,
   not "inconclusive".
4. **New structure enters quarantine first.** Shadow graph → verification → promotion; rejection leaves
   the main graph untouched.
5. **Thin evidence has a legal output.** `UNKNOWN` is allowed; guessing is not.
6. **Calibration is measured, not asserted.** Confidence is capped while the system is in quarantine, and
   the breaker trips on measured deviation.

## What is NOT in this repo

- The databases (SQLite/Neo4j), feed dumps, caches and logs from the running deployment — several GB of
  material that is not code.
- The operational glue with personal contact details (notification, account wiring).
- Anything outside the analysis stack.

The modules here are the engines as they ran; several expect the deployment's data layer (Neo4j, local
model files, feed readers). They are published as reference implementations of the gates, not as a
turnkey service.

## Does it run? How do I use it?

`USAGE.md` answers both with measured results: **42/42 engine modules import**, and
`python examples/smoke_test.py` passes **15/15** behavioural checks across six engines (number gate,
entity canonicalisation, provenance, ReDoS guard, QUBO matrix, QIA demo). Anything that needs the
deployment's data layer is named rather than pretended.

## Requirements

`requirements.txt` is split into core and heavy groups. The heavy group (torch, transformers, onnx,
sentence-transformers) is only needed by the NLI and embedding engines; the gate modules run on stdlib
plus numpy.

## Honest status

- These are the deployed engine files, lightly sanitised (paths and contact details), not a rewrite.
- Some entry points are CLI-shaped and expect the deployment's cron convention; they will not all run
  standalone out of the box.
- The four fixtures in `tests/` are deployment-bound (they open the SQLite/Neo4j store) and are shipped as
  reference — see `tests/README.md` for exactly what each one needs.
- The design documents describe the deployment's numbers (cron counts, database sizes) as of 2026-09;
  treat them as a snapshot, not as current facts.

## License

MIT — see `LICENSE`.
