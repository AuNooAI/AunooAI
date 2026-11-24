# EGM Stage 5 re-audit (on the recut)

Target: `spec.md` (recut, 114 lines). Reviewer: `egm:egm-zoom-out`, isolated, with the previous report and `spec_v1.md`. Date: 9 Nov 2026, 16:10.

**Verdict: not ready, but close.** B1, B2 and M1–M8 of the first review are resolved in substance. One step is refused by the code it names; the "Yes" answer in §0 is described one way in §0 and another in §4; two of the §3 efficiency items are speculative work that would change who decides.

## Disposition of the previous findings
B1 resolved (§0 is the release decision alone; §4 is the existing job per stage). B2 resolved in design but reintroduced in step 4b. M1 resolved but "Yes" described two ways. M2–M8 resolved (assessment CLI flags confirmed; retrieval mandatory confirmed; 14,933 count, cascade and Opus 5 in all three judge agent files confirmed; pairwise scaling moot once the decider is done; serial cost reading; untracked code commit step).

## Blocker
**B1. Step 4b is refused by the job and would break 4d.** `--stages judges --topics "Scientific Publishing"` on the Q4 run (topics: all) is refused by `topic_mismatch_problem`; the script exits 2 and offers `--new-run`, which the spec forbids. Had it run, `judges` would be marked `done` for the whole run and 4d would be skipped without `--force`. Remedy (no code change): make 4b a direct Python call, `judge_event_links_for_bundle("quarterly", "Q4 2026", topics=["Scientific Publishing"])` then `judge_event_window_for_bundle(..., topics=[...])`, under `BudgetWatch` and the topic lock; `evidence_run.judges` stays `pending`; 4d then runs `--stages judges` over all topics and Scientific Publishing costs nothing the second time (the window judge skips rows already ruled on the same window and text hash; the link judge sends only undecided or changed links). Fold 4a in: the proposal count comes from the call_agent tally.

## Major
- **M1. "Yes" is two different plans.** §0's version (skip the judges for un-run topics) needs per-topic stage state, the thing the first review rejected; §4's version (after steps 2–5 for all topics, skip 24 assessments) needs `bundle_state_from` to let `stale`/`missing` through and `freeze_publication`'s refusal of prose written against another assessment version relaxed, saves $61–$153, and gives up traceability on 24 of 29 verdicts. Pick §4's version and say so; the "No" recommendation gets stronger.
- **M2. Steps 6 and 7 double-pay.** Every build runs `_prepare_assessments` (on by default), handing to the controller every scenario with no record, a stale record or a transient block, up to three passes, with no cap (`generate_bundle` has no budget argument). Run step 7 with `WILEY_ASSESS_IN_BUILD=0`; if the build ends `blocked` on stale scenarios, re-run those by name with the step 6 command and its cap, then build again.
- **M3. §3 item 2 (window pre-filter from `date_basis`) changes who decides.** `date_basis = "stated"` comes from the extractor model's own output; the window judge exists because extractor dates put events in the window the article never dated. Delete; keep the count as an open check.
- **M4. §3 item 3 (Sonnet vs Opus agreement study) is work the code cannot do as written** (`_call_agent` has no model override) and nothing in the requirement asks for it. Delete or make it conditional on 4b's measured cost.
- **M5. The §5 range omits the Opus link pass** (unknown until 4a; at a 10% proposal rate about 185 batches of 40 on Opus 5). Label the range as excluding it or add a worst case.
- **M6. The operational cause of one 9 Nov stop is not in the plan:** the operator's timeout killed the link judge. Each step runs detached with a log; `BudgetWatch` stops the process itself on cap. Add R7.

## Nit
1. $10 vs $6–$12 for the builds. 2. "Eight narrative keys": five bundle keys plus three per topic (23). 3. Precedence: say "left off" (`WILEY_PRECEDENCE_APPLY` unset). 4. "One line in `_call_agent`" for `use_case` is unverified; stay serial. 5. The window judge reads deck-included rows only; "$125" is an upper bound. 6. A refusing call_agent raises before stats return; count from the tally. 7. The record says `failed`, not "interrupted"; `run_evidence_job` re-runs a failed stage on resume without `--force`. 8. Name the tree for step 1 (the working copy, rsynced). 9. The proposal rate is per topic; the cap is the protection. 10. Add wall-clock figures where known.

## Sound
§0 first with the rule quoted and the recommendation argued from cost; §1; the §2 fact table (verified row by row); steps 2, 3, 5, 6a, 6b with budgets traceable to §2 ($4.54 = 3,434 × 77.29/58,463; $29 = 29 × $1; $5 = 599 × 25/3,000); §3 items 1, 5, 6; §6; R2, R4; AC1–AC5, especially the runbook table as the deliverable.
