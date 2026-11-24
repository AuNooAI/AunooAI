# Review 5: input gates, evidence state, evidence window

Reviewed on 11 Nov 2026, read-only. Tenant tree: `/home/orochford/tenants/wileytest.aunoo.ai`.

Files read in full:
- `app/services/wiley_evidence_gates.py` (953 lines), called "gates" below.
- `app/services/wiley_evidence_state.py` (600 lines), called "state".
- `app/services/wiley_evidence_window.py` (76 lines), called "window".
- In `app/database_query_facade.py`: `get_forecast_bundle_synthesis` (9690), `list_extracted_events` (10267), `count_window_articles_skipped` (15098), `extraction_batch_uris` (15146), `get_window_articles_by_uris` (15176), `list_article_admissions` (15234), `list_window_articles` (15251), `merge_bundle_payload_section` (15284), `update_bundle_payload_section` (15515).

Read in part, only to check a claim: `wiley_event_extraction.py` 2717-2774, 2925-3020, 3353-3560; `wiley_evidence_search.py` 2590-2700, 1653-1672, 3934-3945; `wiley_bundle_supervisor.py` 972-1000, 1765-1787, 2783-2796, 4294-4306; `wiley_delivery_service.py` 420-450, 540-556; `forecast_assessment_service.py` 1903-1966.

Not read: `latest_assessment_for_bundle_topic`, `with_history`, `_is_active_link`, `events_for_scenario`, `_protocol_window`, `_admitted_articles`, `app/tasks/wiley_evidence_monitor.py`, the controller. I ran no query, so every statement about what the live rows hold is marked SUSPECT.

Two facts used below. The server clock is CET and Python is 3.12.3. `articles.submission_date` is a text column filled by `CURRENT_TIMESTAMP` (database_models.py 363).

---

## A. Walkthrough

Order is the order `run_input_gates` (gates 908) runs things.

### A1. Loading

**`latest_protocols`** (called at gates 925; lives in `wiley_evidence_search.py` 1653). Reads the newest protocol per topic and scenario. If it raises, the gates add one message "evidence protocols could not be read" and carry on with `protocols={}` and `known=False`. Live data: yes, a protocol rebuilt by the controller changes the result.

**`_load_inputs`** (gates 77). Reads the saved brief with `get_forecast_bundle_synthesis`, then for a cached render loads the latest assessment of each saved topic, applies overlay display names, and loads events with `_load_events`. A saved topic with no assessment goes in `missing_topics` and becomes a finding at gates 939. Live data: yes. The cached path always takes the latest assessment, so a new assessment run changes the scenarios checked.

**`_load_events`** (gates 48). `SELECT * FROM extracted_events` for the period through `_fetchall_with_rollback`, which re-raises. Returns included events grouped by the event's `topic`, and the set of topics that have any row. No finding of its own; an error makes the whole gate return "could not load the bundle inputs".

**`_load_recount`** (gates 157). For each topic with a usable extraction record, counts now what extraction should have read. Reads: the saved brief again for `evidence_run.run_id` (178), `list_window_articles` (195), `list_article_admissions` (196), `extraction_batch_uris` (201), `_collected_by_cutoff` (204), `count_window_articles_skipped` (214), `_ledger_extracted_uris` (223), `controller_read_uris` (226). Raises when a record has no window or no source topics (194). Live data: every one of these reads changes on a running site.

- **`_ec_key`** (118): the key the topic's extraction record sits under, display name or source name.
- **`_protocol_scope`** (133): the window from the first protocol of the topic that has one, and the sister topics. Only the window is used.
- **`_day`** (128): first ten characters as a date. Raises on a bad value.
- **`_collected_by_cutoff`** (232, patched today): fetches `submission_date` for the window URIs and drops any article whose time is after the record's `at`. An unparsable time keeps the article in. Compares identities.
- **`_ledger_extracted_uris`** (267, patched today): every URI in `details.extracted_uris` of any search-ledger row for the topic and period. Not filtered by run.
- **`controller_read_uris`** (304): the same list, limited to research runs of finished controller runs that recorded no error.
- **`_table_exists`** (296): `to_regclass`.
- **`_source_topic`** (360): reads every overlay file on disk and returns the source topic for a display name. Swallows every error and returns None.

