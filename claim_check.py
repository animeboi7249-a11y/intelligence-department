#!/usr/bin/env python3
"""claim_check.py - mechanical grounding check for generated prose.

Pattern adapted from flycoin's `voice.py` (fruitflydev/flycoinrh, MIT):
every number in a draft must be traceable to the fact packet it was written
from; anything else is a fabrication risk, so the draft is rejected instead of
being softened by a prompt.

Why a script and not a prompt: a rule that is never mechanically enforced is
not a rule. This returns a real exit code so a pipeline can gate on it.

USAGE
    python claim_check.py --facts facts.json draft.md
    python claim_check.py --facts facts.json --ignore '^\\d+\\.\\d+$' draft.md
    cat draft.md | python claim_check.py --facts facts.json -
    python claim_check.py --facts facts.json --json draft.md

EXIT CODES
    0  clean - every number traced to the packet
    1  violations - at least one number could not be traced
    2  usage / IO / parse error

MATCHING RULES (documented so the verdict is never a mystery)
    * Numbers inside `code spans` and URLs are ignored: they are quoted
      artefacts, not claims (e.g. a version string or an event code).
    * A token matches if v, v/100 or v*100 is within --tol of any number
      found in the packet (so "45.8%" matches a packet value of 0.458).
    * The packet is scanned recursively - numbers in strings count too,
      which is what makes a mixed-format facts.json usable.

HONEST LIMITS - read before trusting a green run
    * It checks ARITHMETIC TRACEABILITY, not truth. A number that is in the
      packet but attached to the wrong subject still passes.
    * It cannot catch qualitative lies ("we tested this extensively").
    * A strict run will flag legitimate derived values (sums, differences,
      ratios). That is deliberate: either add them to the packet or pass
      --ignore. Do not silence violations by widening --tol.
"""

from __future__ import annotations

import argparse
import json
import re
import sys

NUM_RE = re.compile(r"(?<![\w.])[-+]?\d[\d,]*(?:\.\d+)?(?:[eE][-+]?\d+)?%?(?![\w])")
CODE_SPAN_RE = re.compile(r"`[^`]*`")
URL_RE = re.compile(r"https?://\S+")
FENCE_RE = re.compile(r"^\s*```")


def to_float(token: str):
    t = token.rstrip("%").replace(",", "")
    try:
        return float(t)
    except ValueError:
        return None


def collect_numbers(obj, out: set) -> None:
    """Recursively gather every number reachable in the packet."""
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        out.add(float(obj))
        return
    if isinstance(obj, str):
        for m in NUM_RE.finditer(obj):
            v = to_float(m.group(0))
            if v is not None:
                out.add(v)
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            collect_numbers(str(k), out)
            collect_numbers(v, out)
        return
    if isinstance(obj, (list, tuple)):
        for v in obj:
            collect_numbers(v, out)


def matches(value: float, packet: set, tol: float) -> bool:
    for cand in (value, value / 100.0, value * 100.0):
        for p in packet:
            if abs(cand - p) <= tol * max(1.0, abs(p)):
                return True
    return False


def strip_noise(text: str) -> str:
    """Blank out code spans / fences / URLs, preserving line structure."""
    def blank(m):
        return " " * len(m.group(0))

    out_lines = []
    in_fence = False
    for raw in text.splitlines():
        if FENCE_RE.match(raw):
            in_fence = not in_fence
            out_lines.append(" " * len(raw))
            continue
        line = " " * len(raw) if in_fence else raw
        if not in_fence:
            line = URL_RE.sub(blank, line)
            line = CODE_SPAN_RE.sub(blank, line)
        out_lines.append(line)
    return "\n".join(out_lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="Check that every number in a draft exists in the fact packet.")
    ap.add_argument("draft", help="draft file, or - for stdin")
    ap.add_argument("--facts", required=True, help="JSON fact packet the draft was written from")
    ap.add_argument("--tol", type=float, default=1e-6, help="relative tolerance (default 1e-6)")
    ap.add_argument("--ignore", action="append", default=[],
                    help="regex for NUMBER TOKENS to ignore (repeatable), e.g. '^\\d+\\.\\d+$' for versions")
    ap.add_argument("--banned", action="append", default=[],
                    help="regex for BANNED PHRASES to flag anywhere in the draft (repeatable)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args()

    try:
        with open(args.facts, "r", encoding="utf-8") as fh:
            packet_raw = json.load(fh)
    except Exception as exc:  # noqa: BLE001
        print(f"claim_check: cannot read facts packet: {exc}", file=sys.stderr)
        return 2

    try:
        if args.draft == "-":
            text = sys.stdin.read()
        else:
            with open(args.draft, "r", encoding="utf-8") as fh:
                text = fh.read()
    except Exception as exc:  # noqa: BLE001
        print(f"claim_check: cannot read draft: {exc}", file=sys.stderr)
        return 2

    packet = set()
    collect_numbers(packet_raw, packet)
    ignores = [re.compile(p) for p in args.ignore]
    banned = [re.compile(p) for p in args.banned]

    cleaned = strip_noise(text)

    violations = []
    for lineno, line in enumerate(cleaned.splitlines(), 1):
        for m in NUM_RE.finditer(line):
            tok = m.group(0)
            if any(r.search(tok) for r in ignores):
                continue
            v = to_float(tok)
            if v is None or matches(v, packet, args.tol):
                continue
            start = max(0, m.start() - 40)
            end = min(len(line), m.end() + 40)
            violations.append({
                "kind": "untraced_number",
                "line": lineno,
                "token": tok,
                "context": line[start:end].strip(),
            })
        for r in banned:
            if r.search(line):
                violations.append({
                    "kind": "banned_phrase",
                    "line": lineno,
                    "token": r.pattern,
                    "context": line.strip()[:100],
                })

    if args.json:
        print(json.dumps({
            "draft": args.draft,
            "packet_numbers": len(packet),
            "violations": violations,
            "clean": not violations,
        }, indent=2, ensure_ascii=False))
    else:
        print(f"claim_check: packet has {len(packet)} distinct number(s); draft = {args.draft}")
        if not violations:
            print("CLEAN - every number traced to the packet")
        else:
            print(f"REJECT - {len(violations)} violation(s):")
            for v in violations:
                print(f"  line {v['line']:>4}  [{v['kind']}] {v['token']!r}  ...{v['context']}...")

    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
