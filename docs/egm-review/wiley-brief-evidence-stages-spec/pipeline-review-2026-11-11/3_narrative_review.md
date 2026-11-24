# Review 3: narrative review stage

File reviewed: `/home/orochford/tenants/wileytest.aunoo.ai/app/services/wiley_narrative_review.py` (2,685 lines, read in full).

Line numbers with no file name refer to that file. "supervisor" means `app/services/wiley_bundle_supervisor.py`.

## What I read, and what I did not

Read in full: the review file; the four agent definitions it calls (`wiley_narrative_judge_agent.md`, `wiley_repair_agent.md`, `wiley_geography_agent.md`, `wiley_display_agent.md`); supervisor `_call_agent` (243-325), `_topic_data_payload` (1611-1722), `_assessment_context` (770-786), `ensure_tension_displays` (3678-3733), `display_ok` (3655-3675), `_load_items_for_period` (3886-3905), the two call sites (3436-3466, 3983-3996) and `narrative_gate_findings` (1790-1824); `wiley_evidence_gates._load_events` (48-74); `wiley_publication.scenario_view` and `writer_assessment`; `wiley_assessment_controller.writer_limits`.

Read from the run itself (read-only): the build log `work/q4_brief/step9_write.log`, the `llm_usage_log` table for 08:16-08:21 on 11 Nov, row counts in `extracted_events`, and the stored `narrative_review` result on the brief row.

Not read: `wiley_evidence_state.evidence_state`, `wiley_source_capture` (`grounding_of`, `is_citable`), `_stale_map` beyond its first 40 lines, `ExtremeOutlierService.run_generation`, the facade `patch_*` functions beyond their signatures, `wiley_run_budget.py`. I ran no application code and no model call.

## The 11 Nov run, call by call (from `llm_usage_log`)

This table corrects one assumption in the brief: the 23 `claude-opus-5` calls were 20 judge calls and 3 geography calls, and their sizes were very uneven.

| Step | Calls | Input tokens | Cost | What it bought |
|---|---|---|---|---|
| Geography check, round 0 (call + JSON retry) | 2 | 5,862 and 7,678 | $0.23 | Nothing. Both replies were cut at the 3,000-token output cap. |
| Judge round 0: six topic calls | 6 | 80,466 to 161,740 each (755,368) | $4.32 | 18 errors, 17 warnings |
| Judge round 0: bundle call | 1 | 701,692 | $3.89 | (included above) |
| Shorten (display agent, sonnet) | 2 | 2,226 and 1,790 | $0.03 | 5 over-length bundle segments rewritten and saved |
| Repair (sonnet), call + retry | 2 | refused at 2,544,103 and 2,544,253 | $0 | Nothing |
| Geography check, round 1 | 1 | 5,862 | $0.11 | Parsed this time |
| Judge round 1: six topic calls | 6 | identical to round 0, token for token | $4.33 | Nothing new. No topic segment had changed. |
| Judge round 1: bundle call | 1 | 701,513 | $3.89 | Re-check of the 5 shortened segments |
| Repair (sonnet), call + retry | 2 | refused at 2,544,977 and 2,545,127 | $0 | Nothing |
| Display judge (in `finish_displays`) | 6 | 76,439 to 156,600 each (729,616) | $4.03 | Five empty replies, one with warnings. No display had been written. |

Total opus spend $20.81. At least $8.36 of it (round 1 topic calls plus the display judge) re-read text that had not changed since the last paid read.

The stored result has 17 errors: 15 from the judge and 2 from the geography check. None carries the claim gate, which is why `narrative_preflight_blocking` found 0.

---

## A. Walkthrough

### A1. `review_and_repair` (2325): the stage's entry point

Runs up to `max_rounds + 1` passes of "load, code checks, geography check, judge", with a repair between passes. Both callers pass `max_rounds=2` (supervisor 3439, 3986), so at most 3 judge passes and 2 repairs. Afterwards it calls `finish_displays` and saves the result.