### A2. Gates, in `gates_from` order (gates 878)

`scenario_rows` (state 257) runs first and builds one row per scenario not marked Done.

**1. `_extraction_gate`** (737). Per topic, in this order:

| Check | Line | Finding when | Live? | Identity or total |
|---|---|---|---|---|
| Record exists | 747 | no dict under the topic's name | no | n/a |
| Record error | 751 | `ec.error` set | no | n/a |
| Has a count | 753 | `approved_in_window` is None | no | n/a |
| `_skipped_messages` (715) | 757 | live `skipped_now.not_analyzed` > 0 or `no_alignment_score` > 0; falls back to the stored count when there is no live one | **yes, with no cutoff** | total only |
| Read vs need | 760 | stored `read` < stored `approved_in_window + admitted` | no | total |
| Failed batches | 762 | stored `batches_failed` > 0 | no | total |
| `_scope_messages` (664) | 765 | record's window differs from the protocol window; or any protocol version differs from `ec.protocol_versions` | yes (protocols) | identity by scenario name |
| No event rows | 768 | `read > 0`, no event row under display or source name, and `events_persisted != 0` | yes (events) | n/a |
| No recount | 774 | topic missing from the recount | no | n/a |
| `_recount_messages` (605) | 777 | see below | **yes** | mixed |

`_recount_messages` makes three findings:
- Late admissions (622-637). An admission created after `at` fails unless its URI is in `batch_read` or `ledger_read`, or the search hand-off for the topic finished after it with no failed batch, or a finished controller run read it. Identity for the first, second and fourth test; the hand-off test is by time only.
- Unread window articles (649-655, patched today). `window_uris - batch_read - controller_read - left_out` is not empty. Identity. Live.
- Count (656-660). `len((window_uris - left_out) | earlier admissions)` is greater than stored `approved_in_window + admitted`. Total. Live.

**2. `_handoff_gate`** (570). Finding when the evidence run's retrieval stage is `failed`, or a topic's hand-off has a failed batch. Reads only `payload.evidence_run`. Not live. Totals.

**3. `_coverage_stage_gate`** (589). Finding when the evidence run has stages and the coverage stage is not `done`. Reads only the payload. A stage that is `running` fails it.

**4. `_protocol_ledger_gate`** (781). Per scenario row: finding when no protocol exists for the scenario name, or the coverage status is `not_recorded` or `not_run`. Skipped for cadences outside `ASSESS_CADENCES` (`protocols_required`, 868). Identity by scenario name. Live through protocols and assessments.

**5. `_undecided_link_gate`** (794). Per included event that is not manual: finding for each active link with no `decided_by` and no `locked`. Identity. Live: any job that writes or re-links an event can add an undecided link.

**6. No scenarios** (903). Finding when `scenario_rows` is empty.

`_lock_gate` (832) and `_locked_keys` (820) are not called by anything in this path.

### A3. Fingerprints

**`fingerprint_from`** (392). `hash` covers, per scenario: topic, name, supporting and challenging counts and event ids, coverage status, baseline kind and percent. `render_hash` adds every included event's topic, id and `updated_at`.

**`render_content_from`** (431). Hash of the whole payload except `release_approval`, the locked keys, the saved topic list, each assessment's id, summary, locked keys and verdicts, the overlays' `deck_scenarios`, and optionally the review status.

**`evidence_fingerprint`** (483). The two above; `release_hash` = evidence `render_hash` + content without review status.

**`snapshot_source`** (465). The saved topic list plus the full overlay file of each topic.

**`fingerprint_diff`** (507). Words for what changed between two fingerprints. Pure.

