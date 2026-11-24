# EGM Stage 6: Comprehension Test (on the recut)

Target: `spec.md` (recut, 114 lines). Reviewer: `egm:egm-comprehension` (isolated; read the runbook, both scripts, the evidence modules, the gates, the supervisor, the publication module, the budget module and the design patterns). Date: 9 Nov 2026, 16:05.

**Verdict: not executable from the document alone; §0 not yet decidable by a non-engineer owner.** A fresh engineer would have to ask the author at steps 1, 2, 4a, 4b, 6a/6b and 7.

## Blocker
- **B1. Step 4b cannot run as written.** `--stages judges --topics "Scientific Publishing"` resumes the Q4 run, and `topic_mismatch_problem` refuses a topic list different from the run's recorded list (all topics); a different list needs `--new-run`, which §3 forbids. `judges` is one stage running reconcile, duplicates (whole period, no topic argument), links and window; once 4b marks it `done`, 4d is skipped unless `--force`, which re-runs everything. Remedy: state the run's topic list; express 4b as per-topic Python calls (`judge_event_links_for_topic`, `judge_event_window_for_bundle(topics=[...])`) with exact calls; say whether 4d needs `--force` and what it re-spends.
- **B2. Steps 6a/6b name inputs the document lacks:** the 29 scenario names, the six exact `--topic` display strings (short names in §2 differ from the runbook's display names), the direction of "topic size order". Remedy: a topic → scenario table (or the one `latest_protocols` call that lists them) and "smallest first".
- **B3. Step 7 has no commands, inputs, expected result or budget mechanism.** The eight narrative keys are unlisted; `generate_bundle("quarterly", updates_only=True)` names no module and conflicts with §2's `generate_bundle(from_saved=False)`; "reviewer; owner reads; approval; exports" have no command, page or artefact; "$10" has no cap (`BudgetWatch` is wired only in the two scripts); `require_all_gates` in AC3 is never located. Remedy: write step 7 as runbook 4a's unlock → `review_and_repair` → lock → build → checks → approve sequence with module paths, the eight keys, where approval is clicked, the three export files, and "no cap; $3–6 measured".
- **B4. §0 is not decidable by a non-engineer.** The answers are argued through function names and file references. Missing: what Wiley sees under each answer; when each delivers; the cost of "Yes"; a numeric fallback trigger; the reversibility of "Yes"; what "three times on 9 Nov" means. Remedy: a table Answer / What Wiley sees / Ready when / Cost / Risk; a numeric trigger; one sentence on the three stops.

## Major
- M1. `--estimate` is described as "finish-from-here" but `_estimate` counts all window articles with no checkpoint subtraction; the 3,434 / $4.54 figure cannot be reproduced from the named command. Give the query that produced 3,434 or correct the description.
- M2. Step 4a asks the reader to design code (the refusing `call_agent` stub; the count is `stats["proposed"]`; the refusal may raise before stats return; "$0.10" has no mechanism). Give the snippet or a `--count-proposals` flag.
- M3. §2 cites `(4790-4900)` and `(5141)` without a file; `_LINK_MIN` and `_LINK_JUDGE_BATCH` are in `wiley_event_extraction.py`. File prefix on every reference.
- M4. The `judges` stage includes judges the spec neither costs nor decides: reconcile, the decider (re-spend on resume unstated), precedence (`WILEY_PRECEDENCE_APPLY=1` only; Bright Data from a shared 150-a-day host budget). "The three judges" are never named.
- M5. "Retrieval also admits articles that extraction then reads" contradicts the stage order; retrieval extracts its own hits (`_handoff_gate`). One sentence.
- M6. "Background jobs off" names no check or switch; the script exits 2 if the evidence monitor holds the lock. Name the three jobs, the switch and the check.
- M7. Step 1: which tree holds `q4-cycle`, whether it exists, where the migrations live, what "done" looks like.
- M8. Under "Yes" the change is understated: `_coverage_stage_gate` has no topic notion, and `gates_from` also runs `_handoff_gate`, `_protocol_ledger_gate` and `_undecided_link_gate`, which would block un-run topics. Either list every gate "Yes" touches or say in §0 that "Yes" is a multi-gate code change, not a label.
- M9. No timeline anywhere. Add a duration column from done stages' timestamps and the pilot's figures.
- M10. Steps 2, 3, 5, 4a, 4c, 6a/6b, 7 have no expected result (exit codes, `--status` showing `done`, `state=ready|qualified|blocked`).
- M11. Step 4b's "record the Opus cost per proposal batch and per window batch" is impossible by §3 item 4 (costs readable only by time window; `_call_agent` carries no tag). Tag first, or say 4b measures the combined cost.

## Terms used before definition
The six stage names; brief vs bundle vs "brief payload"; scenario states `blocked/missing/stale/qualified`; "the October rule", "stopped on 21 Oct", "three times on 9 Nov"; fourteen vs sixteen review rounds; run id and checkpoints (cite `_stage_extraction`/`ExtractionCheckpoint`, table `wiley_extraction_batches`); "live, deck-included or historical rows", "merged-away"; **Jev** (never defined; the whole cost argument rests on it); "p ≥ 0.6", "proposals"; "the controller", "evidence pack", "argument"; Forecast Tracker; three different "ledgers" (search, usage, narrative); "chapter cycle", "`[n]` gate"; reviewer, narrative review, writers; "the approval"; "decider"; Jev cache; tracker / evidence monitor / engine worker; `q4-cycle`, `ev_*`/`rt_*`; provider names and "per intent"; "eight narrative keys", "locked prose"; "forecasts of record", "chapters".

## Claims not checkable from the named files
The approval-clearing lines and `generate_bundle` signature (file not named); the agent files' models; every `llm_usage_log` figure (query not given; Jev rate absent from `RATES`); the `extracted_events` counts (query not given); "180 batches, 90 minutes"; the controller's behaviour and per-scenario figure (controller file not supplied); extraction cost given three ways ($77.29, "$85", "$87 … $77 of it").

## Nit
- N1. "in both directions (73,754 pairs)" reads as 2×; pairs = events × scenarios, both directions per pair.
- N2. Coverage "$0.60" vs "~$1".
- N3. Move `STATE_WORDS[...]` literals to a footnote; quote only the labels in the owner-facing sentence.
- N4. "Where checked" for checkpoints should point to `_stage_extraction`/`ExtractionCheckpoint`.
- N5. The three reasons for withdrawing v1 depend on §1; cross-reference.
- N6. Commands omit interpreter and venv; make the table copy-pasteable.
- N7. Say which runbook §4 subsection gains the table.

## Strengths
Alternatives evaluated with reasons; two §0 answers with a recommendation and its reason; non-goals, risks and acceptance present and specific; §5 separates measured from estimated and names the swing item; per-step stop rules.