- Reads, every round: the brief row (`_read_synthesis`), the latest assessment per topic (`_items_for`), all included events (`_load_events`), historical events (`_historical_events`), the scenario assessments (`_assessment_context`, first round only when `actx` is None), tail-risk titles (`_ensure_eos_for_bundle`).
- Writes: repaired text (through `_repair_with_cadence`), reverts, stripped evidence ids, and at the end `payload.narrative_review` via `patch_brief_field` (2497).
- Model calls per round: 1 geography call (plus 1 retry on bad JSON) when any "international" sentence names an uncached event; 1 judge call per topic that has segments, plus 1 for the bundle segments (7 for Q4); between rounds up to 2 display-agent calls and 1 repair call (plus 1 retry). Then `finish_displays`: up to 3 passes of up to 2 display-agent calls and 1 judge call per topic with a display.
- Call count does not depend on the number of segments, scenarios or events. Token count does.
- Raises `RuntimeError` when: the brief is missing or lists no topics (2355); events or historical events fail to load (2370); assessments cannot be read (2381); assessments are on file but none loaded (2386).
- Also lets through, uncaught: a DB or JSON error in `_read_synthesis`; any exception in `_items_for`, `_segments`, `_ledger`, `preflight`, `judge` (outside `_call_agent`), `_merge`, `_citation_findings`, `_strip_invented_ids`, `_repair_with_cadence`. The supervisor catches these and records "did not run to the end" (supervisor 3459-3466).
- Does not raise on: geography failure (2405, becomes a blocking finding), tail-risk failure (2398, logged), `finish_displays` failure (2481, becomes a blocking finding), failure to save the result (2499, logged only).

Loop exit (2464): no errors, or `do_repair` false, or last round. Second exit (2474): the repair returned 0.

Verdict (2491): `"blocked"` when any finding has severity `error`, whatever its source or gate. `rounds` is the number of repair attempts, counted before the result is known (2473).

### A2. Functions in the order `review_and_repair` uses them

**`_read_synthesis`** (2231). One `SELECT * FROM forecast_bundle_synthesis`. Parses `payload`, `topics`, `locked_keys` when stored as text. No writes, no model. Raises on a DB error or malformed JSON; returns None when there is no row.

**`_items_for`** (2249). For each topic in the saved brief, loads the latest assessment (`latest_assessment_for_bundle_topic`) and applies display names. Returns `(items, missing topics)`. `review_and_repair` discards the missing list (2359); `narrative_preflight_blocking` blocks on it. No writes, no model.

**`_segments`** (46). Pure. Turns the saved prose into a flat list of segments, each with `target`, `topic`, `kind`, `path`, `text`. Per topic: briefing lede, headline, intelligence view; each tension's name, body and display; each recommendation's headline and rationale; each next step. Per scenario (kind `verdict`): each key signal and the imperative. Bundle level: theme lead and body, decision-framework headline and body, strategic overview, expert commentary, exec letter. Calls `_mark_locked`. Would raise only on a malformed verdict row (a non-dict in `scenario_verdicts`).

**`_mark_locked`** (148). Pure. Sets `locked` on topic and bundle segments from the lock lists. Verdict segments are never locked.

**`_load_events`** (`wiley_evidence_gates.py` 48). One `SELECT *` of every `extracted_events` row for the period, then keeps rows with `include_in_deck`. For Q4 2026 that is 17,763 rows: 5,142 / 3,953 / 3,677 / 2,862 / 1,419 / 710 per topic. Raises on a DB error.

**`_historical_events`** (165). One `SELECT *` of rows with `event_state = 'historical'`, grouped by topic. 3,543 rows for Q4 2026 (126 to 1,159 per topic). Raises on a DB error, by design.

**`_assessment_context`** (supervisor 770). Reads the stored scenario assessments and checks each for staleness against current evidence (`_stale_map`). Reads only. Called once, not per round.

**`_ledger`** (233). Pure given its inputs. Builds, per topic:
- `scenarios`: name, evidence-state fields, counts, coverage, baseline, the scenario's linked events (already cut to the newest 80 by `_topic_data_payload`, supervisor 1659), and the verified assessment;
- `events`: **every** included event of the topic, nine fields each (actor, action, subject, date, magnitude, state, date_basis, grounding, premise_ok). No cap;
- `historical`: every historical row, five fields each. No cap;
- `tail_risks`: titles.

**`_grounding_fields`** (191). Pure. Computes `grounding` and `premise_ok` for one event row. **`_event_key`** (228). Pure. Key used to match a scenario event to a topic row.

**`_ensure_eos_for_bundle`** (`wiley_delivery_service.py` 1370). Returns saved tail-risk scenarios per topic. If a topic has none newer than 90 days it **starts a fresh generation** (`ExtremeOutlierService.run_generation`), which I did not read but which is a model-backed job. Called every round (2395). Exceptions are swallowed.

**`preflight`** (1774). Pure, no model, no writes. Runs the code checks below on every segment and returns findings. Topic segments are checked against their topic's ledger, verdict segments against their own scenario, bundle segments against all topics.

**`geography_findings`** (1627). For every sentence that matches `_GEO_FRAME` (1621), collects every ledger event whose actor word and one content word appear in the sentence, and sends them in one call to `wiley_geography_agent` (`claude-opus-5`, max 3,000 output tokens). A U.S. placement becomes an `error` finding. Results are cached in `_GEO_CACHE`, which lives in process memory only. A failed or partial reply becomes a `review_failed` claim-gate error (1702). Does not raise for model failures; shape of the reply is checked item by item (1681-1697).

