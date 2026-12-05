"""claim_gate.py - number traceability gate for the Intel LLM report layer.

Sits beside the existing semantic gate (`intel_data_sufficiency_guard`) and
follows the same local convention: ANNOTATE the report, never silently drop it.
The difference is what it checks: that gate judges semantics, this one checks
arithmetic traceability - every number written by the LLM must already exist in
the mechanical `math_payload` it was given.

Core logic lives in `scripts/claim_check.py` (shared with the rest of the
fleet); this module only adapts it to the Intel pipeline's shape.

Usage (manual):
    python claim_gate.py --payload payload.json --report report.md
    python claim_gate.py --payload payload.json -   < report.md
Exit codes: 0 clean, 1 violations found, 2 usage/IO error.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import pathlib
import sys
from typing import Any

_CLAIM_CHECK = pathlib.Path(__file__).resolve().parent.parent / "claim_check.py"


def _load_core():
    """Load scripts/claim_check.py by path (it is not on sys.path)."""
    spec = importlib.util.spec_from_file_location("_claim_check_core", _CLAIM_CHECK)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load claim_check core at {_CLAIM_CHECK}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check_report_numbers(text: str, payload: Any, ignore_patterns=None):
    """Return a list of violations: numbers in `text` absent from `payload`.

    Each violation is a dict: {kind, line, token, context}. Empty list = clean.
    Raises ImportError only if the shared core is missing.
    """
    core = _load_core()
    packet: set = set()
    core.collect_numbers(payload, packet)

    ignores = [__import__("re").compile(p) for p in (ignore_patterns or [])]
    cleaned = core.strip_noise(text)

    violations = []
    for lineno, line in enumerate(cleaned.splitlines(), 1):
        for m in core.NUM_RE.finditer(line):
            token = m.group(0)
            if any(r.search(token) for r in ignores):
                continue
            value = core.to_float(token)
            if value is None or core.matches(value, packet, 1e-6):
                continue
            start = max(0, m.start() - 40)
            end = min(len(line), m.end() + 40)
            violations.append({
                "kind": "untraced_number",
                "line": lineno,
                "token": token,
                "context": line[start:end].strip(),
            })
    return violations


def annotate(report_text: str, violations) -> str:
    """Prepend the same style of banner the semantic gate uses."""
    tokens = ", ".join(sorted({v["token"] for v in violations})[:12])
    banner = (
        f"> [CLAIM GATE] {len(violations)} 個數字追唔到機械 payload — "
        f"未經核對, 只可當草稿: {tokens}\n> "
        + "\n> ".join(f"line {v['line']}: {v['token']} — {v['context'][:90]}" for v in violations[:8])
        + "\n\n"
    )
    return banner + report_text


def main() -> int:
    ap = argparse.ArgumentParser(description="Check Intel LLM report numbers against math_payload.")
    ap.add_argument("--payload", required=True, help="math_payload JSON file")
    ap.add_argument("--report", required=True, help="report file, or - for stdin")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    try:
        payload = json.loads(pathlib.Path(args.payload).read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(f"claim_gate: cannot read payload: {exc}", file=sys.stderr)
        return 2
    try:
        text = sys.stdin.read() if args.report == "-" else pathlib.Path(args.report).read_text(encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        print(f"claim_gate: cannot read report: {exc}", file=sys.stderr)
        return 2

    violations = check_report_numbers(text, payload)
    if args.json:
        print(json.dumps({"violations": violations, "clean": not violations}, indent=2, ensure_ascii=False))
    else:
        if not violations:
            print("CLEAN - every number in the report traces to the payload")
        else:
            print(f"REJECT - {len(violations)} untraced number(s):")
            for v in violations:
                print(f"  line {v['line']:>4}  {v['token']!r}  ...{v['context']}...")
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
