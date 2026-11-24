# Review 7: event extraction (`wiley_event_extraction.py`)

File: `/home/orochford/tenants/wileytest.aunoo.ai/app/services/wiley_event_extraction.py` (5,767 lines). I read all of it, in order.

What I also read, only as far as needed:

- `app/database_query_facade.py`: `list_extracted_events` (10267), `_ee_insert` (14854), `_ee_fated_rows` (14835), `_ee_links_locked` (14899), `_ee_merge_locked` (14934), `list_window_articles` (15251), `count_window_articles_skipped` (15098), `extraction_batch_get/put/list` (15123-15174), `merge_duplicate_events` (15307), `reconcile_merge_group` (15388), `set_bundle_payload_path` (15495), `upsert_extracted_event_ex` (15538).
- `app/services/wiley_bundle_supervisor.py`: `_call_agent` (243-325), `_refresh_after_controller` (966-1000), `link_audit_findings` (1724), `_decide_open_pairs` (2719), the start of `run_pipeline` (2755-2885), the `events` stage (4290-4305).
- `app/services/wiley_assessment_controller.py` lines 3140-3250, `app/services/wiley_evidence_search.py` lines 2490-2512 and 3925-3985.
- `data/auspex/agents/wiley_event_extractor_agent.md` (whole prompt) and the `model_config` of the four judge agents.
- `.env` variable names only (not values).

What I did not read: the assessment pack builder, the writers, the reviewer, the publication snapshot, `typesafe_client` (the Jev client), `wiley_source_capture.capture_for`, `report_corpus._source_topics_for`. I ran no query, so every row count below comes from your brief or from comments in the code, and I say which.

Models, from the agent files: the extractor is `bedrock-kimi-k2-5` (max 16,000 output tokens); the link judge, window judge and event judge are `claude-opus-5`; the reconcile writer is `claude-sonnet-5-5`. "Jev" is the TypeSafe small model, called through `_jev_cached` (3950), which stores every answer in the `jev_cache` table and never stores a failure.

---

## A. Walkthrough

### A0. The five questions, answered first

**What decides `include_in_deck`.** Nothing about relevance does. A row is in the deck unless one of these four things takes it out:

1. `_ee_insert` (facade 14886) writes `include_in_deck = true` for every new row unless the event dict says otherwise.
2. `_event_row` (2614-2618) sets it false when the event date is before the window start. The row is kept as `event_state = "historical"`.
3. A merge sets it false on the row merged away (`merge_duplicate_events`, facade 15359; `reconcile_merge_group`, facade 15468).
4. The window judge sets it false when it rules a row historical and the rule at 5388-5396 lets it apply (5417-5424).

An analyst can also exclude a row in the editor (not in this file). There is no cap, no ranking, no confidence floor and no "must have a scenario link" rule. `requires_review` does not change it.

**How many events per article.** No limit, in code or in the prompt. The prompt says "Extract every material event in the batch ... do not stop at the most striking few" (agent file lines 56-59) and rule 1 says to emit the same event once for each article that reports it (lines 100-104). The only bound is the reply size: 16,000 tokens for a batch of 8 articles. A reply that overflows is not cut short; `_call_with_split` (2234) halves the batch and asks again, so the bound does not hold either. Your figures give 29,000 / 8,000 = 3.6 events per article.

**How relevance to the topic is filtered before an event is stored.** Two filters, one in SQL and one in the prompt:

1. The article must have `topic_alignment_score > 0.3` (`_MIN_ALIGNMENT`, 2084; SQL at facade 15272-15273), be analysed, and not be in a reject state. A hand-added article skips the score test. Admitted articles (directed search hits) skip all of it.
2. The prompt's "topic materiality gate" (agent file lines 71-86) asks the model to skip off-topic events. No code checks the model's answer.

After that, `_event_row` (2547) drops an event only when actor, action or subject is empty ("incomplete") or no article can be matched to it ("no_source"). Low confidence does not drop it. With captures on, low confidence does not even hold it for review (2594). An event with no scenario tag is stored like any other.

**How duplicate pairs are generated.** `near_duplicate_pairs` (1487) groups the rows by topic and calls `_candidate_pairs` (3911) on each group. Two rows of one topic are a pair when all of these hold:

- their dates are at most 7 days apart, or either has no date (an undated row is compared with every row of the topic, 3942-3946);
- they share an actor word, or one actor is the acronym of the other, or they share two words across actor and subject;
- they share two "specific" words across actor and subject, or one specific word and a source URL. "Specific" means not in `GENERIC_PAIR_WORDS` (3863, 26 words such as "university", "company") and not a word of the topic's own name.

Why 29,000 rows gave 376,922 pairs (about 26 open pairs per row). I can name the causes from the code, but I cannot split the number between them without the data:

- The rule compares every included row with every other included row of its topic inside a 7-day band. The window is 50 days long, so each row meets roughly a third of its topic. The work grows with the square of the rows per topic.
- The extractor is told to write one row per article per event. A story carried by k articles gives k rows and k(k-1)/2 pairs. Thirty articles on one announcement give 435 pairs.
- Two events from the same article share a URL, so one shared specific word is enough. An article with m events about one actor gives up to m(m-1)/2 pairs.
- The pair rule runs on all included rows. It does not look at whether a row has a scenario link (1635). A code comment (4806-4808) says Jev scored 3% of the Q4 rows at 0.3 or more, so most pairs are between rows that can never appear as evidence.
- The decider's word list is shorter than reconcile's (see defect B5), so the decider sees pairs reconcile never asked about.