### A4. `wiley_evidence_state.py`

Pure text and projection helpers. `scenario_row` (223) and `scenario_rows` (257) are the only ones the gates use; they look events up by `events_by_topic.get(topic)` and coverage by `coverage_payload.get(topic)`, exact name only. No finding is produced in this file.

### A5. `wiley_evidence_window.py`

`window_clause` (40) is the SQL predicate both window queries use: a valid date in the first ten characters of `publication_date`, between `:win_start` and `:win_end`. A row with an invalid date is in neither the window list nor the skipped count. `window_bounds` (59) raises when the window is missing or inverted.

---

## B. Defects and risks

Most severe first. "Patch" marks a problem in one of today's four patches.

### B1. Patch. The live skipped count has no intake cutoff, so the gate fails whenever a newly collected article is waiting for analysis. VERIFIED.
- Lines: gates 212-214, 727-733, 756-757; facade 15108-15117.
- Defect: `_collected_by_cutoff` is applied to the window list (204) but `count_window_articles_skipped` is called with the window only.
- Trigger: the site collects an article with a publication date inside 21 Sep to 9 Nov, and it is not yet analysed, or it is analysed with no alignment score. That is the same stream of late arrivals that made the first patch necessary.
- Result: "N approved articles in the window were never analysed ... run extraction again" on a build, export, download or approval, with no change to the brief. It clears and comes back as the collector runs. An article that fails analysis without getting a reject status keeps it failed for good.
- Before the patch the stored count had the opposite fault. The fix needs the same cutoff on the count, or the count restricted to articles the site held at `at`.

### B2. Patch. The identity check only credits batches stored under the evidence run's id, and three of the four extraction callers store none. VERIFIED.
- Lines: gates 198-201, 649-655; `wiley_event_extraction.py` 3472 (`ckpt = ... if run_id else None`); callers without `run_id` at `wiley_bundle_supervisor.py` 994, 2791, 4301. Only `_stage_extraction` (`wiley_evidence_search.py` 3940) passes one.
- Trigger: the build itself. After the controller builds new protocols, `extraction_scope_problems` reports older protocol versions and line 994 runs extraction again for those topics with no run id. That run rewrites the record with a new `at` and a new count, but writes nothing to `wiley_extraction_batches`.
- Result: every article approved since the evidence run's own read is in `window_uris` (the new `at` lets it in) and not in `batch_read`. The gate says "N approved articles in the window have no stored extractor answer" for articles the build has just paid to read. Running extraction again by the same route cannot clear it.
- Second cost: with no run id there is no checkpoint reuse, so line 994 re-reads the whole topic window at full price each time a protocol version moves.
- The same result follows when the checkpoint store turns itself off after one failed write (`ExtractionCheckpoint.disabled`, 2739, 2754): the read happens, nothing is stored.

### B3. Patch. A failed read of the run id or of the stored batches is reported as "never read". VERIFIED.
- Lines: gates 177-181 and 200-203.
- Defect: both `except` blocks swallow the error. `run_id` becomes None or `batch_read` stays empty, and the key `batch_read` is always present (228), so line 649 runs.
- Trigger: a dropped connection, or a `uris` value that is not a JSON array (`jsonb_array_elements_text` raises, facade 15151). Also any period whose payload has no `evidence_run.run_id`.
- Result: every approved window article, about 8,000, is listed as never read, with the instruction to run extraction again. The gate fails closed, but the message points at a paid re-read when the fault is a read error. `get_forecast_bundle_synthesis` (facade 9718) also swallows errors and returns `{}`, so the outer `try` at 177 never sees them.