**`_review_failed`** (1725). Pure. Builds a blocking finding with target `*` and gate `claim`.

**`judge`** (1940). Splits segments into groups with `_judge_groups`, runs `_judge_one` on each with at most 3 in flight, and concatenates findings. Uses `asyncio.gather` without `return_exceptions`, so an exception outside `_call_agent` in one group aborts all.

**`_judge_groups`** (1895). Pure. **This is the whole batching rule**: one group per topic (all of that topic's segments, with that topic's ledger), plus one "bundle" group (all bundle-level segments, and any segment whose topic is not in the ledger) with **every** topic's ledger. There is no batching by segment count and no size limit.

**`_judge_one`** (1914). Builds the payload and calls `wiley_narrative_judge_agent` (`claude-opus-5`, temperature 0, max 16,000 output tokens, 17 KB system prompt, about 4,300 tokens). One call. An empty reply or one with no `findings` list becomes a blocking `review_failed` finding (1933). The `except` at 1924 never fires for a model error, because `_call_agent` catches those itself and returns `{}`.

What goes into each judge call (1917-1920):
1. `organisation`: the tenant profile, small.
2. `ledger`: `_bounded_ledger(_agent_ledger(ledger), texts)`.
3. `segments`: target, topic, text (and body for a display).

**`_agent_ledger`** (401). Pure. Removes the status label and the count fields from each scenario (`_AGENT_HIDDEN`, 320) and removes `counts` from the assessment. Everything else passes through, including `events`, `historical` and the assessment's `limits`.

**`_bounded_ledger`** (375). Pure. Cuts each topic's `events` to 250 (`LEDGER_EVENTS_CAP`, env `WILEY_LEDGER_EVENTS_CAP`) with `events_for_prose`, and each scenario's `events` likewise (already at most 80). It does not touch `historical` or the assessments.

**`events_for_prose`** (356), **`_prose_keys`** (335), **`_event_mentioned`** (342). Pure. Keep the events whose actor name or figure appears in the prose, then **fill up to the cap with the newest other events**. So a topic with more than 250 events always sends exactly 250, however few the prose names.

**Why a judge call is 80,000 to 700,000 tokens.** The size is set by the ledger, not by the segments. Estimated from the row counts and the measured call sizes:

| Part of a topic call | Rows | Est. tokens |
|---|---|---|
| Topic `events`, capped | 250, nine fields each | about 24,000 |
| `historical`, not capped | 126 to 1,159, five fields each | 7,000 to 64,000 |
| Each scenario's linked events | up to 80 per scenario, ten fields each | 1,000 to 8,000 per scenario |
| Each scenario's assessment (argument about 2,100-2,800 tokens, grouped limits, coverage, open findings, cite ids) | 4 to 6 per topic | about 7,000 per scenario |
| Segments | 30 to 40 per topic | about 5,000 |
| System prompt | | about 4,300 |

That gives 80,000 to 160,000 per topic call, which matches the measured 80,466 to 161,740. The bundle call carries all six topics' ledgers: about 144,000 of topic events, 195,000 of historical rows, 220,000 of assessments, 65,000 of scenario events. Measured: 701,692.

The "about 160,000 per call" in the brief is the average of six topic calls, one 700,000-token bundle call per round, six display calls and three small geography calls.

**`_quote_gate`** (1838). Pure. Checks each judge finding's shape (dict; `target`, `claim_text`, `severity` are strings), downgrades an `error` whose `claim_status` is not `false`, `absent` or `audience`, downgrades an error with no quote, drops a finding whose quote is not in the text, and re-points a finding to the segment that holds the quote. It does not check the type of `check`.

**`_merge`** (1966). Pure. Downgrades a judge error of check `date` or `figure` on a sentence the code checks passed, then removes duplicates by (target, first 80 characters of the quote, check).

**`_citation_findings`** (2014). Pure. Finds evidence ids cited by a stage or an imperative that no verified argument holds. Claim-gate errors.

**`_strip_invented_ids`** (2118), **`_id_lists`** (2091), **`_write_verdict_ids`** (2108). Remove such ids from unlocked prose. Write through `patch_topic_summary_field`, `patch_brief_field` and a direct `UPDATE forecast_scenario_verdicts`. No model. Write errors are not caught.

**Revert block** (2428-2459, inline). After the round that follows a repair, any changed, unlocked segment that now has more errors than before is written back to its earlier text and gets its earlier findings. Writes with `edited_by="narrative-repair-revert"`. A failed revert is logged and skipped.