**What the extraction coverage record contains and when it is written.** `run_event_extraction` builds one record per topic at 3488-3558 and writes it with `set_bundle_payload_path(..., "extraction_coverage", topic, cov)` at 3561, straight after that topic's extraction returns or fails, before the next topic starts and before any judge runs. A failed write is only logged (3562-3563). Fields:

- counts: `approved_in_window`, `admitted`, `read`, `articles_returned`, `events_persisted`, `batches_total`, `batches_failed`, `before_window_kept`, `source_by_quote`;
- `fates` (how each event landed) and `dropped` (reason counts);
- `approved_skipped_by_filters` (not analysed, no score, low score), `admitted_unreadable`;
- `window`, `source_topics`, `protocol_versions` (the gates compare these with the latest protocols);
- `checkpoint` (`reused`, `stored`, `disabled`);
- `read_uri_digests`: one 16-character digest per article read (about 8,000 across topics);
- `texts_cut`, `texts_cut_detail`, and every batch whose status is not "ok";
- with captures on: `capture` (per-article read list, grounding counts, passage check counts) and `passage_holds` (one entry per held event);
- `error` when anything failed, `captures_off`, `suppressed_deleted`, `limits`, `at`.

A topic skipped for "no assessment" or "evidence window not frozen" gets a three-field record in memory (3432) that is never written to the payload, because the `continue` at 3435 skips the write.

### A1. `run_event_extraction` (3353), in execution order

| Step | Function, line | What it does | Reads | Writes | Model calls | Raises when |
|---|---|---|---|---|---|---|
| 1 | `_capture_mode` 2653 | Says whether source captures are on (table exists and env does not turn them off). | env, DB catalogue | nothing | none | not read further |
| 2 | `_pipeline_capture_budget` 2672, `CaptureBudget.of` | One fetch allowance for the whole run: 60 free direct fetches, or `WILEY_CAPTURE_FETCHES`. | env | nothing | none | none |
| 3 | `_bundle_topics` 3168 | The topic list: the argument, else every topic of the saved brief. | whole synthesis row, payload included | nothing | none | facade error |
| 4 | `seed_legacy_tombstones` 3305 | Only with `legacy_events_path`. | backup file, events, tombstones | `deleted_events` | none | file unreadable or not a JSON list (3276): stops the run |
| 5 | `latest_protocols` (other file) | The stored protocols. A failure is logged and treated as "no protocols" (3416-3418). | DB | nothing | none | swallowed |
| 6 | per topic: `_assessment_for` 3174, `_protocol_window` 2121 | Finds the assessment and the frozen window. Missing either: the topic is skipped with an error record that is not saved. | DB | nothing | none | none |
| 7 | `_source_topics_for` (other file) | The topic's source topics. A failure falls back to the topic's own name (3440-3441). | DB | nothing | none | swallowed |
| 8 | `list_window_articles` facade 15251 | Every approved article of the source topics in the window with score above 0.3, with the first 6,000 characters of text. No row limit. | `articles`, `raw_articles` | nothing | none | DB error propagates: the whole run stops |
| 9 | `count_window_articles_skipped` facade 15098 | Counts what step 8 left out. | `articles` | nothing | none | swallowed into `{"error"}` (3454) |
| 10 | `list_article_admissions`, `_admitted_articles` 3318 | Adds articles a directed search admitted for this period and topic. | admissions, articles | nothing | none | DB error propagates |
| 11 | `_capture_or_mark` 2682 | Gets captured page text for every article. On any failure it returns `{}` and the error text; the run goes on. | captures table, may fetch pages | captures table | none (fetches only) | never: every exception is caught (2712) |
| 12 | `ExtractionCheckpoint` 2717 | Only when `run_id` is given. | | | | |
| 13 | `extract_events_for_articles` 2868 | See A2. A raise is caught at 3478; the partial result and the error go into the coverage record. | | | | caught here |
| 14 | coverage record 3488-3563 | See A0. | | payload `extraction_coverage[topic]` | none | write failure swallowed |
| 15 | `_run_stage("reconcile", ...)` 3567 | Only with `judges=True` (the default). See A3. Any exception becomes `{"status": "failed"}` (3248). | | | | never |
| 16 | `_run_stage("duplicates", ...)` 3568 | The duplicate decider. See A4. | | | | never |
| 17 | `_run_stage("links", ...)` 3569 | The link judge, every topic. See A5. | | | | never |
| 18 | `_run_stage("window", ...)` 3570 | The window judge. See A6. | | | | never |
| 19 | precedence 3571-3576 | Not run. The stage records that it is off. | | | none | |
| 20 | `_run_stage("sync", ...)` 3578 | `_sync_events_into_payload`. See A7. | | | none | never |

Return value: `{"extraction": {topic: coverage}, "stages": {...}}`. The function itself raises only from steps 3, 4, 8 and 10.

### A2. `extract_events_for_articles` (2868) and what it calls