### B4. A failed read of the saved brief looks like "no extraction record" on a fresh build. VERIFIED.
- Lines: facade 9718-9720; gates 91, 107, 747.
- Trigger: any database error in `get_forecast_bundle_synthesis` while a build passes its own `items`.
- Result: `synth` is `{}`, the payload is `{}`, and every topic gets "no extraction coverage record, so there is no proof every approved article in the window was read". On the cached path the message is "the bundle has no scenarios to check". Both fail closed and both name the wrong cause.
- Related, outside my scope but on the path: `wiley_bundle_supervisor.py` 2785-2794 calls `list_extracted_events`, which returns `[]` on any error (facade 10302), and `if not already:` then starts a full extraction with no run id. A transient read error there starts a paid run. VERIFIED for those lines only.

### B5. Patch. The cutoff is the time extraction finished, not the time it listed the articles. VERIFIED.
- Lines: `wiley_event_extraction.py` 3447 (list), 3474 (the read, which can take hours), 3518 (`at`); gates 204.
- Trigger: an article is collected and approved after the topic's list was taken and before `at`.
- Result: its `submission_date` is before the cutoff, so it stays in `window_uris`. It was not in the list, so it is in no batch. The identity check fails on it. The cutoff should be a time taken before line 3447.
- An admission created in the same gap is worse. It is classed `earlier` (gates 625, 633), so it is never identity-checked; it only adds one to `now`. If one other article has left the approved list, the totals match and an admitted article that nobody read passes. Logic VERIFIED; whether anything admits during extraction is SUSPECT.

### B6. Patch. The count check can now only produce false failures. VERIFIED.
- Lines: gates 656-660.
- Defect: `now` includes articles that were approved after the read and then read by a finished controller run. The identity check credits them (`- by_controller`, 650); the count check does not, and `counted` is the record's old figure.
- Result: "N articles are approved or admitted in the window now, but extraction counted M; run extraction again" while every article has an identified read. So the two checks can disagree. Since the identity check covers everything the count check could catch for window articles, the count check adds only this failure and the masked case in B5.

### B7. Patch. The fourth patch is applied to admissions only, not to the identity check. VERIFIED.
- Lines: gates 626 uses `ledger_read`; 650 does not.
- Trigger: an approved window article that extraction did not read, later read by a search's own batch whose controller run was killed.
- Result: it passes as an admission and fails as a window article, "never read", which is the case the patch was written to end. Whether a live article is in this state is SUSPECT.

### B8. Patch. `_ledger_extracted_uris` credits reads from any earlier run of the period. VERIFIED for the code, SUSPECT for the trigger.
- Lines: gates 279-282. The query filters on cadence, period and topic, not on `run_id`.
- It does not credit an article whose own batch failed: `wiley_evidence_search.py` 2666-2668 adds a chunk's URIs only when that call had no failed batch, no capture error and no unchecked passages.
- It does credit a URI read under an older protocol version or before the period's events were rebuilt, because ledger rows outlive both. If events for the period are ever cleared and rebuilt, old ledger rows still say "read".
- Type risk: a `details` value that parses to a list makes `.get` raise (292), and the whole gate returns "could not load the bundle inputs", hiding every other finding. The same at 356.

### B9. Patch. `_collected_by_cutoff` mishandles a date-only `submission_date`. VERIFIED for the code, SUSPECT for the data.
- Lines: gates 257-263.
- Defect: the "+01" repair tests `raw[-3] in "+-"` and two digits at the end. "2026-11-10" matches (`-10`), becomes "2026-11-10:00", fails to parse, and the article stays in the count for ever.
- Other shapes: "2026-11-10 08:12:33.123456+01" and shorter fractions parse on Python 3.12. A value with no zone is taken as UTC (`_ts`, 547). The server is CET, so a zone-less local time reads one hour late and an article collected in the hour before the cutoff is dropped as "collected after". Combined with B5 that hides an unread article. I found only `func.now()` and `func.current_timestamp()` writers (facade 604, 2202), which carry a zone, so this needs a non-standard writer to happen.
- With no `at` on the record, nothing is left out (249) and the original rising count returns.

