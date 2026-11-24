# Review 2: the writing stages of the quarterly brief build

Scope: `app/services/wiley_bundle_supervisor.py` (`run_pipeline` lines 2928 to 3621 and its helpers), `app/services/wiley_humanizer.py` (all 625 lines), and the `wiley_*` agent files under `data/auspex/agents/`. All paths below are under `/home/orochford/tenants/wileytest.aunoo.ai`. "sup" means `app/services/wiley_bundle_supervisor.py`, "hum" means `app/services/wiley_humanizer.py`.

I read every function named in the brief in full. I followed calls into other files only far enough to see what they return, write and cost. I ran nothing against the application or the database, so every size or data-shape claim that needs a measurement is marked SUSPECT with the query or dry run that would settle it.

What I did not read: the body of `review_and_repair` past its first 70 lines (`wiley_narrative_review.py:2325`), `narrative_preflight_blocking`, `scenario_row`, `_assessment_context`'s helpers, and `build_snapshot` past line 1150.

## The three findings that matter most before the next paid run

1. **A writer call that fails is not caught at its own stage.** A per-topic writer or the expert commentary writer that returns nothing is skipped silently. The build then pays for every later writer and for the narrative review (the stage that cost $20.81), and only stops at the publication freeze. Defects B1 and B2.
2. **The reviewer's input has no size check and is about 1,039,000 characters.** That is roughly 260,000 to 300,000 tokens to `claude-opus-5`. The repo does not record that model's context limit, but a code comment says a 164,885-token reviewer input was refused on the pilot. If the call is refused, the build ends as "reviewer did not run" after everything else is paid. Defect B3.
3. **The letter's event check compares against 60 of about 29,000 events**, and the fallback at the end can put back a letter that none of the grounding checks or the narrative review touched. Defects B4 and B5.

---

## A. Walkthrough, in execution order

### Agents used in this scope (from the agent files' front matter)

| Agent | Model | max_tokens | temperature in file | Prompt size |
|---|---|---|---|---|
| `wiley_supervisor_agent` (planner) | `bedrock-kimi-k2-5` | 4000 | 1.0 | 3.5 KB |
| `wiley_briefing_agent` | `claude-sonnet-5-5` | 6000 | 1.0 | 12 KB |
| `wiley_recs_agent` | `claude-sonnet-5-5` | 6000 | 1.0 | 12 KB |
| `wiley_next_steps_agent` | `claude-sonnet-5-5` | 4000 | 1.0 | 9 KB |
| `wiley_display_agent` | `claude-sonnet-5-5` | 3000 | 0.2 | 3 KB |
| `wiley_cross_topic_agent` | `claude-sonnet-5-5` | 8000 | 1.0 | 12 KB |
| `wiley_exec_summary_agent` | `claude-sonnet-5-5` | 5000 | 0.3 | 24 KB |
| `wiley_expert_commentary_agent` | `claude-sonnet-5-5` | 2000 | 0.3 | 8 KB |
| `wiley_reviewer_agent` | `claude-opus-5` | 12000 | 0.2 | 12 KB |
| `wiley_narrative_judge_agent` (called by the narrative review) | `claude-opus-5` | 16000 | 0 | 17 KB |
| `wiley_repair_agent` (called by the narrative review) | `claude-sonnet-5-5` | 8000 | 0.2 | 9 KB |

Notes on these settings:

- `app/config/litellm_config.yaml` drops `temperature` and `reasoning_effort` for `claude-sonnet-5-5` and `claude-opus-5`. The temperatures in the table and the reviewer's `reasoning_effort="high"` (sup:3539) therefore have no effect.
- Neither `claude-sonnet-5-5` nor `claude-opus-5` has a fallback model in the yaml. `claude-sonnet-4-5` falls back to `bedrock-claude-haiku` then `nova-pro`.
- The humanizer, the verdict scrub, the three grounding checks, the golden gate and the severity rewrite do not use an agent file. They call `claude-sonnet-4-5` directly (`HUMANIZE_MODEL=claude-sonnet-4-5` in `.env`; `default_model("standard")` is `claude-sonnet-4-5` in `app/model_tiers.py:33`).
- Prices in `app/services/llm_usage_logger.py:78-80`: `claude-sonnet-5-5` $2.20 in / $11 out per million tokens; `claude-opus-5` $5 / $25.

### A0. `_call_agent` (sup:243) — used by every agent call below

