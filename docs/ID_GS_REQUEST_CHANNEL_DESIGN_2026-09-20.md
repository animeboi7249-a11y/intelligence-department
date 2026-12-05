# ID → GS request channel: DESIGN (review only — no code written)
**Date:** 2026-09-20 · **Author:** 001 · **Status:** DESIGN v2 — awaiting Commander review
**Commander decisions this implements:** (1) ID serves GS tasks only; (2) *"just no LLM"* — ID's
mechanical collection keeps running; (3) channel = **request-triggered (option B)**;
(4) **the LLM lock does not apply to GS** — GS's request IS the trigger, no extra human gate; what
bounds spend is a measured cost cap, not a permission step.

## 1. Purpose

Today the only channel that answers GS's intelligence needs is a **GS-side weekly job**
(`GS-IR-narrow-channel`, Mon 09:30, monitor-gated by `futu_ir_watch.py`): it fires on a schedule and
only when the candidate pool changes — it is **not** "ID answers when GS asks".

This design makes the channel **request-driven and ID-owned**, while keeping ID's default posture at
**zero LLM**: ID continues its mechanical data collection; the LLM runs ONLY for a GS request.

## 2. Verified current state (measured 2026-09-20, not remembered)

| Item | State |
|---|---|
| `ID manager` profile cron | 13 jobs; **1 LLM agent job** (`每日情報分析`) **disabled**; the other 12 are `no_agent=True` scripts |
| `intel` profile cron | 0 jobs |
| main-profile ID cron | 12 paused; **1 enabled** = `intel-gdelt-monitor-30m` (mechanical GDELT, 0 LLM) |
| LLM/API calls in the 9 enabled ID scripts | **0 hits each** |
| LLM gate | `scripts/intel_dept/.env` → `INTEL_LLM_ENABLED=0`; nothing sets it to 1 |
| GS subject to that lock? | **No** — `INTEL_LLM_ENABLED` appears in no GS script; GS already runs 3 enabled LLM jobs (`GS-IR-narrow-channel`, `GS-Futu-COA`, `GS-R-red-team`) |
| Offline LLM-calling script not wired to any job | `scripts/intel_dept/ab_test_falsifier.py` (Ollama + DeepSeek A/B) — no enabled job invokes it |

Conclusion: **"no LLM" already holds for ID**, and the lock is ID-scoped (it does not gate GS).

## 3. Design

### 3.1 Components

| Component | Owner | LLM? | Job |
|---|---|---|---|
| `scripts/gs_ir_request.py` | GS | none | writes ONE request file, validates it, enforces queue + cap rules |
| `scripts/ir_request_watch.py` | ID | none | the **only always-on piece**: prints a deterministic digest of open requests. Identical output → the agent never runs |
| ID evidence job (cron, `ID manager` profile) | ID | **yes, on demand** | reads an open request, gathers cited evidence, writes the brief + receipt |

No authorization component: GS's request is the trigger (decision 4).

### 3.2 Request lifecycle (state machine)

```
SUBMITTED ──watcher sees it──► IN_PROGRESS ──► SERVED   (brief written + receipt)
    │                                              └─► FAILED (no brief; reason logged)
    ├── over cap / one already open ──► REFUSED  (terminal, logged; never silently queued)
    └── past deadline unserved ────────► EXPIRED (terminal; no zombie request)
```
Rules: **at most 1 request in {SUBMITTED, IN_PROGRESS}**; a new submit while one is open is
REFUSED, not queued. Every transition appends to a hash-chained `gs/trading/ir_requests.jsonl`
(same recipe as `trades.jsonl`: `prev` + sha256[:16]).

### 3.3 Request schema (strict; refused if incomplete)

```json
{"request_id": "IR-20260920-001", "ts": "...", "requester": "GS",
 "policy_version": "v1.2", "codes": ["HK.00700", "US.AAPL"],
 "questions": ["regulatory action in the last 30 days?"],
 "reason": "layer-2 evidence gate for a frozen decision",
 "deadline": "2026-09-21T09:00:00+09:00", "max_cost_usd": 0.05}
```
`codes` capped at ≤5 per market; `questions` bounded in length — a request is a *narrow* ask, not
"research the market".

### 3.4 Guardrails

1. **Trigger = GS's request** (the lock does not apply to GS — verified). No human Y/N step, so the
   channel answers at machine speed; the bound on spend is guardrail 2, not a permission.
2. **Cost cap, measured.** `max_cost_usd` per request (default 0.05) + caps of 1 request/day and
   2/week. Enforced at submit (REFUSED over cap) AND after the run: `scripts/session_cost.py` is
   read back and compared with the cap. A breach auto-pauses the ID evidence job and reports.
   Never an estimated cost.
3. **Report-only write access.** The ID job may write ONLY `gs/trading/brief_<date>.md` and its
   receipt line in `gs/trading/ir_requests.jsonl`. It may NOT write the GS decision store, may NOT
   propose buys/sells, may NOT score names, must answer `UNKNOWN` when a source is missing, must
   cite source + date per claim, and must sanitise anything leaving the department.

### 3.5 Timing