### B10. Patch, design. An article left out by the cutoff is read by no period. SUSPECT.
- Lines: gates 240-242 ("belongs to the next period's read").
- The window is by publication date (window 8-13). An article published on 5 Nov and collected on 11 Nov is outside Q4's cutoff. Whether the next period's window starts early enough to include 5 Nov depends on the next forecast date, which I did not read. If it does not, the article is never read and nothing records it apart from one `logger.info` line (206). `collected_after_cutoff` is put in the recount (216) and never used.

### B11. Patch. `left_out` has no checks and is lost when extraction runs again. VERIFIED.
- Lines: gates 220-221, 648-656; `wiley_event_extraction.py` 3488-3518 and 3557.
- No code writes `left_out`; a grep of `app/` and `scripts/` finds only readers. It is set by hand.
- The gate accepts any dict with a `uri`. It does not check that the URI is in the window, belongs to the topic, or produced no event. A URI in the list is excused in this period for good.
- It can hide an article it should not in one case: a URI listed for one reason stays excused after it is admitted before `at` and counted, because line 650 subtracts it without looking at why it was listed.
- It is not honoured for late admissions (626) or the skipped count, so listing an article does not clear those findings.
- `set_bundle_payload_path(..., "extraction_coverage", topic, cov)` replaces the topic's record, and `cov` is built fresh, so any re-run of extraction for the topic drops the list and the note in the brief.
- Adding the list changes the payload, so `release_hash` changes and an existing approval no longer matches (see B14). That is correct, and worth knowing before editing it after sign-off.

### B12. `skipped_now` passes articles that were never read, by design, and one case not by design. VERIFIED.
- Lines: facade 15110-15114; gates 727.
- By design: `low_alignment` (score at or below 0.3) is counted and ignored. An article scored 0.3 or lower after the read is never read and never reported.
- Not by design: an article whose `publication_date` fails the date pattern (window 24-32) is in neither the window list nor the skipped count. It is invisible to every gate.
- An article that moves from unanalysed to approved after the read is caught by the identity check only if its `submission_date` is before the cutoff. That is the intended rule.

### B13. Topic names: three lookups accept the display name or the source name, two accept only one. SUSPECT.
- Lines: `_by_topic` (gates 368) and `_ec_key` (118) accept both. `scenario_rows` (state 262) and `coverage_for` (state 193) use the assessment's display name only. `list_article_admissions(..., wiley_topic=key)` (gates 196) uses only the extraction record's key.
- Two of the six topics have a display name that differs from the stored topic: "Open Science Transition" (stored "Open Science Transition Uncertainty") and "Scientific Publishing" (stored "Scientific Publishers - General Monitoring").
- If events or coverage for those two sit under the stored name, their scenarios show zero observations and "no search ledger", and the fingerprint counts are wrong, with no finding that says why. If the search records admissions under the other name, the gate never sees them. One free query per table settles this (section C).

### B14. The release and render hashes cover fields that change with no change to the evidence. VERIFIED for the code.
- Lines: gates 407-411, 424-428, 447, 502.
- `render_hash` includes every included event's `updated_at`, for all topics in the period, including topics not in the brief. Any write that sets `updated_at = NOW()` (25 such statements in the facade, among them the merge SQL at 14828) changes it even when no field changed. `release_hash` is built on it, so an approval stops matching.
- The content hash covers the whole payload except `release_approval`. That includes `extraction_coverage` (with its `at` and checkpoint counts), `evidence_run` (stage times), `lock_fingerprint`, `whats_changed`, `duplicate_review`. Any stage that rewrites one of these changes `release_hash`.
- It includes each assessment's `id`, and the cached path loads the latest assessment (gates 99). A new assessment for a topic changes the hash, the scenario set and the gate results.
- `fingerprint_from`'s `hash` includes `basis_kind` and `basis_pct`, which come from the overlay files on disk. `snapshot_source` includes the whole overlay file. Editing an overlay file marks the snapshot stale and changes the evidence hash.
- `_sha` uses `default=str`. A set inside the payload would hash in an unstable order. I saw none.
- Whether the build's own `items` and the saved-brief `items` have the same shape (history, overlay baseline) I did not verify. If they differ, the hash the gates passed at build time differs from the one a later render computes. SUSPECT.

