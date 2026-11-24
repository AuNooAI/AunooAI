# Review 6: the assessment path (controller, CLI, supervisor hooks, publication versions)

Tree reviewed: `/home/orochford/tenants/wileytest.aunoo.ai`. Read-only. Nothing was run against the app or the database.

Short names used below:
- **controller** = `app/services/wiley_assessment_controller.py`
- **supervisor** = `app/services/wiley_bundle_supervisor.py`
- **publication** = `app/services/wiley_publication.py`
- **pack** = the evidence pack: the list of a scenario's events with their passages, links, holds, counts and limits.

## What I read and what I did not

Read in full: the controller (all 3,299 lines), `scripts/wiley_assess_scenario.py`, supervisor 560-1004 (`_load_assessments`, `_stale_map`, `_assessment_context`, `SETTLE_BUDGET`, `ASSESS_MAX_PASSES`, `_prepare_assessments`, `_refresh_after_controller`), supervisor 2719-2731 (`_decide_open_pairs`), 2775-2885 and 3500-3525 (the call sites), publication 359-678 (`assessment_for`, `scenario_view`, `stale_reason_for`, `topic_version`, `bundle_version`, `topic_versions_for`, `prose_version_problems`).

`_run_assessment_controller` does not exist in the supervisor. The supervisor calls the controller's `assess_scenario` directly at supervisor:913.

Read only in part (docstring and the lines I cite): `wiley_evidence_search.build_protocols`, `latest_protocols`, `scenario_coverage`, `checker_issues`; `wiley_event_extraction.event_text_hash`, `_decided_active`, `_text_changed`, `run_event_extraction`, `judge_event_links_for_topic`, `judge_event_links_for_bundle`, `decide_duplicates_for_bundle`, the window judge's writes; `wiley_source_capture.capture_for`, `_stored_row`, `CaptureBudget`; `wiley_evidence_gates.extraction_scope_problems`; `wiley_run_budget.BudgetWatch`.

Not read: `freeze_publication`, `wiley_input_gate`, `retrieve_for_protocols`, `extract_events_for_articles` and the event upsert, `recheck_protocol`, the link judge's body, the editor routes. Claims about them are marked SUSPECT.

---

## A. Walkthrough, in execution order for one scenario

### A1. Entry

**`main`** — `scripts/wiley_assess_scenario.py:45`. Parses arguments, installs the spend ledger, refuses to start without `--confirm-budget` or `WILEY_RUN_BUDGET_USD` (line 78-82), starts a `BudgetWatch` that reads `llm_usage_log` every 30 s and sends SIGTERM to the process when the site's whole spend since start passes the cap (`wiley_run_budget.py:112-113`). Calls `assess_scenario`. No model call of its own. The script has no settle switch; settle comes only from the budget file (see C).

**`_prepare_assessments`** — supervisor:842. The build's entry. Reads the context (`_assessment_context`), picks targets (no record, stale, or blocked with `retryable`), and calls `assess_scenario` once per target, in passes, up to `ASSESS_MAX_PASSES = 3` (supervisor:798). With `WILEY_ASSESS_SETTLE=1` in the process environment it passes `budget=SETTLE_BUDGET` (supervisor:871-877). After each pass it calls `_refresh_after_controller` and reads the context again. No spend cap of any kind.

**`assess_scenario`** — controller:2788. Takes the period lock for the topic (`period_lock(cadence, period, topic)`), builds real dependencies (`default_deps`) and runs `Controller.run`. Returns "not run" with `terminal_state None` when the lock is held elsewhere.

### A2. Before any evidence

**`Controller.__init__`** — controller:1975. Merges the budget over `DEFAULT_BUDGET` (controller:96-115: 10 model calls, 600,000 estimated tokens, 2 repair rounds, 3,600 s, 30 fetches, 40 re-extracted articles, 40 side model calls). `self._settle` is true when the budget carries `"settle"` (2021).

**`Controller.run`** — controller:2476. Calls `_freeze` then `_run`. Any exception from `_run` is caught (2485): the open run row is closed as "blocked" with reason `the controller failed: …` and `retryable` set.

**`_freeze`** — controller:2438. Records budget, git revision, sha256 of four code files, and the two prompts. Reads only. No model.

**`_lock_reason`** — controller:2503. Reads `forecast_bundle_synthesis.locked_keys`. If an analyst lock covers `scenario_assessments.<topic>.<scenario>`, the run returns at once and spends nothing.