**`_repair_with_cadence`** (2614). The repair.
1. Calls `_shorten_segments` for length errors.
2. Takes every unlocked segment that has an error.
3. Builds **one** payload (2630-2633): `organisation`; `ledger = _agent_ledger(ledger)`; the flagged segments; their error findings.
4. One call to `wiley_repair_agent` (`claude-sonnet-5-5`, temperature 0.2, max 8,000 output tokens).
5. For each returned segment: skips a bad shape, an empty or unchanged text, a text more than 1.5 times plus 200 characters longer, and a letter the letter gate rejects. Otherwise **saves it at once** (2664-2681). Repairing a tension body also blanks its display.
6. Returns `n + n_short`.

**Why the repair prompt was 2.5 million tokens.** Line 2630 sends `_agent_ledger(ledger)`, not `_bounded_ledger(...)`. `_agent_ledger` applies no cap. So the one repair call carries all six topics' full `events` lists (17,763 rows, an estimated 1.7 to 2.0 million tokens), all 3,543 historical rows (about 0.2 million), 29 assessments (about 0.2 million) and the scenario event lists. The size is the same whether 1 or 100 segments are flagged, and whichever topics they belong to.

**What happens when the repair call fails.** `AIModel.agenerate_response` returns the string "⚠️ Content exceeds maximum length…" instead of raising (`app/ai_models.py` 1264). `_call_agent` tries to parse it as JSON, fails, and **sends the same oversized prompt again** with two more messages (supervisor 295-320). That fails too and `_call_agent` returns `{}`. Back in the repair, `segs_out` is None, nothing is repaired, and the only trace is the INFO line "rewrote 0 of N flagged segments". The function returns `0 + n_short`. In round 0 `n_short` was 5, so the loop went on to a full second judge pass. In round 1 it was 0, so the loop stopped. Either way `rounds_run` had already been incremented.

**`_shorten_segments`** (2562). Sends over-length bundle segments (themes, overview, decision framework) to `wiley_display_agent` (`claude-sonnet-5-5`, max 3,000 output tokens), up to 2 calls. Saves a result that passes `display_ok` and the length check. `(out or {}).get("items")` at 2587 raises `AttributeError` if the model returns a JSON list.

**`_write_verdict_field`** (1999). One `UPDATE forecast_scenario_verdicts` that sets a key signal or the imperative. Raises on a DB error; both callers catch it.

**`finish_displays`** (2504). Up to 3 passes: write missing display sentences (`ensure_tension_displays`, up to 2 display-agent calls, writes), reload, run `preflight` and `judge` on **every** display segment, feed errors back as `problems`. After 3 passes it blanks the displays still in error. Raises `RuntimeError` when the brief row is gone (2529); the caller turns that into a blocking finding. The judge here is one call per topic that has a display, each with that topic's full bounded ledger.

**`_blocking_messages`** (2211). Pure. One line per claim-gate error or error on a locked segment. Feeds `result["blocking"]` and `narrative_preflight_blocking`. It does not decide the verdict.

**`_stored_findings`** (2316). Pure. Keeps every error and up to 80 findings in total.

### A3. What makes the verdict "blocked", and who computes what

`"blocked" if errors` (2491). An error from any source counts.

Computed by code, exact, and marked `gate: "claim"` (these also block in `narrative_preflight_blocking`):
- `_count_findings` (588): "two scenarios with supporting observations only" against the ledger tally.
- `_event_count_findings` (754): a count of a named scenario's supporting or challenging events against `n_confirm` / `n_counter`. A pack count is a warning.
- `_measured_share_findings` (951): "N% of sources" wording without a measured share.
- `_banned_word_findings` (1254) via `banned_wording` (1220): verdict words, probability, retired labels.
- `_silence_findings` (1275): only the exact "no confirming events" form.
- `_citation_findings` (2014): invented evidence ids.

Computed by code, severity `error`, **no claim gate** (they block the review verdict but not `narrative_preflight_blocking`):
- date not in the ledger (1821), figure not in the ledger (1829), length over the slide cap (`_length_findings`, 1597).

Computed by code, warnings only: `_sweep_findings` (516), `_date_basis_findings` (1398), `_signal_findings` (1353), `_repetition_findings` (1736), the non-exact silence forms.

Computed by a model:
- every judge finding (source `judge`). Code only filters them (`_quote_gate`, `_merge`);
- geography errors. They are labelled `source: "preflight"` (1719) but the U.S./non-U.S. call is `wiley_geography_agent`'s.

### A4. `narrative_preflight_blocking` (2265) and how it differs from the judge

It reloads the brief, items and events, builds the ledger (no historical rows, assessments from the saved payload), runs `preflight`, keeps only findings that are both `error` and `gate == "claim"`, adds `_citation_findings`, and adds a line for each topic with no loadable assessment. No model call, no write. It returns text lines; the supervisor stops the build if any exist (supervisor 3489-3495).