### B15. `_scope_messages` asks for a full re-read whenever a protocol version moves. VERIFIED.
- Lines: gates 679-687.
- Any protocol rebuilt or added after extraction gives "extraction ran against older protocol versions". The comment at 677 says the protocol's sister topics are not the reader's scope, yet a version change still demands the read again. This is the trigger for B2.
- The protocol window used is the first one found (148). If two scenarios of a topic carry different windows, which one wins depends on row order. SUSPECT.

### B16. `_undecided_link_gate` checks links nobody will judge again. SUSPECT.
- Lines: gates 806-813.
- It walks every included event of every topic in the period, including topics not in the brief and links to scenarios that are now Done or renamed. If the link judge only visits current scenarios, such a link stays undecided and the gate cannot pass. I did not read the judge.
- `e.get("scenario_relevance")` is iterated as loaded. If the column ever returns a string, `x.get` raises and the result is "input gates could not run".

### B17. One bad record hides all other findings. VERIFIED.
- Lines: gates 193-194, 936-938.
- A topic record with no `source_topics` or window raises inside `_load_recount`, and the operator sees only "input gates could not load the bundle inputs". The same for a bad date in `_day`. Each fix then reveals the next failure, which matches "failed each time at a different stage".

### B18. `_coverage_stage_gate` fails while any evidence run is in progress. SUSPECT.
- Lines: gates 596-602.
- A status of `running` or `pending` is a finding. If the evidence monitor restarts stages on a schedule, exports fail during that time. A new evidence run also brings a new `run_id`, which empties `batch_read` until extraction has run under it (B2). I did not read the monitor.

### B19. The hand-off test credits a late admission by time alone. SUSPECT.
- Lines: gates 627-628.
- A search admission created before the retrieval stage finished counts as read when the topic's hand-off had no failed batch. The hand-off only sends that run's own hits. An admission written by another process in that time, with the same `admitted_by`, is credited without a read.

### B20. Cost of running the gate. VERIFIED for the code.
- Lines: gates 195; facade 15266-15281.
- `list_window_articles` is called with the default `content_chars=6000` to get URIs only. Six topics and about 8,000 articles is up to about 48 MB fetched on every gate run, and the gate runs on every export, download and approval. `_source_topic` re-reads every overlay file on each call and is called several times per topic.
- The `LEFT JOIN raw_articles` returns one row per raw row. If a URI has two raw rows, extraction's `approved = len(arts)` counts it twice and the gate's set counts it once, which loosens the count check. SUSPECT.

### B21. Facade writers. VERIFIED.
- `update_bundle_payload_section` (15515) replaces a whole top-level key, so two writers of the same key lose each other's work. It appends to `edit_history` on every call with no limit. If the payload is not an object it is replaced by `{}` without a message.
- `merge_bundle_payload_section` (15284) is a one-level merge and also resets a non-object section to `{}`. Both create a new row for a period label that does not exist, so a mistyped label makes a stray brief row.
- `list_article_admissions` (15234) returns every topic's admissions when `wiley_topic` is empty.

### What I checked and found sound
- `_fetchall_with_rollback` and `_fetchone_with_rollback` re-raise (facade 142-200), so the window list, the skipped count, the admissions and the events fail closed.
- Admission `created_at` is `timestamptz` (migration ev_003, line 160) and the record's `at` is UTC-aware, so those comparisons are zone-safe.
- The alignment floor is 0.3 in both the reader (`_MIN_ALIGNMENT`, extraction 2084) and the gate's defaults.
- A stored batch is written before the event rows (extraction 2958), so `batch_read` can credit an article whose events were never written. The record's `error` field catches that case (3484, gate 751).
- The gates read no wall clock.
- I found no statement that resets `submission_date` on update. I searched three patterns only.

