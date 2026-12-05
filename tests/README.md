# Tests

These are the regression fixtures as they ran in the deployment. **None of them runs standalone** —
each opens the deployment's SQLite/Neo4j store or a local model file:

| fixture | needs |
|---|---|
| `fs9_regression.py` | the SQLite store + `id_final_spark_v2` runtime data |
| `fs10_regression.py` | the SQLite store + `fs10_final_spark` runtime data |
| `ab_test_falsifier.py` | the SQLite store (writes a temp copy of it) |
| `fs_emerging_override_regression.py` | the deployment's working directory and feed state |

They are published as reference: they show what the engine authors actually asserted (and where the
teeth were), not a suite you can run with `pytest`. To run one, point the `BASE`/DB constants at your own
store after importing the corresponding engine.

If you want a runnable example, start from `engines/claim_gate.py` — it is stdlib-only and exercises the
number-traceability gate without a data layer.