Differences from the judge: it reads fixed wording patterns and counts, never meaning. It ignores date, figure, length, geography and all judge findings. It covers locked prose. It is free and gives the same answer every time.

So "review blocked with 17 errors, code checks passed with 0" is consistent: all 17 errors were model findings.

### A5. The remaining functions (all pure, no I/O, no model, raise nothing in normal use)

| Function | Line | What it does |
|---|---|---|
| `_day_first_dates` | 33 | Finds "22 September 2026" style dates in a sentence. |
| `_argument_texts` | 424 | The statements and reasons of a scenario's assessment, as text. |
| `_fmt_num` | 438 | Every spelling of a number ("1", "1.0", "1.00"). |
| `_facts` | 455 | Dates, numbers and a lower-cased text of everything in a ledger, for the date and figure checks. |
| `_state_of`, `_state_key` | 492, 505 | Map a phrase or a scenario to an evidence state. |
| `_status_counts` | 578 | Scenarios per evidence state. |
| `_num_val`, `_pct_val` | 627, 898 | Number words to values. |
| `_Hit` | 687 | A match-like object for counts found by several patterns. |
| `_name_positions`, `_nearest_in_clause` | 703, 719 | Which named scenario a count belongs to. |
| `_dir_key`, `_own`, `_pack_count` | 736, 741, 746 | Direction of a count; the segment's own scenario; the assessed pack's count. |
| `_clause_span`, `_framed_near` | 916, 940 | Whether a framing word sits in the same clause as a share. |
| `_banned_patterns`, `_mask_names`, `_conditional` | 1090, 1100, 1121 | Build the banned-wording patterns; mask scenario names; exempt conditions. |
| `_names_forecast`, `_outside_source`, `_attributed`, `reported_speech` | 1144, 1180, 1191, 1212 | Decide whether a verdict or probability is ours or a quoted source's. |
| `banned_wording` | 1220 | Public. The wording check for one sentence; also called by the assessment controller. |
| `_trigger_texts` | 1338 | Trigger texts of a scenario's argument. |
| `_name_tokens`, `_norm_tok`, `_names_scenario` | 1491, 1499, 1506 | Scenario-name matching. |
| `_stem`, `_content_tokens`, `_event_text`, `_actor_tokens`, `_clause_of` | 1547-1584 | Word helpers for the geography and date checks. |
| `_claim` | 1762 | Marks findings with `gate: "claim"`. |

---

## B. Defects and risks, most severe first

**B1. The repair prompt has no size bound and no check against the model's limit.** Line 2630.
Trigger: any error on any unlocked segment, for a period with more than roughly 6,000 included events in total.
What happens: one call carries the whole ledger for all topics. For Q4 2026 that is 2.54 million tokens against a 1,000,000 limit, so the repair can never run, whatever is flagged. The judge path was bounded on 20 Oct (`_bounded_ledger`); the repair path was not.
VERIFIED (code, log, row counts).

**B2. A refused repair is treated as a finished round, and can lead straight to another paid judge pass.** Lines 2634-2637, 2473-2477, 2685; supervisor 278-282 and 295-325.
Trigger: the repair call fails for any reason while `_shorten_segments` rewrote at least one segment in the same round.
What happens: `_call_agent` returns `{}`; the repair logs at INFO and returns `n_short`; `review_and_repair` sees a non-zero result and runs the next round. On 11 Nov round 1 cost $8.33. `_call_agent` also re-sends the refused prompt once, because it cannot tell "refused" from "bad JSON".
VERIFIED (code and log).

**B3. Every round re-judges every segment, changed or not.** Line 2410.
Trigger: any second round.
What happens: all seven groups are sent again. On 11 Nov the six topic calls of round 1 had exactly the same input token counts as round 0 (161,740, 125,674, 108,533, 136,686, 80,466, 142,269), because only five bundle segments had changed. $4.33 bought nothing. The `changed` set exists (2470) but is used only for reverts.
VERIFIED (code and usage table).

**B4. `finish_displays` pays for a full judge pass over the displays even when it wrote none.** Lines 2523-2537.
Trigger: every run that reaches line 2479, including a run with no errors.
What happens: display segments are already judged in each main round (`_segments` includes them, 68-71). `finish_displays` judges them all again with each topic's full ledger. On 11 Nov: "0 written", six calls, 729,616 tokens, $4.03, five replies of `{"findings": []}`. With errors it repeats up to 3 times.
VERIFIED (code, log, usage table).