---

## C. What can be tested for free

Every function in the three service files makes no model call and no write. The only writers in scope are the two facade methods `merge_bundle_payload_section` and `update_bundle_payload_section`.

| Function | What it reads | Stage it protects |
|---|---|---|
| `run_input_gates` (gates 908) | everything below | the writers (build), every export, download and approval. Running it now lists every finding the next build will stop on. |
| `_load_inputs`, `_load_events` | saved brief, assessments, events | all later stages; shows whether the brief and events load |
| `_load_recount` | window list, admissions, stored batches, ledger | the extraction gate. Print per topic: `len(window_uris)`, `collected_after_cutoff`, `skipped_now`, `len(batch_read)`, `len(left_out)` |
| `_collected_by_cutoff` | `articles.submission_date` | the cutoff patch (B5, B9) |
| `_ledger_extracted_uris`, `controller_read_uris` | ledger, controller runs | late admissions (B7, B8) |
| `gates_from` | loaded inputs only (pure) | same as `run_input_gates`, on a saved copy of the inputs |
| `_extraction_gate`, `_recount_messages`, `_skipped_messages`, `_scope_messages`, `extraction_record_problems`, `extraction_scope_problems` | loaded inputs (pure) | the paid controller run and the post-controller re-extraction (supervisor 956-994) |
| `_handoff_gate`, `_coverage_stage_gate`, `_protocol_ledger_gate`, `_undecided_link_gate` | payload, protocols, events (pure) | writers and exports |
| `fingerprint_from`, `evidence_fingerprint`, `render_content_from`, `fingerprint_diff` | loaded inputs, review row, overlays | render cache, release approval. Run twice a few minutes apart to see whether `render_hash` or `release_hash` moves with no edit (B14) |
| `snapshot_source`, `deck_overlays` | overlay files | publication freeze and its "is current" check |
| `scenario_rows`, `scenario_row`, `evidence_state`, `coverage_for` and the text helpers in state | loaded inputs (pure) | every renderer's counts |
| `window_clause`, `pub_date_sql`, `parse_day`, `window_bounds`, `in_window` | nothing (pure) | extraction, search, the gate's window queries |
| `list_window_articles`, `count_window_articles_skipped`, `list_article_admissions`, `extraction_batch_uris`, `get_window_articles_by_uris`, `list_extracted_events`, `get_forecast_bundle_synthesis` | one SELECT each | as above |

Free checks that would settle the SUSPECT items, each one SELECT:
1. B1: `count_window_articles_skipped` per topic now, and the same count with `submission_date` at or before the record's `at`. A difference is the number of articles that fail the gate for arriving late.
2. B2 and B3: `SELECT run_id, topic, count(*) FROM wiley_extraction_batches WHERE period_label = 'Q4 2026' GROUP BY 1, 2`, against `payload.evidence_run.run_id` and each record's `at`. A record whose `at` is later than its newest stored batch was written by a run with no run id.
3. B5: per topic, window articles with `submission_date` between the record's oldest stored batch time and `at`.
4. B9: `SELECT length(submission_date), count(*) FROM articles GROUP BY 1` to list the shapes present; any of length 10 hits the date-only fault.
5. B12: window-topic articles whose `publication_date` fails `VALID_DATE_RE`.
6. B13: `SELECT DISTINCT topic` from `extracted_events`, `wiley_article_admissions`, `wiley_evidence_ledger` and `wiley_extraction_batches` for the period, and the keys of `payload.coverage` and `payload.extraction_coverage`, against the two display names.
7. B14: `evidence_fingerprint(..., with_content=True)` twice with a collector cycle in between.
8. B16: active undecided links grouped by whether the scenario is still in `scenario_rows`.
9. B20: `SELECT uri, count(*) FROM raw_articles GROUP BY 1 HAVING count(*) > 1 LIMIT 5`.