**`_protocol`** — controller:2026. Reads the scenario's newest protocol (`latest_protocols`). Calls `build_protocol(topic)` (the protocol writer and checker, real model calls, for every scenario of the topic that needs it) in three cases: no protocol; `stale_prompt` true (the protocol writer or checker prompt or model differs from the one stamped on the protocol, `wiley_evidence_search.py:1375-1379`, 1670); checker verdict `"failed"`. These calls are outside every controller budget and are **not** switched off by settle. Then it turns the checker's open issues into notes: one line `protocol checker verdict: <v>` and one line per issue starting `protocol checker: ` (`checker_issues`, evidence_search:605). Those lines end up in the pack's `limits` and force "qualified" (see A6). No protocol at all ends the run blocked (`_finish_without_pack`).

### A3. Research

**`_reuse_research`** (settle only) — controller:2069. Reads the scenario's newest run that ended ready or qualified (`AssessmentStore.latest_assessed_run`, controller:2999). Copies its `research_run_ids`, its ledger rows, its research summaries and its `coverage` block into this run. Returns False, and the caller then does a full paid search, when there is no such run, when the run has no `recorded_inputs`, when `research_run_ids` is empty, or when `integrity` is non-empty. It does not compare protocol version, window or age.

**`_research`** — controller:2103; real work in `default_deps.research`, controller:3131. Runs the directed search (`retrieve_for_protocols`) on the support, challenge and discovery lanes; the search itself extracts events from admitted hits (`extract_hits`, 3151, model calls) and then runs the link judge on the new rows (`judge_event_links_for_topic`, 3177, model calls). **Writes `extracted_events` for the topic** (new rows, and links on those rows for every scenario of the topic). Bounded only by per-lane query counts and the fetch budget; its model calls are counted after it returns (2148). A timeout or exception on the main run becomes an integrity failure (blocked, retryable).

### A4. Pack inputs

**`_pack_inputs`** — controller:2162.
1. Reads all the topic's event rows (`events`, 3186: 19 columns of `extracted_events`, ordered by id).
2. **`select_events`** — controller:1948. Keeps a row when it has any link entry naming this scenario (active, rejected or candidate) or when `retrieval.run_id` is one of this run's research run ids, plus every survivor along its merge chain. Pure.
3. **`_capture`** — controller:2357 → `capture_for` (source_capture:883). For every source URL: reuses or appends a `wiley_source_captures` row from the stored page text; fetches the page only while the fetch budget lasts. Settle sets fetches to 0, so no fetch, but rows can still be appended. A timeout or exception returns `{}` and adds a step failure (qualified).
4. Re-extraction (2173-2239): articles whose linked events have no passage are re-read (`extract`, 3221, model calls; **writes events**), then the link judge runs on the changed rows. Settle skips it (2184-2186).
5. **`_links_owed`** — controller:2312, then **`_judge`** — controller:2410. Rows with a candidate link or an active link no judge ruled on (or ruled on other wording) go to the link judge (model calls; **rewrites `scenario_relevance`** on those rows for every scenario of the topic). Settle skips it and adds a note (2245-2247).
6. **`_event_input`** — controller:1849, one per selected row. Reads each passage's capture text (`capture_text`, 3202: by capture id from `wiley_source_captures`) and cuts the pinned excerpt (quote plus 600 characters each side). A passage with no capture id and no capture hash, a capture text whose hash differs, or a quote not found exactly, is marked invalid.
7. Coverage: `scenario_coverage` on the main run's ledger (evidence_search:3263), or in settle the copied block (2267-2268).
8. Topic assessment limits (`latest_assessment_limits`), added as notes. A read failure is a step failure.
9. Returns the recorded inputs, including `raw_inputs_hash` (2309).

No model call in settle. In normal mode: extraction batches and link-judge calls, not bounded by pack size.

### A5. Pack and hash

**`build_evidence_pack`** — controller:412. Pure. Per surviving event it emits one item `E<id>`; a merged row gives its links and passages to its survivor (links arrive as candidates). At most 4 passages per event (`MAX_PASSAGES_PER_EVENT`).

**`evidence_hash`** — controller:708. `sha256` of the canonical JSON (sorted keys) of the **whole pack**. Every field of the pack is in the hash:

| Pack field | Source |
|---|---|
| `controller_version` | constant `"m2.5"` (controller:64) |
| `topic`, `scenario_key`, `scenario_name` | protocol |
| `protocol` | `_protocol_brief` (1837): version, protocol_id, claim, population, components, conditions (id, intent, text, queries), discovery, alternatives, outcome_vs_milestone |
| `window` | protocol window (start, as_of) |
| `research_run_ids` | this run's research run ids |
| `evidence[]`, per event | `id`, `event_id`, `statement` (actor, action, subject, magnitude value and unit), `event_date`, `context` (set when `event_state` is historical), `date_basis`, `event_state`, `direction`, `links` (active, rejected with `direction`/`by`/`reason[:300]`, candidates, hand, unruled, inherited_candidates, not_inherited), `sources` (the row's `source_urls`, in stored order), `grounding`, `passages[]` (`pid`, `uri`, `capture_id`, `quote`, `valid`, `context` = excerpt text, `problem`), `held`, `premise_ok`, `in_window`, `merged_from`, `from_run` (`retrieval.run_id`), `passages_dropped` |
| `holds`, `counts` | derived from the items |
| `lanes` | ledger: queries, states, admitted, providers per lane |
| `captures` | count of captures by quality |
| `coverage` | status, searched, conditions |
| `limits` | coverage limits and reasons, folded-report lines, hold and summary-only counts, capture-quality lines, missing-lane lines, the notes from `_protocol` and `_pack_inputs` |
| `integrity`, `step_failures` | research failures; failed or skipped steps |

There is no timestamp in the pack. Items are sorted by event id; link sets are sorted; the `rejected` list and `sources` keep stored order.

Row columns that reach the pack: `id, actor, action, subject, magnitude_value, magnitude_unit, event_date, date_basis, event_state, source_urls, scenario_relevance` (entries for this scenario only: `direction, locked, hand, rejected, candidate, decided_by, rejected_by, reason, rejected_reason, text_hash`), `requires_review, merged_into, include_in_deck, origin`, the hand-edited field list, and from `retrieval`: `grounding, source_check.verdict|relation, run_id, passages[] (uri, capture_id, capture_hash, quote, start, end, check, event_text_hash)`, and the folded reports.

**How "stale" is decided.** `_stale_map` (supervisor:689) → `current_evidence_hash` (649) → `pack_hash_now` (controller:2916):
1. Take the run's `recorded_inputs` (research ids, ledger, captures, coverage, limits, protocol, window: all frozen).
2. Read the topic's rows now and select with `select_events`.
3. If `raw_inputs_hash` of those rows (every selected column, whole `retrieval` and `edited_by` included, plus capture id, quality and text hash) equals the recorded one, return the recorded pack hash. Not stale.
4. Otherwise rebuild the pack **with the code as it is now** from the recorded inputs and the fresh rows, and hash it.
`stale_reason_for` (publication:535) reports stale when the record's `evidence_hash` differs from that. A record whose run row is missing is stale (supervisor:730-735). A run with no recorded inputs is never stale (736-738). An exception sets `freshness_checked` False and the scenario is not treated as stale (726-729).

So protocol, window, research, coverage, limits and prompts cannot make a stored assessment stale. Only the selected event rows, the capture text behind their passages, and the pack code can.

### A6. Writer, verifier, repair

**`assess_pack`** — controller:1743.
- **`_pack_brief`** (1644) and **`writer_view`** (1446) build what the models see. Rejected-link items are not sent. Premise items come first, newest first, with passages up to 200,000 characters (`WRITER_PASSAGE_CHARS`); other items go as statement only. The view is then trimmed to `_view_budget` (1577): at most 130,000 estimated tokens (`WRITER_VIEW_TOKENS`), less when the brief is large, never under 5,000. Trim order: passage contexts, passages of the oldest premise items, oldest context items, oldest premise items.
- **Writer call**: `wiley_scenario_assessment_agent`, model `claude-sonnet-5-5`, `max_tokens 8000`, temperature 0 (agent file header). One call. Input: system prompt (7 KB) + brief + view. For any pack above the cap the input is always about the cap: about 130,000 estimated tokens of evidence plus the brief. A small pack (73 items) costs in proportion to its size.
- **`_call`** (1657) refuses a payload estimated over 160,000 tokens (`MODEL_CONTEXT_TOKENS`) and refuses when `Budget.stop_reason` says the call or token budget is spent. Tokens are estimated as characters / 4. An invalid JSON reply triggers one retry inside `_model_call` (3098-3112), which sends the whole payload again and counts as a second call.
- **`normalise_argument`** (791). No usable argument ends the run **blocked**.
- **`_check`** (1710): **`preflight`** (850, code only) then the **verifier call**: `wiley_assessment_verifier_agent`, model `claude-opus-5`, `max_tokens 16000`. One call per check, input about the same size as the writer's plus the argument. **`quote_gate`** (999) throws away a verifier finding whose argument quote is not in one statement word for word, or whose passage quote is not in a pinned passage. A verifier that does not answer, or answers without a `findings` list, adds the `_unverified` finding (1736), which is an integrity finding: **blocked**.
- Repair loop (1771-1818): at most `repair_rounds` (2) rounds, each one writer "repair" call plus one fresh verifier call. A repair starts only if both calls fit the call and token budgets (1789-1797). **If any finding has action "research"** (a `missing_counter_evidence` finding with suggested queries, set at 1084-1085) and `allow_research` is true, the function returns at once without repairing anything (1772-1774).

Back in **`_run`** (controller:2542-2593): a "research" finding starts a supplemental search (new events written to the topic), a new pack, a new run row, and a full new writer + verifier pair. Supplemental rounds and repair rounds share the same counter of 2. In settle the supplemental search is skipped (2565) and the run goes straight to `_finish`.

Calls per scenario: minimum 2 (writer, verifier). Normal maximum is 6 against the limit of 10 (three writer + verifier pairs, or one pair and two repair pairs). Measured cost quoted in the script's help text: $2.56 to $6.38 per scenario.

### A7. Terminal state

**`decide_terminal`** — controller:1188.

**blocked** when any of:
- the pack's `integrity` list is non-empty (main research failed or timed out, Jev outage, a lane with no query that came back);
- there is no argument (writer failed, refused by budget or context cap, or the controller crashed);
- an open finding is marked integrity: a fact or inference resting only on evidence that cannot be a premise (preflight, 906-915), or the argument was not checked by the verifier.
A blocked record is published with no argument (2623-2624).

**qualified** when not blocked and any of:
- any open finding (each open statement is withheld);
- any stop reason (budget, runtime, repair rounds used up, repair not run);
- any step failure (capture, re-extraction, link judge, supplemental search, topic limits read);
- any item that is not held and is in the window carries a candidate link or an active link nobody ruled on (1221-1226);
- `coverage.status` is anything other than exactly `executed_with_limits` (1227-1231);
- any in-window countering or mixed event that cannot be a premise (1232-1235);
- no item at all can be a premise;
- any pack limit line starts with `protocol checker: ` (1240-1243).

**ready** only when none of the above holds.

Why all 29 are "qualified": a protocol whose checker verdict is not `pass` produces the `protocol checker: …` limit lines (reason at 1240) **and** makes `scenario_coverage` add a reason, so coverage status is `incomplete` (evidence_search:3314-3318, 3335-3336; reason at 1231). Both come from the protocol, not from the evidence.

### A8. Finish

**`_finish`** — controller:2616. Calls `decide_terminal`, `published_argument` (1155: drops every statement with an open finding; drops the whole `strongest_challenge` section when preflight's section-level `missing_counter_evidence` is open), `split_weak_evidence` (2736), `_costs` (2599: sleeps 6 s, sums `llm_usage_log` for `wiley_%` use cases in the run's time window, so a parallel job is included). Closes the run row (`finish_run`, 2987). Writes the record to `forecast_bundle_synthesis.payload.scenario_assessments[topic][scenario_name]` (`write_publication`, 3260), **replacing** the previous record. `assessment_version` is the new run row id. An analyst lock skips the write; an exception sets `publication_status "failed"` and only logs.

### A9. After the controller, in the build

**`_refresh_after_controller`** — supervisor:966. For each topic a scenario ran on: if the saved extraction record does not match the latest protocols (window or protocol versions, `extraction_scope_problems`, evidence_gates:664-688), it runs **`run_event_extraction` for the whole topic** with judges on: extraction of every approved article in the window, reconcile, duplicate decider, link judge, window judge, What's Changed sync (event_extraction:3353-3365, 3568-3579). Then it rewrites the coverage payload. Not switched off by settle.

**`_assessment_context`** — supervisor:770. Reads the records, runs `_stale_map`, computes versions.

**Duplicate decider after the controller** — supervisor:2858-2871. When the controller status is "ran", `_decide_open_pairs` (2719) runs. If it merges any pair, `judge_event_links_for_bundle(cadence, period)` runs on **every topic** with no row filter (2732). The context is then read again, but nothing is re-assessed.

### A10. Versions

**`topic_version`** — publication:570. `sha256` of `{scenario_name: assessment_version + ("|stale" if stale)}` over the topic's active scenarios (`scenario_names`, 559: every verdict not labelled "Done") that have a record. `"none"` when no scenario of the topic has a record.

**`bundle_version`** — publication:584. `sha256` of `{topic: topic_version}` over topics whose version is not `"none"`.

**`topic_versions_for`** — publication:590. One `topic_version` per bundle topic.

Writers stamp topic prose with the topic version and bundle-level prose with the bundle version. `prose_version_problems` (636) refuses unlocked prose whose stamp differs; `_stale_prose_targets` (supervisor:1311) sends it back to the writers. The freeze recomputes the context at supervisor:3513, after all writers.

What changes a topic version, and with it the bundle version:
1. Any new run for any scenario of the topic that writes its record: ready, qualified **or blocked**, including a settle re-run and a CLI test run. The version is the run row id, so even an identical result changes it.
2. Any scenario of the topic flipping between stale and fresh, in either direction.
3. A scenario joining or leaving the active list (verdict set to or from "Done"), a rename of the deck scenario name, or a first record for a scenario that had none.
4. A record's run row going missing (it reads as stale).

Every such change forces that topic's unlocked prose and all bundle-level prose (cross-topic, executive summary, expert commentary) to be rewritten in the next build.

---

## B. Defects and risks, most severe first

**B1. Settle skips the repair loop whenever the verifier asks for a search. VERIFIED.**
controller:1772-1774 and 2562-2566, 2593. `_run` always calls `assess_pack(..., allow_research=True)`. When the verifier returns at least one `missing_counter_evidence` finding with `suggested_queries`, `assess_pack` returns before any repair. In settle the supplemental search is then skipped and `_finish` runs. Result: zero repair rounds, every statement with any open finding is withheld, the record is "qualified" and no stop reason says the repair was skipped. The verifier prompt asks for suggested queries on missing counter-evidence (`wiley_assessment_verifier_agent.md` lines 60-63), so this is the common case, not an edge. This is the most direct cause of a thin published argument under settle. Fix direction: pass `allow_research=not self._settled`. The same early return costs normal runs their repairs too: two supplemental rounds use up both shared rounds (2567), so a normal run can pay for three writer + verifier pairs and repair nothing.

**B2. "Ready" cannot be reached under settle, so the 29 stay "qualified" whatever is re-run. VERIFIED.**
controller:2267-2268 copies the old run's `coverage` block; 2057-2066 re-reads the protocol's checker issues into the limits. `decide_terminal` (1227-1243) then finds `coverage.status = incomplete` and the `protocol checker:` lines again. The only way out is a protocol that passes its checker, which means new protocol versions, which triggers B3 and a full search. A settle pass of 23 scenarios (about $60 at $2.62) cannot change the state of any of them. It can only make their hashes current.

**B3. `_refresh_after_controller` can re-extract a whole topic after a settle pass. VERIFIED (code path); whether the trigger is true today is NOT CHECKED.**
supervisor:984-994. Runs after every pass in which a scenario finished, settle or not. Trigger: the saved `extraction_coverage` record for the topic names another window or other protocol versions than the latest protocols. That is true after any protocol rebuild (B4), and it may already be true now. What happens: full extraction with all judges on the topic, every event row may change, every scenario of the topic goes stale, pass 2 re-assesses all of them at about $2.62 each, on top of the extraction and judge spend.

**B4. The controller rebuilds protocols in settle mode, outside every budget. VERIFIED.**
controller:2037-2049. Trigger: the scenario's protocol has `stale_prompt` (someone edited `wiley_evidence_protocol_agent` or its checker, or changed their model, since the protocol was written) or checker verdict `failed`. `build_protocols(topic)` then rewrites every such protocol of the topic (up to two writer and two checker calls each, evidence_search:1566-1596), not counted by `model_calls`, `tokens` or `side_model_calls`. The research and coverage reused by settle were made for the old protocol; `_reuse_research` (2069) does not compare versions. New protocol versions then trigger B3.

**B5. The duplicate decider and the bundle-wide link judge run after the assessments, with no re-assessment. VERIFIED.**
supervisor:2858-2871 and 2727-2732. Trigger: the controller status is "ran" and `decide_duplicates_for_bundle` merges at least one pair. A merge sets `merged_into` and `include_in_deck` and moves links to the survivor; then `judge_event_links_for_bundle` runs on all six topics with no row filter. `WILEY_LINK_JUDGE_SCORED_ONLY` is not in `.env` (checked: the only `WILEY_` lines are `WILEY_EVIDENCE_MONITOR_ENABLED=0` and `WILEY_EXTRACT_CONCURRENCY=8`), so by default the judge rules on every stored candidate (the comment at event_extraction:1262 puts that at 15,777 on the Q4 rows). Result: paid judge calls, changed links, stale assessments. The context is re-read (2870) but the stale scenarios are not re-run; `scenario_view` (publication:475-491) gives a stale scenario to the writers with no argument. The same decider also runs before the assessments (2824), which is the safe place; a merge there makes scenarios stale and they are re-run at $2.62 each.

**B6. The in-build controller has no money cap. VERIFIED.**
`BudgetWatch` is used only in `scripts/wiley_assess_scenario.py:84` and `scripts/wiley_evidence_run.py:136` (grep). `_prepare_assessments` loops up to 3 passes over every stale scenario with nothing counting dollars. 10 Nov's $116.87 is this loop.

**B7. Settle is not set in `.env`; a build started by the web service runs without it. VERIFIED for `.env`; how the build is launched is NOT CHECKED.**
supervisor:871 reads `os.environ` at build time. Without it the build runs full research per stale scenario, which is the 10 Nov failure again.

**B8. Settle falls back to a full paid search when there is nothing to reuse. VERIFIED.**
controller:2537-2539 with 2074-2084. Trigger: a scenario with no run that ended ready or qualified (never assessed, or only blocked runs). `SETTLE_BUDGET` (supervisor:800) zeroes fetches, re-extraction, side model calls, discovery and supplemental queries, but not `queries_per_lane`, and research's own extraction and link judge are not stopped by `side_model_calls` (comment at controller:107-110). So the search runs, extracts events from admitted hits and judges their links: it writes to the topic and makes siblings stale. Also `discovery_queries: 0` does not mean no discovery search: `discovery_conditions` falls back to one query, the topic name (controller:241). Not triggered by the present 29 qualified records unless one of them is replaced by a blocked one first; even then the older qualified run is still found.

**B9. A re-run that ends blocked replaces a good qualified record. VERIFIED.**
controller:2623-2624 and 3269-3275. Trigger: in a settle re-run the verifier call errors or times out (→ `_unverified`, integrity), or the writer's JSON fails twice. The payload record is overwritten with a blocked one that has no argument. The qualified run row still exists but nothing points to it.

**B10. The writer's `max_tokens` is 8000 for a seven-section JSON argument. SUSPECT.**
Agent file header; `_model_call` 3086, 3098-3112. If the reply is cut, the JSON is invalid, the retry sends the full payload again with the same limit, and at temperature 0 it fails the same way: two full-price writer calls, "blocked", `retryable` true, so the next build pays again. I did not see evidence that this has happened; check `rounds.calls[].error` on stored runs for "JSON parse failed twice".

**B11. The context guard is an estimate of characters / 4. SUSPECT.**
controller:155-157, 94, 1662. Pack items carry source URLs and ids, which usually take more tokens than characters / 4. A view trimmed to 130,000 estimated tokens plus brief and system prompt can be well above that in real tokens. If the real limit is 200,000 the provider may refuse the call (blocked, retryable, retried every build). If the limit is higher, the call simply costs more than the estimate. Either way, every pack above the cap costs the same maximum per call, so pack size (73 to 3,965 items) only lowers cost for the small ones.

**B12. A code change plus any row touch makes an assessment stale. VERIFIED (mechanism); impact today NOT CHECKED.**
controller:2906-2937. `raw_inputs_hash` covers whole rows, including `edited_by` and all of `retrieval`. The window judge's `_mark` writes a ruling into `retrieval` without changing anything the pack reads (event_extraction:5340-5345). After such a touch the freshness check rebuilds the pack with today's code. If `build_evidence_pack`, `_event_input`, `_links_for`, Part A's `is_citable`/`passage_grounds` or `event_text_hash` changed since the run, the hash differs with no new evidence. The controller file is untracked in git, so I could not diff it against what the 29 runs used. `--replay` tests this for free (C).

**B13. The build's period lock is released before the writers. VERIFIED (lock scope); a competing writer is SUSPECT.**
supervisor:2839-2844: the lock covers `_prepare_assessments` only. During the writer stages a CLI assess run, `scripts/wiley_evidence_run.py`, `scripts/wiley_recover_and_assess.py`, the editor's "events" stage (supervisor:4294) or an analyst edit can change events. The freeze re-reads the context at 3513, finds stale scenarios and a new version, and refuses the prose just paid for. The weekly monitor is off (`WILEY_EVIDENCE_MONITOR_ENABLED=0`), which removes the scheduled case.

**B14. A failed publication write is treated as a finished run. VERIFIED.**
controller:2656-2669; supervisor:913-928 looks only at `terminal_state`. Trigger: the `UPDATE` of the payload raises. The run is paid for, the payload keeps the old record, the scenario is still stale, and the next pass pays again, up to three times.

**B15. A controller crash in the build is swallowed and the build goes on. VERIFIED up to supervisor:2885; later gates NOT READ.**
supervisor:942-946 sets status "failed". Only `read_error` stops the build (2851). Whether an input gate stops the writers when scenarios are missing or stale, I did not read.

**B16. Rejection reasons are free model text inside the hash. VERIFIED (field); frequency SUSPECT.**
controller:364-365. A link judge that re-rules a rejected link with different wording, or rewrites the link list in another order, changes the pack hash although the decision is the same.

**B17. "Ready" is close to unreachable for large packs in normal mode too. VERIFIED (rules).**
controller:1221-1235. One in-window item with a candidate or unruled link, or one in-window countering event without a checked passage, makes the run qualified. In packs of hundreds to thousands of items this is near certain. Settle adds to it by not running the link judge (2245-2247).

**B18. `BudgetWatch` stops a CLI run with SIGTERM. VERIFIED.**
`wiley_run_budget.py:112-113`. The open run row is never closed, events already written by research stay, and the check runs every 30 s on the whole site's spend, so one $1.30 call can overshoot the cap.

Checked and found sound:
- Capture text is stable on re-read: captures are append-only, the text is stored on the capture row (`_new_row`, source_capture:779-787), and passages are read by capture id.
- The pack contains no timestamp.
- Settle's reuse chain works across repeated settle runs: the ledger keeps `run_id` (controller:2258-2259), and coverage is carried forward.
- `WILEY_EVIDENCE_MONITOR_ENABLED=0` is set, so the weekly evidence job does not run.

---

## Complete list: what can make the 29 stored assessments stale from now on

A stored assessment goes stale when the rebuilt pack differs. That needs a change in the selected rows, or in the code.

1. **A new event row in the topic with any link entry naming the scenario**, candidate and rejected included. The extractor tags new events with scenarios as candidates, so any extraction on the topic does this. Sources: a non-settle controller run on any sibling (research, re-extraction); settle's fallback search (B8); `_refresh_after_controller` (B3); `run_event_extraction` from the editor's "events" stage; `scripts/wiley_evidence_run.py`; the weekly monitor if switched back on.
2. **The link judge writing `scenario_relevance`** on a selected row: a candidate becoming active or rejected, a first-pass link getting a ruling, a new rejection reason. Sources: the controller's `_judge` in non-settle runs, research's own judge, `judge_event_links_for_bundle` after a merge (B5), `run_event_extraction`.
3. **The duplicate decider or reconcile merging a selected row** (`merged_into`, `include_in_deck`, links and passages moved to the survivor). Sources: supervisor:2824 and 2862 in every build, `run_event_extraction`.
4. **The window judge applying a ruling**: `event_date`, `date_basis`, `event_state = historical`, `include_in_deck = false`, passages restamped (event_extraction:5418). Source: `run_event_extraction`, the evidence job's judges stage.
5. **The source check** setting `retrieval.source_check` or `requires_review` (evidence_search:1216). Source: the directed search.
6. **An upsert merging a new reading into an existing row**: a URL added to `source_urls`, passages added, `grounding` changed. Whether it also rewrites `retrieval.run_id` I did not read.
7. **An analyst edit, link edit or delete** in the editor (`patch_extracted_event`, `delete_extracted_event`, routes:2498).
8. **A change to the pack code or its helpers, combined with any write to a selected row**, even a write the pack does not read (B12).
9. **The run row missing** from `wiley_assessment_runs`.
10. A rename of the scenario so that link entries no longer match its name.

Not a cause: protocol rebuilds, prompt edits, new captures, coverage rewrites, the What's Changed sync (`_sync_events_into_payload` writes the payload only), a deploy with no row change.

The bundle version changes on any of the above (through the stale flag) and on every re-assessment, see A10.

---

## C. Small-batch tests

### C1. Free checks (no model call, no event write). I did not run these; they need the app's Python and database.

1. **Replay every stored run.** `python scripts/wiley_assess_scenario.py --replay <RUN_ID>` for each of the 29 `assessment_version` ids. No network, no write (`replay_run`, controller:2813). `hash_matches: false` means today's pack code no longer reproduces the stored pack, so B12 applies to that scenario. `terminal_matches` and `argument_matches` confirm the check loop is deterministic.
2. **Read the context.** `_assessment_context(db, "quarterly", "Q4 2026", items)` (supervisor:770) is read-only. It gives the current stale map, `freshness_checked`, the six topic versions and the bundle version. Run it before and after any test to see exactly what moved.
3. **Price each scenario before paying.** For each stored run: `pack = get_run(id)["evidence_pack"]`, then `writer_view(pack, token_budget=_view_budget(_pack_brief(pack)))`. `stats["tokens_est"]`, `stats["trim"]`, `premise_omitted` and `context_omitted` say how big the call will be and what the model will not see. All pure (controller:1446, 1577, 1644).
4. **Check the three triggers that turn a settle pass into a paid cascade:**
   - B4: `latest_protocols("quarterly", "Q4 2026")`: any protocol with `stale_prompt` true or `check_result.verdict == "failed"`. If any, the controller will call the protocol writer.
   - B3: `extraction_scope_problems(topic, payload["extraction_coverage"], protocols)` for each of the six topics. Any message means a full topic re-extraction after the first pass.
   - B5: `audit_duplicate_decisions("quarterly", "Q4 2026", ctx)` open pairs. Any open pair means the decider will write, and a merge starts the bundle-wide link judge.
   All three must be empty before a settle build is worth starting.
5. **Count what settle would leave undecided:** for each stored pack, the items with `links.candidates` or `links.unruled` that are not held and are in the window, and `weak_counter_ids(pack)`. Non-zero means "qualified" regardless (B17).
6. Other pure functions usable on stored data: `build_evidence_pack(recorded_inputs)`, `evidence_hash`, `select_events`, `raw_inputs_hash`, `pack_hash_now`, `preflight(argument, pack)`, `quote_gate`, `decide_terminal`, `published_argument`, `split_weak_evidence`.

Not free: `Controller._pack_inputs`. Even with fetches at 0 it can append capture rows, and outside settle it re-extracts and judges.

### C2. One paid scenario, code as it is

Pick the scenario with the smallest pack (73 items) so the cost is the floor, not the cap.

```
cd /home/orochford/tenants/wileytest.aunoo.ai
cat > /tmp/settle_one.json <<'EOF'
{"settle": true, "fetches": 0, "extract_articles": 0, "side_model_calls": 0,
 "discovery_queries": 0, "supplemental_queries": 0,
 "repair_rounds": 0, "model_calls": 2}
EOF
python scripts/wiley_assess_scenario.py --cadence quarterly --period "Q4 2026" \
  --topic "<topic as the bundle names it>" --scenario "<scenario name as the protocol stores it>" \
  --budget-file /tmp/settle_one.json --confirm-budget 4
```

- `"settle": true` in the budget file is the only way to get settle from the CLI (`merge_budget`, controller:1338, accepts any key; `Controller.__init__` reads it at 2021). The environment variable is read by the supervisor only.
- `repair_rounds: 0` and `model_calls: 2` hold the run to one writer and one verifier call. Expected cost: at most about $2.62 for a pack at the cap, less for a 73-item pack. Drop those two keys to test repairs: up to three pairs, the script's own text says $2.56 to $6.38.
- Before running, do free check 4 for that scenario's topic. If its protocol is stale or failed, this run will call the protocol writer (B4).
- What it writes even in settle: one run row, capture rows, and the payload record. The new `assessment_version` changes that topic's version and the bundle version, so the next build rewrites that topic's prose and the bundle-level prose. It writes no event if settle's reuse succeeds; the pack's limits then carry the line `settle pass: research reused from assessment run …`. If that line is missing, the run did a full search (B8).
- What to read in the output: `terminal_state`, `reasons`, `open_findings`, `rounds_used`, `costs.llm_usage_log.cost_usd`. Then in the run row: `rounds.rounds[0].findings` for any finding with `action: "research"`. With repairs allowed, `rounds_used: 0` next to such a finding confirms B1.
- After it: run free check 2 again. Only this scenario's version should have moved and no sibling should be stale. Any stale sibling means something wrote events.

### C3. Stages worth a small paid test before a 29-scenario run

| Stage | Small batch | Pass condition |
|---|---|---|
| Settle re-assessment | C2 on one small scenario, then one large one | No sibling stale afterwards; settle note present; cost as predicted by free check 3 |
| Repair loop | C2 without the two limiting keys, on a scenario whose stored findings include a "research" finding | Shows whether repairs run (B1). Fix B1 first; otherwise this money buys nothing |
| Protocol rebuild (the only path to "ready") | One topic, outside a build, with the extraction scope check read before and after | Tells what a checker-passing protocol costs and whether it triggers topic re-extraction (B3) |
| Build with settle | Not divisible: `_prepare_assessments` takes every stale scenario | Run only after free checks 2 and 4 are clean and B5/B6 are handled |

Before any build: fix B1, decide what to do about B2 (settle cannot produce "ready"), and put a dollar cap on `_prepare_assessments` (B6).