- Builds one system message (the agent file's body) and one user message (`json.dumps(payload)`), calls `model.agenerate_response`, and parses the reply as JSON.
- No check on the input size, no token count, no check that the reply was cut at `max_tokens`.
- Returns `{}` when the agent is missing, when the model call raises, or when the reply is not JSON twice.
- On a JSON parse failure it makes **one more paid call** (sup:304-322) that sends the full input again plus the first 4,000 characters of the bad reply.
- Returns whatever `json.loads` gives. A JSON list, string or number comes back as is (sup:296, 320). Nothing checks the type.
- The model layer (`app/ai_models.py:1054`) does not raise for most failures. It returns a sentence that starts with "⚠️" (circuit open :1099, rate limit :1204, connection :1240, context window exceeded :1265, bad request :1278, service unavailable :1300, unknown :1328). `_call_agent` turns that into a parse failure, then a retry, then `{}`. Authentication and budget errors raise `PipelineError`, which `_call_agent` also swallows into `{}` (sup:280).
- Never stops the build by itself.

### A1. Planner stage (sup:2928-2950)

- `_bundle_fully_locked` (sup:179): pure. True when all five bundle keys are locked on the synthesis row and all three topic keys are locked on every assessment. If true and both caches exist, the planner and all writers are skipped.
- `_supervisor_payload` (sup:479): pure. Reads each assessment's `summary` and `scenario_verdicts[].synthesis`. Sends the prior review's `status` and its full `reviewer_findings` list.
- `_call_agent("wiley_supervisor_agent")`: 1 call (2 on a parse failure). `{}` on failure, which reads as "no stages".
- Writes nothing.
- Raises: `AttributeError` if `summary` or a verdict's `synthesis` is a string (sup:486, 489); `AttributeError` at sup:2950 if the planner's reply is a JSON list.

### A2. Stale-prose forcing (sup:2955-2961)

- `_stale_prose_targets` (sup:1311): pure. Compares the version stamp on each saved section with the current assessment version (`actx["topic_versions"]`, `actx["bundle_version"]`). Adds topics whose scenario text is stale (`stale_synthesis`) or was left out by the recommendations writer (`writer_omissions`, sup:3838). Skips sections locked as a whole.
- `_force_stages` (sup:1344), `_plan_targets` (sup:2006), `_stage_in_plan` (sup:2023), `_plan_stage_name` (sup:2017): pure. They add the stale stages and topics to the plan.
- No model call, no write, no raise on normal input.
- Consequence to know: the bundle version is a hash of all topic versions (`wiley_publication.py:584`). One scenario's assessment changing, or going stale, on one topic forces that topic's three writers plus the cross-topic writer, the letter and the expert commentary.

### A3. Per-topic briefing (sup:2974-2988)

- `_run_briefings` (sup:1915): for each topic the plan targets, or each topic with no saved briefing, one `wiley_briefing_agent` call. At most 6 calls, one after another.
- `_topic_data_payload` (sup:1611): pure apart from one cached read of the organisation profile. Per scenario: the full verified assessment (`writer_assessment`), up to 80 judged events newest first (`_SCENARIO_EVENTS_CAP`, sup:2650), counts, baseline text. Per topic: the 40 newest events, five theme labels. Measured 110,000 to 168,000 characters.
- `_save_topic_stage` (sup:1219) for each non-empty reply: `_with_topic_locks` puts locked text back, `_persist_topic_briefing` (sup:3749) writes `forecast_assessments.summary -> topic_briefing` through `_persist_summary_key` (`forecast_narrative.py:1096`, a read-modify-write of the whole `summary` object), then `_mark_topic` writes `summary -> assessment_versions`.
- `ensure_tension_displays` (sup:3678): for every topic (not only the ones just written) finds tensions whose slide sentence fails `display_ok` (sup:3655, pure). One `wiley_display_agent` call for all of them, a second call for the ones that still fail. Each accepted sentence rewrites `summary -> topic_briefing`. Wrapped in `try/except` (sup:2983): a failure is a log line.
- **Saved at:** right after each topic's reply (sup:2982). Text is on disk before the next stage starts.
- Stops the build: never by design. An empty reply is skipped by `if payload:` (sup:2981). Crashes only on a reply of the wrong shape (see B9).

### A4. Per-topic recommendations (sup:2990-2999)

- `_run_recommendations` (sup:1940): same selection rule, one `wiley_recs_agent` call per topic, at most 6.
- `_persist_recommendations` (sup:3766) writes `summary -> strategic_recommendations` when the reply has a non-empty list. For each `scenario_imperatives` entry whose `scenario` matches a scenario name exactly, it writes `forecast_scenario_verdicts.synthesis` (`_persist_scenario_synthesis`, `forecast_narrative.py:1054`). For every active scenario the reply did **not** cover, it overwrites `synthesis` with an empty record stamped with the current version (sup:3822-3834).
- **Saved at:** per topic, sup:2997.
- Stops the build: `AttributeError` if the reply is a list, or if an entry of `scenario_imperatives` is a string (sup:3775, 3794).

### A5. Per-topic next steps (sup:3001-3010)

- `_run_next_steps` (sup:1960): one `wiley_next_steps_agent` call per topic, at most 6.
- `_persist_next_steps` (sup:3857) writes `summary -> next_steps` when the list is non-empty.
- **Saved at:** per topic, sup:3008.

### A6. Re-read of the synthesis row (sup:3018-3020)

- Reads `forecast_bundle_synthesis` again for `locked_keys` and `payload`. `get_forecast_bundle_synthesis` (`database_query_facade.py:9690`) returns `{}` on any database error, so a failed read keeps the copy from sup:2770. That copy is also `{}` if the first read failed.

### A7. Cross-topic writer (sup:3022-3096)

- Runs when the plan lists `cross_topic`, or when no overview is saved.
- `_cross_topic_payload` (sup:2029): pure. Calls `_topic_data_payload` for every topic and keeps, per scenario, a compact assessment (`_brief_assessment`, sup:1021), 8 events split by direction (`_cap_by_direction`), and per topic 20 events and the briefing headline and lede. Measured 552,000 characters.
- `_call_agent("wiley_cross_topic_agent")`: 1 call. `_cross_reply_complete` (sup:1302) checks that all three keys are present. Up to 2 more full calls with a `structure_defects` note. So 1 to 3 calls, each up to 6 with JSON retries.
- **Stops the build** with `BundleRequiresReviewError` when a key is still missing after three attempts (sup:3060).
- `_apply_locks_after_call` restores locked parts.
- `ground_check_figures(overview, sources, check_subjects=True)` (hum:218): the payload is built a second time as the source text. One `claude-sonnet-4-5` call whenever the overview has any figure. Wrapped in `try/except`.
- **Not saved here.** The result stays in memory until sup:3407.

### A8. Executive letter (sup:3098-3182)

- Runs when the plan lists `exec_summary`, or when no letter is saved. No lock check before the call.
- `_compute_calibration` (sup:2074): pure when the events and coverage are passed in, which the build does.
- `_exec_summary_payload` (sup:2186): pure apart from one read of the previous period's synthesis row for its letter (cut to 8,000 characters). Carries a compact assessment for all 29 scenarios, calibration rows, three tail-risk cards. Measured 570,000 characters.
- `_call_agent("wiley_exec_summary_agent")`: 1 call, then up to 2 retries while `_letter_defects` (sup:2408; five section names, 400 words, banned severity words) reports a problem. If only banned words remain, `_rewrite_severity_sentences` (sup:2500) makes 1 `claude-sonnet-4-5` call.
- **Stops the build** with a bare `RuntimeError` when defects remain (sup:3172).
- **Not saved here.**

### A9. Expert commentary (sup:3184-3205)

- Runs when the key is not locked and either the plan lists it or none is saved. Also forced by A2 when the bundle version changed.
- `_expert_commentary_payload` (sup:2129): pure. 25 newest events per topic, up to three theme labels per topic, a compact assessment for all 29 scenarios. Measured 517,000 characters.
- 1 `wiley_expert_commentary_agent` call. An empty reply keeps the old text (sup:3201) and raises nothing.
- **Not saved here.**

### A10. Assemble and stamp (sup:3207-3237)

- Builds `bundle_payload` from the row copy read at sup:3018 plus the new sections, and stamps each regenerated stage with `actx["bundle_version"]` (`_stamp_bundle`, sup:1239). In memory only.
- `pre_rewrite_letter` (sup:3235) is the letter as it stands here, before any humanizing or grounding.

### A11. Humanizer and the letter's checks (sup:3239-3400)

All of these run on `claude-sonnet-4-5`, all are wrapped so that a failure is a log line, and all run before the save.

| Step | Function | When | Calls |
|---|---|---|---|
| Humanize | `humanize_bundle_payload` (hum:564) → `humanize_text` (hum:513) | Every build, on every unlocked field, written this run or not. A field is rewritten when the detector finds more than 3 tells. | 0 to about 11 (letter, overview, commentary, up to 5 theme bodies, 3 framework bodies) |
| Verdict scrub, letter | `strip_forecast_verdicts` (hum:44) | Every build when the regex matches | 0 or 1 |
| Event check | `ground_check_exec_summary` (hum:87) | Letter written this run | 1 |
| Figure check | `ground_check_figures` (hum:218) | Letter written this run and a figure has no source | 0 or 1 |
| Name check | `ground_check_entities` (hum:412) | Letter written this run and a name has no source | 0 or 1 |
| Golden gate | `_golden_gate` (sup:2546) | Letter written this run | 1 |
| Golden retry | `_call_agent("wiley_exec_summary_agent")` + scrub + figure + name + `_golden_gate` | Gate failed with a critique | 1 writer call + up to 4 |
| Verdict scrub, commentary | `strip_forecast_verdicts` | Every build when the regex matches | 0 or 1 |

- The golden gate **fails open** (sup:2619): any error is a pass. Its verdict never stops the build; the score is stored in `payload.golden_gate`.

### A12. Save (sup:3402-3414)

- `_save_synthesis` (sup:1854): one `INSERT ... ON CONFLICT DO UPDATE` on `forecast_bundle_synthesis`. It writes `payload` as "this build's keys, plus the row's current values for the keys in `_EXTERNAL_SECTIONS`" (sup:1834: `coverage`, `extraction_coverage`, `lock_fingerprint`, `lock_fingerprint_by_key`, `evidence_run`, `duplicate_review`, `whats_changed`, `precedence_review`, `scenario_assessments`, `publication_snapshot`, `release_approval`). It also replaces `topics` with this build's topic list.
- **This is the first point at which the overview, the themes, the framework, the letter and the commentary are on disk.**
- **Stops the build** with `BundleRequiresReviewError` when the statement fails (sup:3411).

### A13. Narrative review (sup:3416-3468)

- Runs when any writer stage is named in the plan, or a cache was empty, or the humanizer changed a field (sup:3429). Skipped when `WILEY_SKIP_NARRATIVE_REVIEW=1`.
- `review_and_repair(cadence, period_label, max_rounds=2, actx=actx)` covers the whole saved brief, not only what this run wrote. Its cost is the other reviewer's scope.
- Afterwards the build re-reads the row and reloads `items` from the database (`_load_items_for_period`, sup:3886).
- Never stops the build. A "blocked" verdict or an exception becomes `narrative_errors`, which force the final verdict to `revision_requested`.

### A14. Letter fix and second save (sup:3470-3487)

- `_fix_letter_and_save` (sup:1878): re-quotes titles that hold a banned word. If the letter then fails `_letter_defects` and `pre_rewrite_letter` passes, it **replaces the letter with `pre_rewrite_letter`** and saves.
- **Stops the build** when the save fails.

### A15. Claim gates (sup:3489-3499)

- `narrative_gate_findings` (sup:1790): no model. **Stops the build** on any finding.

### A16. Publication freeze (sup:3501-3525)

- `_assessment_context` is read again, then `freeze_publication` (sup:1435) writes `payload.publication_snapshot`.
- **Stops the build** (`PublicationError`) when: the evidence fingerprint differs from the one the input gates passed; a topic has no tail-risk scenarios (sup:1474); any unlocked section's version stamp differs from the current version (`prose_version_problems`, `wiley_publication.py:636`); a cited evidence id cannot be resolved; freshness was not checked.

### A17. Reviewer (sup:3527-3599)

- `_reviewer_payload` (sup:2653): per topic the full writer payload with each scenario cut to 25 events and a compact assessment (`_reviewer_topic_data`, sup:2630), plus the three saved sections; the bundle prose; `eos_per_topic` in full; up to 400 events (`events_for_prose`). Measured 1,039,000 characters.
- 1 `wiley_reviewer_agent` call (2 on a parse failure). Always runs, even when the verdict is already decided.
- `_sanitize_review_findings` (sup:380): pure. Demotes every `exec_summary` error (unless the verdict regex matches the letter) and every `cross_cutting_themes` error to a warning, and keeps one finding per (artefact, severity).
- No reply, or a reply without a `findings` list, becomes one error finding "reviewer did not run".
- **Stored at** sup:3581: `forecast_bundle_review.reviewer_findings` and `reviewer_model`. `clear_release_approval` then sets the status to `revision_requested` or `awaiting_approval` (`review_status_for`, sup:234). The verdict itself is not stored as a column; it is carried in the final yielded event.
- The function ends by yielding `stage: complete` with the verdict (sup:3602-3621).

### Where text is on disk, and what a crash loses

| Process dies... | Already saved | Lost (paid for and gone) |
|---|---|---|
| During A3 to A5 | Every topic section already replied to | The call in flight |
| Between sup:3030 and sup:3407 (A7 to A11) | All topic sections | Cross-topic (1 to 3 calls), the letter (1 to 4 calls), the commentary, every humanizer and grounding rewrite, the golden gate |
| During A13 | The first save | Unknown: depends on when `review_and_repair` saves its repairs (not read) |
| After A14, before A17 | All prose | Nothing written; the review row still holds the previous findings and the status the caller set (`under_review`) |
| After sup:3581 | Everything | Nothing |

Exceptions that land in the "between sup:3030 and sup:3407" row: the `RuntimeError` for an incomplete letter (sup:3172), any wrong-shape reply (B9), a malformed lock path in `_split_path` (sup:90-91), and a service restart.

### `regenerate_single_stage` (sup:3932) and `_regenerate_stage_body` (sup:4043)

- For a Wiley cadence it first runs the input gates and the link audit, and raises before any model call if either finds a problem.
- It clears the release approval, then runs one stage: for `briefing`, `recommendations` or `next_steps`, one writer call per topic, or one call when `topic` is given. Each reply is saved at once with `_save_topic_stage`. An empty reply raises before any write (sup:4111).
- `cross_topic`: one call, no retry for missing keys, no figure check, no humanizer; saves.
- `exec_summary`: up to three calls, then humanize, verdict scrub and event check; saves. No figure check, no name check, no golden gate.
- `expert_commentary`: one call, humanize, scrub; saves.
- After the stage it runs `review_and_repair` on **the whole brief** (sup:3986) unless `WILEY_SKIP_NARRATIVE_REVIEW=1`, then the claim gates, and records the result on the review row. It does not call the reviewer agent.

---

## B. Defects and risks, most severe first

### B1. A failed per-topic writer call is silent, and the build pays for everything after it — VERIFIED

- Where: sup:2980-2982, 2995-2997, 3006-3008 (`if payload:`), with `_call_agent` returning `{}` (sup:282, 325).
- Trigger: any of the up to 18 topic writer calls fails, is cut at `max_tokens` so that the JSON does not parse twice, or returns a sentence from the model layer (rate limit, circuit open).
- What happens: nothing is saved for that topic and nothing is raised. If the topic had older text, its stamp stays old, and `prose_version_problems` stops the build at the freeze (sup:3516), after the cross-topic writer, the letter, the commentary, the humanizer and the narrative review have all been paid. If the topic had no text at all, nothing in this file notices: `prose_version_problems` skips an empty section (`wiley_publication.py:648`), and the cross-topic and letter payloads are built with an empty headline and lede (sup:2051-2052 in `_cross_topic_payload`, sup:2235 in `_exec_summary_payload`).
- The single-stage path already does this right: it raises on an empty reply (sup:4111).
- Fix: after each topic stage, raise `BundleRequiresReviewError` naming the topics whose reply was empty or not saved.

### B2. A failed expert-commentary call is silent in the same way — VERIFIED

- Where: sup:3199-3201.
- Trigger: the commentary call returns `{}` or no `commentary` key. The agent has `max_tokens: 2000`, the smallest of the writers, on a 517,000-character input.
- What happens: with older commentary on file, the old text is kept with its old stamp and the freeze refuses the bundle after the narrative review has been paid. With none on file, the brief is published without a commentary and nothing reports it.

### B3. The reviewer's input is not bounded as a whole and is never checked against the model's limit — code path VERIFIED, refusal SUSPECT

- Where: `_reviewer_payload` sup:2653-2714; the call at sup:3538; no size check in `_call_agent` (sup:243).
- Size: 1,039,000 characters measured. At 3.5 to 4 characters per token that is 260,000 to 300,000 tokens, plus the 12 KB prompt and 12,000 output tokens.
- Limit: not recorded anywhere in the repo for `claude-opus-5`. The comment at sup:2695-2697 says a reviewer input of 164,885 tokens was refused on the pilot, which points to a limit near 200,000. The 1,000,000 limit quoted for the repair failure belongs to `claude-sonnet-5-5`, a different model.
- What happens if refused: the model layer returns a "⚠️ Content exceeds maximum length" sentence (`ai_models.py:1265`; `claude-opus-5` has no fallback). `_call_agent` fails to parse it, sends the same input again, and returns `{}`. The build ends with "reviewer did not run", verdict `revision_requested`, after every other stage has been paid.
- What is unbounded inside the payload: `eos_per_topic` in full (sup:2707); each scenario's compact assessment, whose `what_changed`, `implications_for_wiley`, `triggers`, `open_findings`, `limits` and `cite_ids` lists have no cap (sup:1021-1029); the organisation profile and the metric definitions repeated once per topic (sup:1719-1720).
- If the call is accepted, it costs about $1.30 to $1.50 of input each time, and it runs on every build.
- Free check: build the payload in a dry run and count tokens (section C).

### B4. The letter's event check compares against 60 of about 29,000 events — VERIFIED

- Where: hum:104 (`events[:60]`), called from sup:3286-3288 with `list_extracted_events(cadence, period_label)`.
- That reader returns every row for the period across all six topics, including excluded, held and merged rows (`include_excluded` defaults to True, `database_query_facade.py:10269`), ordered by `event_date DESC`. The first 60 are the newest or future-dated 60.
- What happens: the editing model is told these 60 are "the only verified real-world events for this period" and to remove or soften any specific claim not among them. A letter about a whole quarter loses true, sourced events. The result is accepted if it keeps half the length (hum:139).
- Knock-on: fewer named events lowers the golden gate score, which triggers the golden retry (one more full letter call); and a shortened letter can fall under 400 words, which triggers B5.
- The same reader returns `[]` on a database error, in which case the check is skipped silently (hum:99).
- Fix: pass the events the letter's own payload carried, or use `events_for_prose` as the reviewer does.

### B5. The end-of-build fallback restores a letter that no grounding check and no review has touched — VERIFIED

- Where: `pre_rewrite_letter` captured at sup:3235; used at sup:1889-1892 via sup:3478.
- Trigger: after the humanizer, the scrubs, the golden retry and the narrative review's repairs, the letter fails `_letter_defects` (under 400 words, a section label reworded, a banned word introduced). The comments record this happening (420 words in, 387 out).
- What happens: the saved letter is replaced with the letter as first written. Unsourced figures and names that the checks removed are back, the narrative review's repairs to the letter are discarded, and the narrative review is not run again. Only the deterministic claim gates and the reviewer read the restored letter, and `_sanitize_review_findings` demotes every reviewer error on the letter to a warning (sup:436-444).
- Related: the golden retry letter (sup:3362-3380) is never put through `_letter_defects`, the humanizer or the event check before it replaces the gated letter. A retry letter with a missing section is caught only by this fallback.

### B6. Everything from the cross-topic writer to the first save lives in memory — VERIFIED

- Where: sup:3030 to sup:3407.
- Trigger: the `RuntimeError` at sup:3172 (letter still incomplete after retries), any crash from a wrong-shape reply, or a restart of the service.
- What happens: the cross-topic text (1 to 3 calls on 552,000 characters), the letter drafts, the commentary and all rewrites are lost. The next build pays for them again if they are stale or uncached.
- Fix: save after each bundle-level writer, as the topic writers do.

### B7. A stage named in the plan triggers the full narrative review even when it wrote nothing — VERIFIED

- Where: sup:3429-3430.
- Trigger: the planner lists `briefing`, `recommendations` or `next_steps` while every topic is cached, so `_run_*` returns `{}`; or it lists `exec_summary` or `cross_topic` for a locked key.
- What happens: `wrote_narrative` is true and `review_and_repair` runs over the whole brief with up to two repair rounds. That is the $20.81 stage.
- The planner is `bedrock-kimi-k2-5`. Its prompt tells it to re-include stages the previous reviewer flagged (rule 6 in `wiley_supervisor_agent.md`), and it is sent the previous findings list (sup:507). After a build that ended in `revision_requested` for any reason, including "reviewer did not run", the next build's writer stages are chosen by that model from free text.
- Fix: decide `wrote_narrative` from what was actually saved this run, and compute the plan in code from the cache flags and the stamps.

### B8. The humanizer and the verdict scrub rewrite text that an earlier run already reviewed, on every build — VERIFIED

- Where: sup:3246-3248 (`humanize_bundle_payload` on the whole payload, cached fields included); sup:3270-3279 and 3391-3398 (verdict scrub outside the `exec_regenerated` branch).
- Trigger: a cached, unlocked field with more than 3 detected tells, for example one the narrative repair reworded; or a cached letter or commentary that matches `_VERDICT_RE`.
- What happens: a humanizer rewrite sets `humanized_changed`, which triggers the full narrative review again (B7). A verdict-scrub rewrite does **not** set it, so on a build where no writer ran, a whole-letter rewrite is saved with no narrative review.
- Also: the overview's figure check (sup:3087) runs before the humanizer rewrites the overview (sup:3248), so the checked text is not the saved text.

### B9. Replies and stored JSON are used without a type check in several places — code VERIFIED, triggering data SUSPECT

Each of these is an uncaught `AttributeError` or `TypeError` that kills the build at that line.

- sup:486, 489 `_supervisor_payload`: `summary.get(...)` and `(v.get("synthesis") or {}).get(...)`. This is the function that crashed. It still has no type check; `_as_dict` (sup:55) exists and is not used here. Today's protection is the reader's three-pass decode of `summary` (`database_query_facade.py:8623`). `synthesis` is not decoded by the reader at all, and `top_articles` is decoded once only (:8645).
- `(v.get("top_articles") or {}).get("deck_info")` with no type check: `scenario_names` (`wiley_publication.py:565`), `_bundle_titles` (sup:2476), `_persist_recommendations` (sup:3788). `writer_omissions` (sup:3851) and `stale_synthesis` do check the type, so the guarding is inconsistent.
- sup:2950: `plan.get("plan")` when the planner returns a JSON list.
- sup:3052: `cross_topic[k] = retry[k]` when the first cross-topic reply was a list.
- sup:3126: `(exec_summary or {}).get("letter")` when the letter reply is a non-empty list.
- sup:1228 → 3752-3761: a briefing reply of any non-empty shape is saved and stamped as current. A list, or a dict with no `tensions`, becomes the cached briefing; the next line that reads `briefing.get("headline")` (sup:2051) crashes on a list. No required-key check exists for any topic writer's reply.
- sup:3775, 3794: `payload.get` on a list reply; `entry.get` on a string entry.
- sup:2245-2251 `_exec_summary_payload`: `topic_recs[0]` and `topic_next[0]` assume a list; a dict stored under `strategic_recommendations` raises `KeyError`.
- sup:419-420 `_sanitize_review_findings`: `.strip()` and `.lower()` on `artefact_key` and `severity` assume strings. A crash here is at the last step, after all spend.
- Free check for the stored data: `SELECT jsonb_typeof(summary) FROM forecast_assessments` for the six rows, and `SELECT jsonb_typeof(top_articles), jsonb_typeof(synthesis), count(*) FROM forecast_scenario_verdicts WHERE assessment_id IN (...) GROUP BY 1,2`.

### B10. A model-layer error sentence can be saved as prose — VERIFIED

- Where: `humanize_text` hum:549-555 and `strip_forecast_verdicts` hum:65-73 accept any non-empty reply as the rewrite. Neither has the half-length guard the three grounding checks have (hum:139, 294, 474).
- Trigger: rate limit, open circuit breaker (5 consecutive failures, `app/utils/circuit_breaker.py:58`) or a service error on `claude-sonnet-4-5` during the humanizer pass. The model layer returns a "⚠️ ..." sentence instead of raising.
- What happens: the sentence replaces the strategic overview, the commentary, a theme body or a framework body, and is saved at sup:3407. For the letter, B5's fallback happens to catch it. For the other fields nothing in this file does.
- Fix: reject a rewrite that starts with "⚠️" or is under half the original length.

### B11. The figure and name checks use all 29,000 event rows as a source, on the event loop — code VERIFIED, timing SUSPECT

- Where: sup:3316 `sources.append(json.dumps(named, default=str))`; `_figure_ledger` hum:203; the haystack at hum:429.
- `named` is every event row for the period in full (sup:3286). Serialised it is likely tens of megabytes.
- Two effects. First, almost any number or organisation name appears somewhere in 29,000 rows from 8,000 articles, including held and excluded rows, so both checks pass nearly everything. Second, the regex scan and the lowercase copy run synchronously inside an async function, up to four times with the golden retry (sup:3317, 3334, 3371, 3373). That blocks every other request on the site while it runs.
- The same applies to `_reviewer_payload` → `events_for_prose` (sup:2700): one substring search per event against about 1 MB of text. There the "prose" passed in includes each topic's data block (sup:2699), which names the events' own actors, so "events the prose mentions" is close to "all events" and the 400 cap does the real selection.

### B12. Writers are called for locked sections and the reply is thrown away — VERIFIED

- Where: sup:3026 and 3101 (no lock check before the cross-topic and letter calls; the commentary at sup:3192 does check); `_run_briefings`, `_run_recommendations`, `_run_next_steps` (sup:1915-1977) do not look at `summary_locked_keys`.
- Trigger: the planner names a stage, or targets a topic, whose section is locked as a whole.
- What happens: the call is paid (552,000 or 570,000 characters for the bundle writers), then `_apply_locks_after_call` or `_with_topic_locks` puts the old text back. For the letter it is worse: `_letter_defects` is applied to the discarded new letter and can raise `RuntimeError` (sup:3172) although the locked letter is what would have been kept.

### B13. The reviewer is paid when the verdict is already decided — VERIFIED

- Where: sup:3538, against sup:3554 and 3591-3593.
- Trigger: `narrative_errors` is non-empty, or the frozen bundle state is `blocked`. Both are known before the call and both force `revision_requested`.
- What happens: one `claude-opus-5` call on about 1,039,000 characters whose result cannot change the outcome.

### B14. Checks that need only the build's inputs run after the writers — VERIFIED

- Where: `freeze_publication` sup:1474-1478 (every topic must have tail-risk scenarios in `eos_per_topic`) and sup:1462 (evidence fingerprint unchanged since the gates).
- The tail-risk check uses data the caller loaded before `run_pipeline` started (`wiley_delivery_service.py:351`). A topic with none, or a topic-name mismatch between the display name and the key, stops the build after all writers and the narrative review. I did not check whether the caller validates this earlier.
- The period lock is held only around `_prepare_assessments` (sup:2839-2844). Any other runner that changes an event row while the writers and the narrative review run makes the fingerprint differ, and the build stops at the freeze after all spend. `WILEY_EVIDENCE_MONITOR_ENABLED=0` in `.env` removes the scheduled runner; the CLI scripts and the editor remain.

### B15. A JSON parse failure repeats the full paid call, and a truncated reply is not recognised — VERIFIED

- Where: sup:297-325.
- The retry sends the whole input again. For the cross-topic writer, the letter and the reviewer that is 140,000 to 300,000 tokens a second time. Combined with the stage-level retries the cross-topic writer can make 6 full calls and the letter 6 plus the golden retry's 2.
- `_call_agent` does not look at `finish_reason`. A reply cut at `max_tokens` is treated as bad JSON, and the retry runs with the same `max_tokens`, so it is cut again. `claude-sonnet-5-5` has `thinking: between_tools` in the yaml; whether thinking tokens count against `max_tokens` here I could not tell from the code (SUSPECT). Check the logs for "JSON parse failed" on `wiley_recs_agent` (five scenarios with signals and ids in 6,000 tokens) and `wiley_expert_commentary_agent` (2,000).

### B16. The compact assessment sent to the bundle-level writers is not bounded — code VERIFIED, cause of the measured sizes SUSPECT

- Where: `_brief_assessment` sup:1021-1029, used at sup:2055, 2169, 2233, 2641.
- The three bundle-level payloads measure 517,000 to 570,000 characters for 29 scenarios, about 18,000 characters a scenario. Events are capped (8, 20, 25, 40, 80 depending on the list). The lists inside the assessment are not: `what_changed`, `implications_for_wiley`, `triggers`, `open_findings`, `limits`, `cite_ids`.
- At 140,000 to 165,000 tokens these inputs fit a 1,000,000 limit. They would not fit a 200,000 limit once the prompt and the output are added, so the margin depends on which limit `claude-sonnet-5-5` has on this account. Each call costs about $0.30 to $0.40 of input.
- Free check: the dry run in section C prints the size of each key.

### B17. Writes that report success when nothing was written — VERIFIED

- `_persist_summary_key` (`forecast_narrative.py:1110, 1132-1135`): returns normally when the row is not found, and swallows a failed `commit`. `_persist_topic_briefing` and `_persist_next_steps` then return True and the section is stamped. `_persist_scenario_synthesis` (:1067-1070) swallows a failed commit the same way.
- Effect: the build continues on its in-memory copy, but the narrative review and the reload at sup:3458 read the database, so they review and publish the older text.
- `_persist_summary_key` is also a read-modify-write of the whole `summary` object with no row lock. An editor save between the read and the write is lost.

### B18. A failed read of the synthesis row reads as "nothing saved, nothing locked" — code VERIFIED, trigger SUSPECT

- Where: sup:2770 and 3018; `get_forecast_bundle_synthesis` returns `{}` on any exception (`database_query_facade.py:9717`).
- Trigger: a database error on both reads.
- What happens: `cross_cached` and `exec_cached` are false, `locked_keys` is empty, so both bundle writers run and locked, reviewed text is overwritten at the save. `bundle_payload` starts from `{}`, so every non-external key the row held and this build did not rewrite is dropped.
- A smaller version of the same thing: `bundle_payload` is built from the copy read at sup:3018. Any non-external key another job writes to the row between then and sup:3407 (minutes) is overwritten.

### B19. The recommendations writer can keep a topic in a pay-again state — VERIFIED

- Where: sup:3793-3797 (exact name match), sup:3822-3834 (emptying), sup:1323-1324 (forcing).
- Trigger: the writer leaves a scenario out of `scenario_imperatives`, or spells its name differently.
- What happens: that scenario's key signals and imperative are replaced with an empty record. The next build forces the topic through the recommendations stage again, which also puts the stage in the plan and so triggers the narrative review (B7). The snapshot records the gap and the bundle can be at best "qualified" (sup:1421). Nothing retries within the same build.

### B20. One finding per artefact survives the reviewer's clean-up, and severity is matched by exact case — VERIFIED

- Where: sup:470-474 and sup:3560.
- Two different errors on the same artefact collapse into the first one. A finding whose severity is "Error" rather than "error" is counted as neither an error nor a warning, and the verdict then falls back to the reviewer's own summary (sup:3567).

### B21. The single-stage path saves text the full build would refuse — VERIFIED

- `exec_summary`: after three attempts a letter with defects is logged and saved (sup:4194-4197, 4249-4252). The full build raises.
- `cross_topic`: a partial reply is saved; a key returned as an empty string or list replaces the saved text because the test is `is not None` (sup:4156).
- A one-topic regenerate runs the narrative review on the whole brief (sup:3986), so it is not a cheap test unless `WILEY_SKIP_NARRATIVE_REVIEW=1` is set.
- The letter's event check here uses `include_excluded=False` (sup:4231-4232), the full build uses the default True (sup:3286). Both still take only the first 60.

### B22. Smaller items — VERIFIED unless marked

- `_load_items_for_period` (sup:3886) reloads each topic's **latest** assessment after the narrative review. If that is not the assessment the build was started with, the reviewer and the title quoting read a different row from the one the writers wrote. SUSPECT: I did not compare it with `_resolve_items`.
- `_save_synthesis` replaces `topics` with this build's list (sup:3402-3407). A one-topic call to `run_pipeline` on the live period leaves the saved brief with one topic.
- `_plan_targets` (sup:2013): a `targets` value that is a string becomes a set of its characters, so no topic matches and the stage runs nothing.
- `ensure_tension_displays` looks at every topic's tensions, cached ones included, on each build that runs the briefing stage. A sentence that keeps failing `display_ok` is asked for again on every such build (two small calls).
- The cross-topic prompt does not mention `structure_defects` (0 matches in `wiley_cross_topic_agent.md`; the letter prompt documents it at line 251). The retry note is sent as an undocumented key.
- The row size: `payload` is one JSON object holding this build's prose, `duplicate_review` (65 MB per the comment at `wiley_publication.py:1147`), `scenario_assessments`, `whats_changed` and `publication_snapshot`. PostgreSQL's 256 MB limit applies to the whole object. The 11 Nov fix removed the copy of the decider log from the snapshot, not the log from the row. Every `_save_synthesis` and every `get_forecast_bundle_synthesis` (at least 4 in `run_pipeline`, one more for the previous period's letter, more inside the narrative review) moves the whole object. SUSPECT. Free check: `SELECT key, pg_column_size(value) FROM forecast_bundle_synthesis, jsonb_each(payload) WHERE cadence='quarterly' AND period_label='Q4 2026' ORDER BY 2 DESC`.
- No spend cap covers any stage in this scope. `app/services/wiley_run_budget.py` is not imported by the supervisor, the humanizer or `wiley_delivery_service.py`.

---

## C. Small-batch tests

### Free dry runs (no model, no write)

These functions are pure, or read the database only. A script can call them against the live Q4 2026 data.

Inputs, all read-only: `_load_items_for_period("quarterly", "Q4 2026")` (sup:3886); `wiley_input_gates_load` + `writer_inputs` (sup:1750, 1758) for the events and coverage; `_assessment_context(db, cadence, period_label, items)` for `actx` (the comment at sup:4075 says it runs no controller).

| Function | What the dry run tells you |
|---|---|
| `_supervisor_payload` (sup:479) | Whether any `summary` or `synthesis` is still a string (it raises) |
| `_bundle_fully_locked`, `_stale_prose_targets`, `_force_stages` (sup:179, 1311, 1344) | Exactly which stages and topics the next build will be forced to rewrite, before paying |
| `writer_omissions` (sup:3838) | Scenarios the recommendations writer left out |
| `_topic_data_payload` (sup:1611) | Size of each topic writer's input, per key |
| `_cross_topic_payload`, `_expert_commentary_payload`, `_exec_summary_payload` + `_compute_calibration` (sup:2029, 2129, 2186, 2074) | Size per key; whether `_brief_assessment` is what makes them 500,000+ characters |
| `_reviewer_payload` (sup:2653) | Token count against the `claude-opus-5` limit; size per key (`per_topic`, `eos_per_topic`, `named_events`) |
| `_letter_defects`, `_quote_titles_with_banned_words`, `_bundle_titles` (sup:2408, 2422, 2472) on the saved letter | Whether the saved letter passes the gate as it stands |
| `display_ok` (sup:3655) on each saved tension | How many display sentences will be asked for again |
| `prose_version_problems(items, payload, locked_keys, actx["topic_versions"])` (`wiley_publication.py:636`) | Whether the freeze would refuse the brief on version stamps, before any writer runs |
| The tail-risk test from sup:1474 on `eos_per_topic` | Whether the freeze would refuse the brief for a topic with no tail-risk scenarios |
| `narrative_gate_findings` (sup:1790) | The deterministic claim gates on the saved text |
| `_figure_ledger`, `_org_candidates`, `has_forecast_verdict`, `count_tells` (hum:203, 364, 40, 501) on the saved prose | Which fields the humanizer and each grounding check would rewrite, and how long the ledger takes on 29,000 rows |
| `events_for_prose` (`wiley_narrative_review.py:356`) | Which 400 events the reviewer would see |
| `_sanitize_review_findings` (sup:380) on the stored findings | What the clean-up drops or demotes |

Recommended first step: one script that builds all six payload kinds, prints characters and a token count per top-level key, and compares the total with each model's limit. It answers B3 and B16 for nothing.

### Paid tests, smallest first

None of these needs a code change if run from a script that calls the function and prints the reply without saving. Estimated cost is input at the measured sizes plus full output.

| Stage | One-item test with the code as it is | Writes? | About |
|---|---|---|---|
| Planner | `_call_agent("wiley_supervisor_agent", _supervisor_payload(...))` | No | under $0.01 |
| Topic briefing | `_call_agent("wiley_briefing_agent", _topic_data_payload(a, named_events=events[topic], coverage=cov, actx=actx))` for one `a` | No | $0.15 |
| Topic recommendations | Same with `wiley_recs_agent`. Check that every scenario name in the reply matches `scenario_names(a)` exactly | No | $0.15 |
| Topic next steps | Same with `wiley_next_steps_agent` | No | $0.12 |
| Same three, saved | `regenerate_single_stage(cadence=..., period_label=..., stage="briefing", topic="<name>")` with `WILEY_SKIP_NARRATIVE_REVIEW=1` in the environment | **Yes**: overwrites that topic's section, clears the release approval, and records claim-gate findings on the review row | same |
| Tension displays | `ensure_tension_displays(db, items, topics=["<name>"])` | Yes (the briefing) | a few cents |
| Cross-topic | `_call_agent("wiley_cross_topic_agent", _cross_topic_payload(items[:1], ...))` for one topic, then all six | No | $0.10, then $0.45 |
| Expert commentary | `_call_agent("wiley_expert_commentary_agent", _expert_commentary_payload(items[:1], ...))`, then all six | No | $0.10, then $0.35 |
| Letter | `_call_agent("wiley_exec_summary_agent", _exec_summary_payload(...))` once, then `_letter_defects` on the reply | No | $0.45 |
| Humanizer | `humanize_text(saved_field)` on one field | No | $0.02 |
| Verdict scrub | `strip_forecast_verdicts(saved_letter)` | No | $0.02 |
| Event check | `ground_check_exec_summary(saved_letter, named)`; diff the result against the letter to see what B4 removes | No | $0.02 |
| Figure and name checks | `ground_check_figures(saved_letter, sources)`, `ground_check_entities(saved_letter, sources)`; time them | No | $0.02 each |
| Golden gate | `_golden_gate(saved_letter)` | No | $0.02 |
| Reviewer | `_call_agent("wiley_reviewer_agent", _reviewer_payload(period_label, items[:1], {}, {}, {}, cross_topic={}, exec_summary={}, eos_per_topic={topic: eos[topic]}, cadence=..., events_by_topic=..., coverage=..., actx=actx))` for one topic | No | $0.30 |
| Reviewer, full | Only after the dry run shows the token count is under the limit | No | $1.50 |

Notes:

- `items[:1]` works for the three bundle-level payload builders and for `_reviewer_payload` because each takes `items` as a plain argument and reads nothing else per topic.
- `regenerate_single_stage` for `cross_topic`, `exec_summary` or `expert_commentary` has no one-topic form. It always reads all topics and always saves.
- A one-topic run of `run_pipeline` itself is not safe on the live period: it replaces the saved topic list and the bundle-level prose (B22). The smallest change that would allow it is a `dry_run` flag that skips `_save_topic_stage`, both `_save_synthesis` calls, `freeze_publication` and the review-row writes, and stops before `review_and_repair`.
- The narrative review has no one-topic entry point in the code I read (`review_and_repair(cadence, period_label, ...)` takes no topic). Its small-batch test belongs to the reviewer of that file.