**B5. The stage has no spend cap, call cap or size check of its own.**
Trigger: always.
What happens: nothing in the file reads a budget. At the measured sizes one clean pass costs about $12.30 (one judge round $8.21, display judge $4.03, geography $0.11). The worst case allowed by the code is 3 judge rounds plus 3 display passes, about $37 on opus before the repair's own cost. That exceeds the build's $25 cap on its own.
VERIFIED (whole file read; grep for budget, spend, cost finds nothing).

**B6. The geography check fires on sentences that are not international lists, and its errors tell the repair to delete correct text.** Lines 1621-1623, 1648-1657, 1717-1721.
Trigger: a sentence containing "abroad", "overseas", or "in/across Europe|Asia|China|the EU|the UK" anywhere.
What happens: `_GEO_FRAME` matched "a surge **in China** licensing deals" and "researchers moving **abroad**". Every ledger event sharing an actor word and one content word with the sentence was then sent for placement, and each U.S. one became an `error`. Both geography errors stored on 11 Nov are of this kind: one flags "US price cuts at Novo Nordisk" and Amgen, the other lists about 20 NIH events. The sentences do not group those as international. The findings carry `suggested_fix: "Drop the U.S. development from the international list"`, so a working repair would remove true statements. They also count toward "blocked".
VERIFIED (regex, plus the two stored findings and their quotes).

**B7. The geography reply is cut off at 3,000 output tokens, and the failure blocks the build and repeats every round.** Lines 1669-1675, 1702-1705; agent `max_tokens: 3000`.
Trigger: enough developments in one call that the reply exceeds 3,000 tokens. B6 makes that likely, because one NIH sentence pulls in dozens of events.
What happens: the JSON is truncated, the retry asks for "the same content" under the same cap and is truncated again, `_call_agent` returns `{}`, nothing is cached, and a `review_failed` claim-gate error is added. Next round the full list is sent again. On 11 Nov all three geography calls used exactly 3,000 output tokens; the two in round 0 failed to parse.
VERIFIED (log and usage table). That the round 1 reply parsed although it also hit the cap I take from the absence of an error line; I did not see the reply.

**B8. The judge's bundle call is 700,000 tokens and two of its largest parts have no cap.** Lines 309-311 (`historical`), 375-398 (`_bounded_ledger` leaves `historical` and the assessments alone), 1908-1910.
Trigger: more historical rows or longer assessment limits than today. The comment at 327-329 records `claude-opus-5` refusing a 733,000-token judge call on 20 Oct; the 11 Nov call was 701,692.
What happens if refused: `_judge_one` returns a `review_failed` error for the bundle group; the six topic calls are still paid for; the verdict is blocked; with any other repairable error the loop repeats the same failure.
Sizes VERIFIED. That the limit is close is SUSPECT: I do not know the alias's current limit.

**B9. The judge is told to count events from a list, but the counts the writers were given are hidden from it.** Lines 320-321 and 415-417 (hidden fields), 829-838 (the code check treats a pack count as a warning), judge prompt rules "contradiction" and "identity".
Trigger: prose that states a count taken from the assessment's `counts` (the assessed pack), or a count in a sentence that does not name the scenario by its exact title.
What happens: the judge counts the scenario's `events` list, gets a different number, and raises an error the code check would only warn about. Two of the 15 judge errors on 11 Nov are this: "44 events support … while 17 challenge" (the stored pack count for "NISQ Limitations…" is 44 and 18) and "59 events supported the hybrid-access scenario" (pack count 60). The repair gets the same lists and the same rule, so it would rewrite toward the list count.
Code VERIFIED. The link to those two findings is inferred from the stored finding text and the stored pack counts.
Related, SUSPECT: each scenario's list is cut to the newest 80 (supervisor 1659) and `_ledger` drops the `events_label` that says so (256-258). A scenario with more than 80 linked events would be undercounted by the judge with no notice. No Q4 pack exceeds 78, so I do not think it bit this time.

**B10. Any model error blocks, and nothing but another paid model run can clear it.** Lines 2491, 1866.
Trigger: one judge error with `claim_status` false, absent or audience, or one geography error.
What happens: the verdict is "blocked". The only paths that clear a judge error are a repair followed by a re-judge, or a hand edit followed by a re-judge. Both mean a full paid pass (about $12). There is no way in this file to mark a finding as reviewed and wrong. One stored error even concedes its own point: "The scenario argument does name Meridian, so the claim rests on the argument", which the prompt says is supported. The judge is also not repeatable: the same 161,740-token prompt returned 273 output tokens in round 0 and 594 in round 1.
VERIFIED for this file. I did not read whether the supervisor or the UI offers a waiver later.