| Function, line | What it does | Reads | Writes | Model calls | Raises when |
|---|---|---|---|---|---|
| `extract_events_for_articles` 2868 | Sends the articles to the extractor in batches of 8, four at a time, then writes the events. All batches are called before any row is written (gather at 2962, write phase at 3003). | articles passed in; captures | admissions (only for directed-search hits, 2927-2938); `extracted_events`; checkpoint table | extractor: `ceil(articles / 8)` calls, plus splits | `ValueError` when no window (2913). Anything from the write phase, re-raised with `.partial` (3006-3011) |
| `_scenario_briefs` 2131 | Name, claim, minority view and conditions of each deck scenario. | assessment, protocols | | none | `s["name"]` missing cannot happen (`_deck_scenarios` skips nameless) |
| `_stable_batches` 2822, `_plain_batches` 2818, `_batch_key` 2805 | Reuses stored batches whose articles, capture text hash and scenario briefs are unchanged; slices the rest in order. | checkpoint | | none | none |
| inner `run` 2944 | Reads the checkpoint, else calls the model, then stores the batch if every leaf came back. | checkpoint | checkpoint | | none |
| `_call_with_split` 2234 | One call per batch. A reply without an `events` list halves the batch and retries, down to single articles, which get one more try. Worst case for one batch of 8: 23 calls. | | | extractor | never (returns the error) |
| `_extractor_payload` 2210, `_capture_item` 2190 | Builds the prompt input: per article up to 12,000 characters of captured text, or the summary (1,500) when no usable capture. Scenario briefs are sent in full in every batch. | | | none | none |
| `_write_batches` 3075 | Per batch: build rows, run the passage check, upsert each row, one at a time. A batch whose checkpoint already records its write is replayed from the record and not written again. | | `extracted_events`, checkpoint | Jev | any exception from the three rows below |
| `_event_row` 2547 | Turns one model event into a row. Sets the date (falls back to the article date; a date after the article date or the as-of day is replaced by the article date), marks before-window events historical and out of the deck, turns scenario tags into candidates. | | | none | `AttributeError` when `actor`, `action` or `subject` is not a string (2559-2561); `TypeError` when `scenario_relevance` is not a list (89) |
| `event_source` 2295, `_source_article` 2266, `_source_by_quote` 2280 | Finds the article an event cites, by index or by which capture holds the quote. | captures | | none | none seen |
| `ground_event` 2321 | Looks the quote up in the captured text. Found: grounding "passage". Not found: "no_passage" and the row is held. No usable capture: "summary_only". | captures | | none | none seen |
| `check_passages` 2521, `passage_check_probability` 2416, `apply_passage_check` 2480 | Asks Jev whether each row's passages state the event. A failed call leaves the passage "unchecked". | captures | row dict in memory | Jev: one call per row that has passages | exceptions inside the call are caught (2535) |
| `db.facade.upsert_extracted_event_ex` facade 15538, `decide_upsert` 1003, `merge_event_fields` 424 | Decides where the event goes: merge into the row with the same key, follow a merge to the survivor, take the fate of a row Jev calls the same development, stay deleted, or insert. | exact-key row; rows sharing a URL; every excluded or merged row of the topic (`_ee_fated_rows`); tombstones | `extracted_events` | Jev: one call per candidate row or tombstone (0 when the key matches exactly) | `JevUnavailable` when Jev gives no answer for any candidate (1080); DB errors |

Counts of calls for one topic with A articles and E events: about A/8 extractor calls; about E Jev passage checks; for each event with no exact-key row, one Jev call per row that shares its URL or is an excluded or merged row passing the pair rule.

### A3. Reconcile: `reconcile_events_for_bundle` (4668), `reconcile_events_for_topic` (4303)

One record per real-world event. It is the only stage that rewrites a row's wording.