Watcher every 30 min, JST daytime, Mon–Fri (a cheap gate: zero LLM when nothing changed). A request
written before the weekly COA (Mon 10:00) is served the same morning, so evidence exists **before** a
decision is frozen — which is the whole point.

## 4. Files

**New:** `scripts/gs_ir_request.py`, `scripts/ir_request_watch.py`,
`cql/regressions/ir_request_channel.py` (fixture), plus the ID-side cron job in the `ID manager`
profile and the brief writer inside that job's prompt.
**Modified (later, not in the first cut):** `scripts/futu_coa_pack.py` — optionally emit a request
when a plan is evidence-blocked.
**Unchanged:** every ID mechanical job (Commander: "just no LLM"), GS's decision authority,
`gs/trading/trades.jsonl`, the existing weekly `GS-IR-narrow-channel` (fallback — see D4).

## 5. Invariants (each becomes an assertion)

1. No open request → the LLM job never runs (watcher output identical → gate skips).
2. At most one open request; a second submit is REFUSED at submit time.
3. A request over the cost cap is REFUSED before the agent can see it.
4. Expiry is always terminal — no request sits unresolved forever.
5. Measured cost per request ≤ `max_cost_usd`; a breach auto-pauses the channel (no silent overspend).
6. The ID job cannot write the GS decision store (asserted by a file-write inventory in the fixture).
7. Every request/transition is in the hash chain and the chain verifies.
8. Duplicate watcher ticks and restarts cannot serve one request twice (idempotent by `request_id`).

## 6. Test plan (`cql/regressions/ir_request_channel.py`)

Isolated HOME (use **GS_DIR** for the gs store — the isolation mistake made on 2026-09-19) plus a
scripted "agent" that records whether it was invoked.

| # | Injected | Assertion |
|---|---|---|
| R1 | no request | watcher output stable, agent never invoked |
| R2 | request over the cost cap | REFUSED at submit, agent never invoked |
| R3 | valid request | invoked exactly once; receipt written |
| R4 | same request, watcher ticks again | not invoked twice (idempotent) |
| R5 | second request while one is open | REFUSED at submit |
| R6 | deadline passes with no service | EXPIRED, terminal, agent never invoked |
| R7 | measured cost over cap | job auto-paused + alert |
| R8 | agent attempts to write the gs decision store | refused/absent (inventory check) |
| Teeth | remove the cap/queue check | R2/R5 must FAIL (the guard is load-bearing) |

## 7. POLICY DECISIONS REQUIRED (not assumed)

- **D1** *(resolved)* Authorization: **none** — GS's request is the trigger; the lock does not apply to GS.
- **D2** Cap numbers: `max_cost_usd` per request, requests/day, requests/week (proposed 0.05, 1, 2).
- **D3** Deadline window (proposed 24h) and whether an expired request may be resubmitted unchanged.
- **D4** Does the existing weekly `GS-IR-narrow-channel` stay as a fallback, or is it retired once
  this channel has served its first real request? **Do not retire it before that** — it is the only
  current feeder.
- **D5** May ID cite its own internal/WM databases in a brief, or only public external sources?

## 8. Non-goals

No standing LLM job in ID; no change to ID's mechanical collection (explicitly allowed to continue);
no trade authority for ID; no automatic promotion of anything ID writes into GS policy; no new
always-on process beyond the one zero-LLM watcher.

## 9. Rollback

One switch: pause the ID evidence job → ID is dormant again; requests accumulate as files and expire
harmlessly. Nothing else in ID or GS depends on this channel.

## 10. Answer-format contract (added 2026-09-21, Commander F1+F3+F4)

Measured break: `futu_coa_pack.py` credits a code only when its section carries
`evidence_sufficient: yes`. That requirement existed ONLY in the coa_pack parser and in the
GS-side job prompt; the ID-side job prompt never mentioned it. Result: ID delivered a 47,261-byte
brief with a URL and date on every claim, and `--digest` measured `answered=none` -- GS held the
evidence and scored it as zero layer-2. Read-only experiment: the same brief with one marker line
added per code scored `answered=9` (the 10th, US.DB, was missed because its section header was not
the canonical code -- the contract governs the header spelling too).

Three mechanisms now hold the contract:

- **F1 -- the format travels WITH the request.** `gs_ir_request.py submit` writes `ANSWER_FORMAT`
  into the request record, i.e. the exact record the answering seat reads. No prompt-only contract.
- **F3 -- split artefact names.** ID writes `brief_id_<date>.md`, the GS-side job writes
  `brief_<date>.md`. A `brief*.md` glob still finds both, but every artefact is attributable to
  exactly one writer, and the two can no longer overwrite each other.
- **F4 -- artefact checks** (`ir_unserved_alert.py`): (a) a SERVED receipt must point at a file that
  exists, is non-empty and carries at least one source URL; (b) if the GS-side job reports ok while
  that day’s `brief_<date>.md` is missing or older than the run, that is an alert -- on
  2026-09-21 that job hit a web_search guardrail, wrote nothing and still reported ok.

Regression: `cql/regressions/ir_channel_repair.py` guards G13-G15; all fail against the pre-F1/F4
scripts, so the guards have teeth.