**B11. Repairs are saved before they are re-checked, and the safety net is weak.** Lines 2593-2600 and 2664-2681 (save), 2436 (revert only when the error count rises), 2647-2651 (acceptance checks).
Triggers and effects:
- The process is killed between the save and the next judge pass (the budget watch does exactly this). The repaired text stays in the database unreviewed.
- The repair deletes sentences. Fewer sentences means fewer errors, so the revert never fires. The only size check is an upper bound; there is no lower bound and no check that unquoted sentences came back unchanged.
- The revert compares error counts from two runs of a judge that is not repeatable (B10), so noise can revert a good repair or keep a bad one.
- Repairing a tension body blanks its display (2672-2674). A revert restores the body but not the display.
VERIFIED by reading. Not observed on 11 Nov because no repair ran; the 5 shortened segments were saved at 08:18:12 and re-judged in round 1.

**B12. The review can start a paid tail-risk generation, every round.** Line 2395; `wiley_delivery_service.py` 1386-1396.
Trigger: a topic whose saved tail-risk scan is missing or older than 90 days.
What happens: `_ensure_eos_for_bundle` runs `ExtremeOutlierService.run_generation` inside the review loop. Errors are swallowed.
SUSPECT: I did not read `run_generation` or check the age of the saved scans.

**B13. Three unguarded spots can abort the review after the judge has been paid.**
- 2587: `(out or {}).get("items")` and `x.get("display").strip()` assume the display agent's reply shape. A list reply or a non-string `display` raises.
- 1984 and 1991: `f.get("check") in _PREFLIGHT_OWNED` and the `seen` set need `check` to be hashable. `_quote_gate` (1850) checks `target`, `claim_text` and `severity` but not `check`. A judge finding with `check` as a list raises `TypeError`.
- 2167, 2191, 2203: write errors in `_strip_invented_ids` are not caught.
None of these is inside a `try` in `review_and_repair`, so the stage ends as "did not run to the end".
Code paths VERIFIED. Whether a model will produce those shapes is SUSPECT.

**B14. One successful shortening hides every other length finding from the repair.** Lines 2622-2624.
Trigger: two or more length errors, of which at least one is fixed and one is not.
What happens: `shortened` is built from all length-error targets when `n_short > 0`, not from the ones actually rewritten. The unfixed ones are removed from the findings sent to the repair for that round and are added to `changed`.
VERIFIED.

**B15. The date and figure checks are close to empty at this ledger size.** Lines 1819, 1827.
Trigger: a topic with thousands of events.
What happens: a figure passes when it appears as a substring anywhere in the joined text of all the topic's events (`n.lower() in corpus`), and a date passes when any event has that day and month. With 700 to 5,000 events per topic almost any number and any in-quarter date is present somewhere. On 11 Nov the code checks raised no date or figure finding at all.
Code VERIFIED. The effect is inferred, not measured.

**B16. All flagged segments go to one repair call with an 8,000-token reply cap.** Lines 2630-2634; agent `max_tokens: 8000`.
Trigger: many flagged segments, or long ones (the letter, the overview), so that the full texts exceed 8,000 tokens.
What happens: truncated JSON, one retry, then `{}` and zero repairs (as B2).
SUSPECT.

**B17. `rounds` counts repair attempts, not repairs.** Line 2473.
The 11 Nov result says `rounds: 2`; the repair agent rewrote nothing in either. VERIFIED.

**B18. `review_and_repair` ignores topics with no loadable assessment.** Line 2359.
`_missing` is discarded, so such a topic's prose is neither checked nor reported here. `narrative_preflight_blocking` does block on it (2291), so the build still stops later, after the review has been paid for. VERIFIED.

---

## C. Small-batch tests and cheaper operation

### Can the judge run on one topic or one segment as the code stands?

Not through `review_and_repair`. Its only parameters are `max_rounds`, `do_repair` and `actx`. `max_rounds=0` still runs all seven judge calls, the geography call and the display judge (about $12).

Yes by calling the inner functions directly. Both take the segments and the ledger as arguments:
- `judge(segments, ledger, organisation)` (1940) with a filtered segment list and `{topic: ledger[topic]}`;
- `_judge_one(label, segments, ledger, organisation)` (1914) for exactly one call.

The inputs come from read-only loaders: `_read_synthesis`, `_items_for`, `_segments`, `_load_events`, `_historical_events`, `_assessment_context`, `_ledger`. Skip `_ensure_eos_for_bundle` (B12) and `geography_findings` (B6, B7).

Cost of such a test is set by the topic's ledger, not by the number of segments. The cheapest topic call measured on 11 Nov was 80,466 tokens, $0.48 to $0.51 (by size this is very likely Scientific Publishing, the topic with 710 events and 126 historical rows; the usage table does not name the topic). One segment of that topic costs nearly the same, because the ledger is about 90% of the prompt. A bundle-level segment cannot be tested cheaply: it always carries the 700,000-token ledger ($3.89).