- Reads: the topic's included, unmerged rows; the whole synthesis payload once per topic (4350); every row of the topic again for the survivor map (4352).
- `recheck_other_wording` (4230): Jev passage check, one call per row that has passages waiting under `passages_other_wording`; writes the row through `_ee_merge_locked`.
- `_group_rows` (4011): Jev same-event check, one call per candidate pair that is not already recorded distinct (cached). Raises `JevUnavailable` when any pair has no answer after one retry (4038).
- Writer `wiley_event_reconciler_agent` (Sonnet): one call per batch of groups holding at most 24 rows (4406-4414). A single group larger than 24 rows goes in one call whatever its size.
- `_judge_records` (4164): `wiley_event_judge_agent` (Opus), one call per 20 records, missing ones asked once more.
- For each accepted record with new wording: one Jev passage check (4570), then `reconcile_merge_group` in one transaction.
- Refused records are stored as "distinct" decisions through `record_duplicate_decision` (4658), one call per merged id.
- Writes: `extracted_events` (survivor's text, links, URLs, retrieval; merged rows out of the deck), payload `duplicate_review`.
- Raises: `JevUnavailable`; `AttributeError`, `TypeError` or `ValueError` on writer output of the wrong type (see B17). `reconcile_events_for_bundle` catches everything per topic and returns `{"error"}`.

### A4. The duplicate decider

| Function, line | What it does | Reads | Writes | Model calls | Raises when |
|---|---|---|---|---|---|
| `decide_duplicates_for_bundle` 1817 | Decides every open pair of the whole period. No topic, row or pair limit. Repeats the whole pass after any pass that merged something. | all rows of the period and the whole payload, once per pass (`DecisionContext` 1689) | see below | see `_decide_pairs` | whatever `_decide_pairs` raises; pending "distinct" decisions are flushed first (1856-1857) |
| `audit_duplicate_decisions` 1628 | The open pairs: `near_duplicate_pairs` over the included rows, minus pairs with a recorded decision. Read-only. | rows, `duplicate_review` | nothing | none | `KeyError` if a pair names a row not in `by_id` (cannot happen from its own rows) |
| `_decide_pairs` 1864 | Asks Jev for every open pair first (8 at a time, all results held in memory), then decides in order. Below 0.6: distinct. At 0.85 or more with the same figure, state and date: merge, keeping the stronger row's wording. Otherwise: provisional distinct. | | | Jev: one call per open pair, minus pairs split by lifecycle state. Cached. | `JevUnavailable` on the first pair with no answer (1895) |
| `record_duplicate_decision` 1748 | Stores one decision. "same" merges the rows and stores the entry in one transaction. "distinct" stores the entry (batched in the decider, one payload rewrite each elsewhere). | a `DecisionContext`; builds a new one (all rows plus the whole payload) when the caller passes none | `extracted_events`, payload `duplicate_review` | none | `ValueError` for a bad decision word, for an automated merge of a hand-set row (1790), for a merge that would join rows recorded distinct (1796); `KeyError` for an unknown id (1777) |
| `merge_into_survivor` 1663 | Works out the survivor's links (`inherit_links`), URLs and retrieval. Pure. | | | none | `float()` in `inherit_links` on a non-numeric `p` |
| `merge_duplicate_events` facade 15307 | The merge transaction. Survivor: links, URLs, retrieval, review flag. Other row: `include_in_deck = false`, `merged_into`, a note. Payload: the decision. | both rows `FOR UPDATE` | `extracted_events`, payload | none | `ValueError` when a row is missing; DB errors |

One decision is stored per pair, for ever. At 376,922 pairs that is 376,922 entries in `payload.duplicate_review`.

### A5. `inherit_links`, the link judge, `audit_merged_links`, `_is_active_link`

`_is_active_link` (1122). True when the entry is a dict, is not `rejected`, is not `candidate`, and its direction is "confirms" or "counters". It does not look at `decided_by`, `judged` or `locked`. So an extractor tag is never active (it is a candidate), and a link with no judge on record still is.

`inherit_links` (1144). Pure. Takes the survivor's links and the merged rows' links and returns the survivor's new list.

- A key (scenario plus direction) the survivor lacks: a rejection is copied as a rejection; a locked link stays locked unless the survivor already locks that scenario; every other entry (candidate, active or locked) becomes a candidate carrying `inherited_from`, `inherited_at`, the old rationale and the old `p` (1196-1199).
- A key the survivor already holds: a rejection on the merged row may replace an undecided entry (`_rejection_wins`, 1132). An active or locked link on the merged row is noted under `also_from`. The 10 Nov patch (1180-1189): when the survivor holds the key only as a candidate with no `inherited_from` and the merged row held it active, the survivor's candidate gets `inherited_from`, `inherited_at`, `p = max(own p, merged p, 0.5)` and the merged row's rationale if it had none.
- Raises: `ValueError` from `float()` when a `p` is a non-numeric string (1187); `int(mid)` on a bad id.

`links_to_decide` (1248). Pure. What the Opus judge must rule on for one row: this run's Jev proposals and the row's stored candidates unless that key is already settled on the current text; active links no judge ruled on; decided links and automated rejections whose event text changed. Locked scenarios and hand rejections are never sent. With `scored_only`, a stored candidate with `p` below 0.3 is not sent, unless it carries `inherited_from` (the 10 Nov exception, 1294).

`judge_event_links_for_topic` (4865).

- Reads: the assessment, the protocols, every row of the topic that is unmerged and either in the deck or historical (4894-4897). With `row_ids`, only those rows.
- Jev pass (4909-4916): one call per row per scenario, both directions in one call, 6 at a time, cached. On your numbers that is rows of the topic times about 5 scenarios. Raises `JevUnavailable` if any pair has no answer after one retry (4920).
- Proposals: confirms or counters at 0.6 or more; counters between 0.3 and 0.6 goes to the judge as a "missed counter check".
- Opus judge (`_judge_links`, 4832): one call per 40 links, one after another, each carrying every scenario with its protocol conditions. Links with no verdict are asked once more. Still missing: `StageIncomplete` (4861), and nothing is written for the topic.
- A second Opus round judges reversals queued by the first (4986-5010).
- Writes, last of all (5012-5050): per changed row, `scenario_relevance`, `text_hash` and `retrieval.link_screen` through `_ee_links_locked`, called on the event loop.
- `jev_only=True`: no Opus call; Jev proposals are stored as candidates.
- `WILEY_LINK_JUDGE_SCORED_ONLY` is read inside (4953). Default off.

`judge_event_links_for_bundle` (5753) loops the topics and turns any exception into `{"error": ...}` for that topic.

`audit_merged_links` (1413). Pure. For every merged-away row, follows `merged_into` to the final survivor (at most 10 hops). Each active link on the merged row must be on the survivor as an active link with the same key, or as a rejection with a non-empty reason. Each hand rejection must be on the survivor as a rejection or under a lock. Anything else is an offender. It does not look at whether the survivor is in the deck. Raises on a non-integer `id` or `merged_into`. `audit_merged_links_for_bundle` (1460) reads the rows through `list_extracted_events`, which returns an empty list on a database error.

### A6. `judge_event_window_for_bundle` (5227)

- Reads: the whole synthesis row, the window, every included row of the listed topics. With `linked_only` (argument, else `WILEY_WINDOW_JUDGE_LINKED_ONLY`, default off) only rows where `row_has_link` (4803) is true: an active link, or a candidate with `p` of 0.3 or more.
- Skips a row whose `retrieval.window_judge` marker matches this window and this wording with a ruling of "in_window" or "historical".
- `_passage_contexts` (5097) loads the full text of every capture of every cited URL in one query, then cuts 600 characters each side of each passage.
- Rows with no passage get one SQL lookup each for the article's title and summary (5305), on the event loop.
- Opus: `ceil(rows / 15)` calls, 5 at a time, all results held in memory; rows the model left out are asked once more.
- Writes (only with `apply=True`): the marker (`_mark`, 5340) for "in_window" rows and for historical rulings it could not apply; for an applied historical ruling, `event_date`, `date_basis`, `event_state = 'historical'`, `include_in_deck = false`, a note, `text_hash` and restamped passages (5417). On a unique-key collision it merges the row into the row holding the key through `record_duplicate_decision(..., "same", ...)` (5438).
- Raises: `ValueError` when no window is frozen (`_period_window`, 5202); `AttributeError` on a reply of the wrong type (see B17). A failed model call does not raise (see B15).

### A7. `_sync_events_into_payload` (3737)

Writes the What's Changed list into the payload. Reads the whole synthesis row and every included row of the period (all topics). Picks the top 14 across all topics (`_DECK_CAP`, 3654) by number of active links, then figure, then confidence (`whats_changed_rank`, 3657). Writes eight to eleven payload keys, one atomic `jsonb_set` each (3764-3802). It does not write `extracted_events`. No model call. Raises `ValueError` from `_compute_coverage_shifts` on a bad window (3607) and on any facade error; with no frozen window it records "skipped" and returns.

### A8. `ExtractionCheckpoint` (2717)

Stores each extractor batch in `wiley_extraction_batches`, keyed by run id, topic and batch key. `get` returns the stored record; `put` stores a batch whose every leaf came back; `mark_written` replaces the record with `{"leaves", "written"}` after the batch's rows are written; `stored_batches` lists them for `_stable_batches`. The first database error in `get`, `put` or `stored_batches` sets `disabled`, and from then on every method is a no-op for the rest of the topic. `mark_written` has no guard of its own; its caller catches (3160-3164). `MemoryCheckpoint` (2777) is the in-memory version for tests and dry runs.

### A9. Readers other modules use

`events_for_scenario` (2033) returns every confirming and every countering row for a scenario: in the deck, not historical, not merged, not held for review, source-checked. No cap and no order. `unchecked_events_for_scenario` (2047) returns the rest. `whats_changed_events` (3667) is the only place a cap is applied.

---

## B. Defects and risks, most severe first

VERIFIED means I read the code path end to end. SUSPECT means the logic is as stated but I did not confirm the trigger or the size on the data.

**B1. A failed read of the events table starts a full paid extraction of every topic.** VERIFIED.
Lines: supervisor 2786-2794; facade 10302-10304; this file 3353.
`list_extracted_events` catches every exception and returns `[]`. `run_pipeline` reads it and, `if not already`, calls `run_event_extraction` for all topics. Trigger: any error on that `SELECT *` of 29,000 rows (statement timeout, pool exhausted, connection dropped). What happens: the extractor reads every window article again (about 1,100 batches on this site by the comment at 2068-2069), then, because `judges` defaults to true, reconcile, the decider, the Opus link judge and the Opus window judge run on every topic. No `run_id` is passed, so nothing is checkpointed. The call is outside the period lock that the `events` stage takes (4294-4301). The surrounding `try` logs any failure as "non-fatal" (2804-2805).

**B2. One missing verdict throws away every Opus link verdict for the topic.** VERIFIED.
Lines: 4855-4861, 4965, 5012-5050.
`_judge_links` raises `StageIncomplete` when any link still has no usable verdict after one retry. Verdicts live only in memory, and rows are written after both rounds finish. Trigger: one link out of thousands that the judge skips twice, or one failed batch twice (`_call_agent` returns `{}` on any model error). What happens: nothing is written, the topic reports an error, and the next run pays for every batch again, because only Jev answers are cached. The batches also run one after another (4842), so a topic with 4,000 links is 100 serial Opus calls with no saved progress.

**B3. Duplicate pairs are built over every included row, not over rows that can reach the brief, and the build stops on any undecided pair.** VERIFIED.
Lines: 1635, 1487-1507, 3911-3947; supervisor 1733-1736.
The pair rule has no link test. Trigger: the current data (17,763 included rows; the comment at 4806-4808 says Jev scored 3% of rows at 0.3 or more). What happens: about 300,000 Jev calls in the decider, one stored decision per pair, and a build that cannot start while any pair is open. The window judge and link judge got a "linked rows only" filter on 9 Nov; the pair rule, reconcile and the duplicate audit did not.

**B4. Nothing limits what is in the deck, which is why 17,763 rows are.** VERIFIED.
Lines: facade 14886; this file 2594, 2614-2618, 2033-2051.
See A0. A row with no scenario link, low confidence and a summary-only source is `include_in_deck = true`. `events_for_scenario` then returns every linked, checked row with no cap or order. The caps that exist are elsewhere and narrow: 0.3 on the article's alignment score, the model's own materiality judgment, and 14 lines for What's Changed. The 200-articles-per-topic cap was removed on purpose on 17 Oct (comment 2056-2062). The "under 0.6 confidence is held" rule stopped applying once captures were on (2590-2594, 19 Oct).

**B5. The decider uses a looser pair rule than reconcile, so it asks Jev about pairs reconcile never saw.** VERIFIED.
Lines: 1499 against 4368-4373; also 1053.
Reconcile treats the words of the topic's name and of its source topics' names as generic. `near_duplicate_pairs` and `decide_upsert` pass only the topic's own name. The comment at 1496 says "the same pre-filter as reconcile". Trigger: any topic with source topics whose names add words. What happens: extra open pairs, each a new Jev call and a stored decision. Size not measured.

**B6. Both cost switches default to off and are not set in the site's `.env`.** VERIFIED for the code and `.env`; I found them set only on the command line in `work/q4_brief/build_capped.py`.
Lines: 1240-1245, 4824-4829.
Any run from the web app, the evidence monitor or a script that does not export `WILEY_LINK_JUDGE_SCORED_ONLY=1` and `WILEY_WINDOW_JUDGE_LINKED_ONLY=1` takes the unfiltered path: every extractor tag goes to Opus (15,777 on the Q4 rows by the comment at 1261) and every included row goes to the Opus window judge (17,763 rows is about 1,185 calls). The result records which path ran (`scored_only`, `linked_only`), but only after the money is spent.

**B7. The 10 Nov exception in `links_to_decide` lets through every candidate a merge carried, not only the ones the audit needs.** VERIFIED logic, SUSPECT size.
Lines: 1196-1199 with 1294; audit rule at 1443.
The audit only objects to a merged row's active link left undecided on the survivor. But `inherit_links` stamps `inherited_from` on every entry it carries to a key the survivor lacks, including the merged row's unscored extractor tags. The scored-only filter then exempts all of them. Trigger: any merge where the merged row has an extractor tag the survivor does not. What happens: those tags go to Opus although Jev put them below the bar, which is the cost the switch exists to avoid.

**B8. Four paths still leave "undecided candidate on the survivor" after the patch.** VERIFIED by reading; none run.
- The window judge merges on a key collision (5438) and runs after the link judge (3569-3570; `wiley_evidence_search` 3963-3966). Nothing judges the inherited candidates before the build's audit.
- The build runs the link judge only when its own decider merged something (supervisor 2727). Candidates left by an earlier failed link stage are not picked up, so the audit fails on every build until someone reruns the judges.
- The link judge never reads an excluded, non-historical survivor (4894-4897), but the audit checks every merged row whatever the survivor's state (1423-1456). An analyst who excludes a survivor creates an offender no automated stage can clear.
- `_key_holder` (5460) searches merged-away rows too, and `merge_duplicate_events` does not check `merged_into` on the keeper. A collision with a merged-away row puts the links on a row that is not the final survivor; the audit then reports "link never carried to the survivor". SUSPECT that this occurs.
Also: rows merged before 10 Nov do not get `inherited_from` from this code. They need the one-off repair (I saw `work/q4_brief/carry_merged_links.py` by name only and did not read it).

**B9. The patch writes a probability nobody measured.** VERIFIED.
Line: 1187.
`p = max(own, merged, 0.5)` gives 0.5 to a candidate when neither row had a Jev score. Two readers then treat it as a Jev score: `row_has_link` (4815) counts the row as linked, so it enters the window judge; `resolve_links` (1351) copies it onto the final link as `p`. A reader of the row cannot tell 0.5 from a real score.

**B10. One bad event or one Jev miss aborts a topic's whole write phase; without a run id the model's replies are lost.** VERIFIED.
Lines: 2559-2561, 89, 1080, 3144, 3006-3011, 2945.
`_event_row` calls `.strip()` on `actor`, `action` and `subject` with no type check, and `_normalize_scenario_relevance` iterates whatever it is given. `decide_upsert` raises `JevUnavailable` on one unanswered check. None is caught per row. Trigger: the model returns `"actor": ["NIH", "NSF"]`, or Jev times out once. What happens: every later batch of the topic stays unwritten. On the build paths there is no checkpoint, so the next run pays the extractor again. With a checkpoint the reply is kept, but a malformed event is replayed from the checkpoint on every resume and fails the same way each time.

**B11. The checkpoint saves less than it seems to.** VERIFIED.
- It exists only when `run_id` is passed. The three calls in the supervisor (994, 2791, 4301) pass none. Only the evidence job does (`wiley_evidence_search` 3940).
- The batch key includes the scenario briefs (2815). Any change to a claim, minority view or condition makes every batch new. `_refresh_after_controller` reruns extraction exactly when a protocol version changed.
- A batch with one failed leaf is not stored (2956), so its good leaves are paid again.
- One database error disables the checkpoint for the rest of the topic (2738-2741, 2753-2755); the run carries on calling the model and storing nothing.
- A new run id reuses nothing.

**B12. The build can re-extract a whole topic, with all judges, in the middle of a build.** VERIFIED call; I read the trigger only as far as its docstring.
Lines: supervisor 984-994; `wiley_evidence_gates` 707-712.
After the assessment controller runs, any topic whose extraction record names different protocol versions, window or source topics than the latest protocols is passed to `run_event_extraction` with defaults: all window articles, judges on, no run id. This runs after assessments were written, so it changes the rows they rest on.

**B13. The decider's bookkeeping grows with the number of stored decisions.** VERIFIED.
- `_distinct_across` (1649) calls `_is_distinct` with no index, so each lookup walks every stored decision (1600-1609). The comment at 1621-1623 records this exact fault for reconcile on 9 Nov; this caller was not changed.
- `note_merge` (1744-1745) drops the index, so the next decision rebuilds it over every stored decision. That is once per merge.
- Every pass re-reads all rows and the whole payload and recomputes every candidate pair (1846-1847).
- Reconcile's refusals (4658) and the window judge's collision merge (5438) call `record_duplicate_decision` with no context, so each call reads all rows and the whole payload (1774-1775) and each "distinct" rewrites the whole payload (1812).

**B14. `duplicate_review` stores one entry per pair inside the synthesis payload.** VERIFIED that it does; SUSPECT on size (about 300 bytes an entry would make 376,922 entries over 100 MB; I did not measure).
Lines: 1783-1787, 1717, facade 15284-15305.
Every function that calls `get_forecast_bundle_synthesis` reads it (`_bundle_topics`, `run_event_extraction` 3419, reconcile once per topic 4350, the window judge 5244, `_sync_events_into_payload` 3741), and every `set_bundle_payload_path` rewrites the value. `_sync_events_into_payload` alone does eight to eleven such writes. If the publication snapshot copies the payload, this section is a candidate for a large share of the 180 MB. One read-only query settles it: `SELECT pg_column_size(payload->'duplicate_review'), pg_column_size(payload) FROM forecast_bundle_synthesis WHERE cadence='quarterly' AND period_label='Q4 2026'`.

**B15. A failed window-judge call is reported as a limit, the stage says "ok", and the rows are paid for again.** VERIFIED.
Lines: supervisor 278-282; this file 5315-5330, 5354-5359, 3200, 3219-3230.
`_call_agent` swallows model errors and returns `{}`, so the `BaseException` test at 5320 never fires for them and `failed_batches` stays 0. The rows count as `missing_verdicts`, which `_stage_failed` does not treat as a failure. Related costs in the same function: rulings are applied only after every batch returns, so a restart mid-run loses all of them; an "unknown" ruling is never marked, so those rows are sent on every run (5364-5367); `apply=False` pays for the calls and marks nothing; the marker includes the window end (5267), so a changed as-of day re-judges every row.

**B16. Each new event is compared with every excluded, merged and historical row of its topic.** VERIFIED.
Lines: facade 15583 and 14835-14845; this file 1061-1066, 3144.
`_ee_fated_rows` runs `SELECT *` (retrieval JSON included) for the topic on every upsert that has no exact-key row, and the upserts run one at a time. Jev is asked once per row that passes the pair rule. The cost per event grows with the rows already stored, so a re-extraction over 29,000 rows is far slower and makes far more Jev calls than the first one did. The comment at 3037-3038 measured 45 minutes for 3,000 events at an earlier, smaller size.

**B17. Model replies are read without type checks in four more places.** VERIFIED by reading.
- Link judge 4846: `(jout or {}).get("links")` raises `AttributeError` when the reply is a JSON list. The topic fails after its batches were paid.
- Window judge 5325-5327: the same for a list reply, and `v.get("id")` raises when an item is not a dict. Only `TypeError` and `ValueError` are caught. The exception leaves the function before any ruling is stored.
- Reconcile 4421 (list reply), 4133 (`event_state` of an unhashable type), 4550 (`float(rec.get("confidence"))` on "high"). An exception at 4550 stops the topic part-way: earlier groups are merged, later ones are not, and the refusals collected so far are never recorded because that loop comes after (4655).
- `_sync_events_into_payload` 3784: `s.get("size")` on a non-dict item of `surprises`.

**B18. A failed capture step does not stop the extractor.** VERIFIED.
Lines: 3466-3477, 2712-2714.
When `capture_for` fails, `captures` is `{}` and every batch is still sent, with summaries only. The coverage record then carries an error that the gates stop on, so the topic must be extracted again, and the batch keys differ (no capture hash), so no checkpoint applies.

**B19. The link judge and the pair rule also spend on rows that are out of the deck.** VERIFIED.
Line: 4897.
Historical rows are read by the link judge: one Jev call per scenario each, and Opus for whatever is proposed. A comment at 2584 says 307 of 463 events were before the window in one earlier sample. I do not know the share now.

**B20. Audits and stages pass when the events read fails.** VERIFIED.
Lines: facade 10302-10304; this file 1463, 1699, 3743, 4894, 5248.
With `[]` from a failed read: `audit_merged_links_for_bundle` finds no offenders, `audit_duplicate_decisions` finds no open pairs, the link judge and window judge return normal-looking zero counts, and `_sync_events_into_payload` writes an empty What's Changed list over the stored one.

**B21. Coverage can be lost after the money is spent.** VERIFIED.
Lines: 3560-3563.
A failed `set_bundle_payload_path` is logged as a warning. The extraction gate then finds no record and asks for extraction again.

**B22. A reconcile group larger than 24 rows goes to the writer in one call.** VERIFIED.
Lines: 4406-4414.
The comment at 4404 says 70 rows overran the reply. Connected components over 3,000 rows a topic can be far larger. The call is wasted, the group counts as "unjudged" (a limit), and it is sent again on every run.

**B23. Database work runs on the event loop.** VERIFIED by reading; effect on the site SUSPECT.
Lines: 5047 (one locked write per row), 5305 (one lookup per row), 5344 and 5417 (updates), 3579 (the sync), 4894, 5248.
If these stages run inside the web process, the site does not answer while they run.

**B24. Merge chains are followed for at most 10 hops, and the row reached is used as if final.** VERIFIED logic, SUSPECT that chains get that long.
Lines: 988-996, 1405-1410.
After 10 hops `follow_merges` and `_final_survivor` return a row that is itself merged away. The upsert would add sources to it and the audit would check links against it.

**B25. Admitted articles are extracted twice.** VERIFIED.
Lines: 3457-3461; controller 3155.
A directed-search hit is extracted when it is admitted, then again by the window pass on every extraction run, because admissions are appended to the window list.

---

## C. Small-batch tests

### C1. What each stage accepts as a limit, with the code as it is

| Stage | Smallest paid unit | Call |
|---|---|---|
| Extraction, fixed articles | any list of articles | `extract_events_for_articles(db, topic, assessment, articles, cadence="quarterly", period_label=..., protocol=<topic's protocols>, not_before=start, as_of=as_of, use_captures=True, capture_budget=0, checkpoint=MemoryCheckpoint())` |
| Extraction, one topic | the topic's whole window (no article limit exists) | `run_event_extraction(cadence="quarterly", period_label="Q4 2026", topics=["<topic>"], judges=False, run_id="<fixed id>")` |
| Reconcile | one topic, all its included rows | `reconcile_events_for_topic(db, topic, cadence=..., period_label=...)` |
| Duplicate decider | the whole period (no topic or pair limit) | `decide_duplicates_for_bundle(cadence, period_label)` |
| Link judge, Jev only | fixed rows | `judge_event_links_for_topic(db, topic, cadence=..., period_label=..., row_ids=[...], jev_only=True)` |
| Link judge, Opus | fixed rows | the same without `jev_only` |
| Window judge | one topic, all its unmarked rows (no row limit) | `judge_event_window_for_bundle(cadence, period_label, topics=["<topic>"], linked_only=True, apply=False)` |

Notes that change how to test:

- `extract_events_for_articles` always writes to `extracted_events`. To test on 8 or 16 fixed articles without touching the Q4 rows, pass a scratch `period_label` (for example "Q4 2026 TEST") and the real protocol for the window. Get the articles with `db.facade.get_window_articles_by_uris(uris)`. Export both switches first; they are read from the environment of the process that runs the call.
- Always pass `run_id` to `run_event_extraction`. Without it nothing is checkpointed.
- `judges=False` matters: the default runs all four judges on every topic in `topics`.
- The link judge with `row_ids` writes those rows. With `jev_only=True` the only cost is Jev, and the answers are cached for the real run.
- The window judge with `apply=False` writes nothing, but it also stores no marker, so the same rows are paid for again on the real run. For a small paid test it is cheaper to keep `apply=True` and limit the rows: the function has no row limit, so that needs a temporary caller-side filter or a new parameter.
- The decider has no small unit. For a paid sample, call `same_event_probability(a, b)` on N pairs taken from `audit_duplicate_decisions`. It writes only to `jev_cache`, so the real run gets those answers free, and it gives the share of "same" answers without merging anything.

Every model-calling function takes a stub, so the logic can be run for free: `call=` and `same_event=` and `passage_check=` on `extract_events_for_articles`; `call_agent=` and `same_event=` and `passage_check=` on `reconcile_events_for_topic`; `same_event=` on `decide_duplicates_for_bundle`; `call_agent=` and `jev_link=` on `judge_event_links_for_topic`. The window judge has no stub parameter. A stub does not stop the database writes: a stubbed decider that answers 0.0 would record 376,922 "distinct" decisions, so do not run a stubbed judge against the live period.

### C2. Pure functions, free to run on rows read once

- Pair counts: `near_duplicate_pairs(rows)`, `_candidate_pairs(rows, generic)`, `pair_is_candidate`, `pair_generic_words`.
- Links: `inherit_links`, `links_to_decide`, `resolve_links`, `row_has_link`, `row_link_strength`, `_is_active_link`, `audit_merged_links`.
- Evidence lists: `events_for_scenario`, `unchecked_events_for_scenario`, `source_checked`, `whats_changed_events`, `development_ids`, `folded_reports`.
- Extraction: `_plain_batches`, `_batch_key`, `_extractor_payload`, `_event_row`, `ground_event`, `_call_with_split` with a stub.
- Read-only against the database: `audit_duplicate_decisions`, `audit_merged_links_for_bundle`, `audit_link_registry`.

### C3. What a read-only script can tell the owner before any spend

One read of `extracted_events` for the period, plus the scenarios from each topic's assessment, gives all of the following with no model call.

Cost of each paid stage, per topic:

1. Extractor batches: window articles divided by 8 (`list_window_articles` count).
2. Open duplicate pairs: `audit_duplicate_decisions`, grouped by topic. Each open pair is one Jev call unless cached. Run it twice, once on all included rows and once on rows where `row_has_link` is true, to show what B3 costs.
3. Opus link items: for each row, `len(links_to_decide(row["scenario_relevance"], proposals, text_hash=event_text_hash(row), scored_only=True))`, and again with `scored_only=False`. The Jev proposals can be rebuilt from the stored `retrieval.link_screen.scenarios` when its `text_hash` equals the row's current hash (confirms or counters at 0.6 or more; counters from 0.3 to 0.6). Divide by 40 for the number of Opus calls. Count separately the items sent only because of `inherited_from` (B7).
4. Opus window rows: included rows of the topic with no valid `retrieval.window_judge` marker, with and without `row_has_link`. Divide by 15.

What the brief would print, per topic and scenario:

5. `events_for_scenario(rows, scenario)`: the confirming and countering counts as the evidence lists get them today. `unchecked_events_for_scenario` for the "reported, not checked" lists. (The pack builder may cut further; I did not read it.)
6. Included rows with no active link and no scored candidate. These are in the 17,763, can print nowhere but What's Changed, and still feed the pair rule.

What a reader could plausibly need, per topic and scenario and direction. The code has no such number apart from `_DECK_CAP = 14` for the whole brief, so the script should show how fast the list shrinks under each plain rule and let the owner pick:

7. Distinct developments rather than rows: group with `development_ids(rows)`.
8. Rows with two or more `source_urls` (reported by more than one article).
9. Rows with a figure (`magnitude_value` not null).
10. The spread of `p` on active links: how many at 0.6-0.7, 0.7-0.8, 0.8-0.9, 0.9 and over. Leave out links whose `p` is exactly 0.5 with `inherited_from` set (B9).
11. Rows per actor, to show how many rows the ten most frequent actors account for.
12. Rows per week of the window.
13. The top 10 per scenario and direction under the existing order (`whats_changed_rank`: active links, then a figure, then confidence), printed as lines with `_wc_line`, so the owner can read whether ten is enough.

Two size checks belong in the same script, because they explain later stages: the byte size of `payload->'duplicate_review'` and of the whole payload (B14), and the number of entries in `duplicate_review`.