### Can the repair run on one topic or one segment?

`_repair_with_cadence(db, cadence, period_label, segments, findings, ledger, organisation)` (2614) accepts a subset of segments and a one-topic ledger. Two cautions: it **saves** what the model returns, and it runs `_shorten_segments` first (which also saves). To test without writing, build the payload as lines 2630-2633 do and call `_call_agent("wiley_repair_agent", payload)`.

Estimated prompt with a one-topic ledger, uncapped as the code stands: about 130,000 tokens for the smallest topic (710 events), about 650,000 for the largest (5,142 events plus 1,159 historical). At sonnet's rate in the usage table (about $3 per million input tokens) that is $0.40 to $2. A bundle-level segment needs the whole ledger and cannot run at all.

### The smallest changes that would allow a proper small-batch test

1. Line 2630: send `_bounded_ledger(_agent_ledger({t: ledger[t] for t in topics_of_flagged}), [s["text"] for s in flagged])`, and make one repair call per topic as the judge does. This alone brings the repair under the limit.
2. Add optional `topics` and `targets` parameters to `review_and_repair` that filter `segments` after line 2360, and a flag to skip `finish_displays`.
3. Before each `_call_agent` in `_judge_one` and `_repair_with_cadence`, measure `len(json.dumps(payload, default=str))` and refuse to call above a set size. Log the size at INFO.
4. Treat `{}` from the repair as a failure: log at WARNING, do not continue to another judge pass, do not count the round.
5. Re-judge only groups that contain a changed segment (the `changed` set already exists).
6. In `finish_displays`, judge only displays written in this call; skip the judge when `n == 0` on the first pass.

Two levers need no code change: `WILEY_LEDGER_EVENTS_CAP` (default 250, line 330) and `WILEY_SCENARIO_EVENTS_CAP` (default 80, supervisor 2650). Setting the first to 40 would cut about 20,000 tokens from each topic call and about 125,000 from the bundle call, while still listing first the events the prose names. It does nothing for the repair, the historical rows or the assessments.

### What is pure and free to run

No model call and no write: `_segments`, `_mark_locked`, `_ledger`, `_agent_ledger`, `_bounded_ledger`, `events_for_prose`, `_judge_groups`, `preflight` and every check it calls, `_quote_gate`, `_merge`, `_citation_findings`, `_blocking_messages`, `_stored_findings`, `banned_wording`, `reported_speech`. `narrative_preflight_blocking` reads the database and is otherwise free.

Free tests worth running before any paid call:
- **Size report.** Build the judge payload for each group exactly as lines 1916-1920 do, and the repair payload as 2630-2633 do, and print the JSON length of each. The 11 Nov figures above are the baseline to compare with. This would have shown the 2.5-million-token repair prompt for nothing.
- **Geography frame count.** Run lines 1639-1659 without the model call and print each matched sentence with the number of events it pulls in. This would have shown the two false matches in B6 and the oversized list in B7.
- **Replay of stored findings.** Feed the 15 stored judge errors and their segments through the repair payload builder to see the prompt size per topic before paying for a repair.

### Input size per judge call if only the events linked to the named scenarios were sent

From the code and the row counts, per scenario named in a segment:
- linked events: at most 80, about 100 tokens each, so at most 8,000; most Q4 scenarios have far fewer (stored pack counts run from 0 to 78, median about 15);
- the assessment's argument, state and reasons: about 2,100 to 2,800 tokens (stored arguments are 6,900 to 10,100 characters);
- the assessment's grouped limits, if kept: about 4,000 to 5,000 more.

Add the system prompt (about 4,300) and the organisation (a few hundred).

| Call shape | Est. input tokens | Est. cost at $5.50 per million | Today |
|---|---|---|---|
| One segment naming one scenario, limits dropped | 8,000 to 16,000 | $0.04 to $0.09 | 80,000 to 162,000 |
| One topic, all its scenarios, all its segments, no topic events, no historical, limits dropped | 25,000 to 60,000 | $0.14 to $0.33 | 80,000 to 162,000 |
| Bundle segments, all 29 scenarios | about 130,000 | $0.70 | 701,692 |
| Bundle segments, only the scenarios a segment names (say 3) | about 30,000 | $0.17 | 701,692 |

One caution on that design: several judge rules ("unsupported", "window", "hypothesis as fact") rely on the topic's own events and the historical rows. Dropping them outright would make the judge call true statements unsupported. The existing mention filter (`_event_mentioned`, 342) already picks the topic events and could pick the historical rows the prose names; the waste is the fill "then the newest others up to the cap" at 367-371.
