# Review 4: publication snapshot, render, approval, send

Tree: `/home/orochford/tenants/wileytest.aunoo.ai`. Read-only review, 11 Nov 2026. Nothing was run against the app or the database.

Short names used below:

- `pub` = `app/services/wiley_publication.py`
- `sup` = `app/services/wiley_bundle_supervisor.py`
- `dlv` = `app/services/wiley_delivery_service.py`
- `gates` = `app/services/wiley_evidence_gates.py`
- `state` = `app/services/wiley_evidence_state.py`
- `facade` = `app/database_query_facade.py`
- `routes` = `app/routes/forecast_assessment_routes.py`
- "the brief row" = the one row of `forecast_bundle_synthesis` for (quarterly, Q4 2026). Its `payload` column is one JSONB object.

## The main finding first

The freeze now fits, but the approval cannot. The working tree already leaves `duplicate_review` out of the snapshot's `bundle` copy (`pub:55`, `pub:1150`). That brings the snapshot from 179.9 MB to about 114.5 MB, so the row after a freeze is about 78 + 114.5 = 192.5 MB, under the 256 MB limit. `approve_release` then writes a second full copy of the snapshot into the same payload (`dlv:1651`), which makes about 307 MB. PostgreSQL will refuse it with the same `ProgramLimitExceeded` error, after every gate has passed and all ten files have been rendered. No approval of Q4 2026 can succeed as the code stands.

I could not tell whether the running service has loaded the `_NOT_RENDERED` change. `wiley_publication.py` is untracked in git in that tree, so there is no commit to compare with.

All sizes here are JSON text sizes from the task brief. The 11 Nov failure (78 + 180 = 258 MB refused) shows the JSONB size is close to the text size, but the exact figure needs the free SQL test in section C.

---

## A. Walkthrough, in execution order

### A1. The build reaches the freeze

| Step | Function | What it does | Reads | Writes | Raises or refuses when |
|---|---|---|---|---|---|
| 1 | `narrative_gate_findings` `sup:1790` | Runs the claim checks on the saved prose. Its docstring says no model call. | brief row, events | nothing (per docstring of `narrative_preflight_blocking`; I did not read that function in full) | Never raises. A missing or failing check becomes a blocking finding. The caller at `sup:3493` raises `BundleRequiresReviewError`. |
| 2 | `_assessment_context` `sup:770` | Loads the scenario assessments and works out which are older than their evidence. | `payload.scenario_assessments`, `wiley_assessment_runs`, the topic's events now | nothing | Does not raise for a failed assessments read: sets `read_error`. See defect B6: the read cannot actually fail visibly. |
| 3 | `freeze_publication` `sup:1435` | Loads the brief, checks the evidence is still the gated evidence, builds the snapshot, adds four keys, re-hashes, writes it. | brief row (`_load_inputs`, a full row read, because the build passes no `inputs`), deck overlays, events of the period | `payload.publication_snapshot` through `facade.update_bundle_payload_section` (`sup:1526`, `facade:15515`). One `UPDATE` that rewrites the whole payload with `||`. | `PublicationError` when: the load fails (`:1459`); the evidence hash differs from the gated one (`:1462`); the brief key differs (`:1465`, export path only); a topic has no Black Swan scenarios (`:1474`); `actx` is None (`:1482`); `actx.read_error` (`:1483`); anything `build_snapshot` refuses; `_cited_events` cannot read (`:1558`). **The database write error is not a `PublicationError`**, so it escapes the `except` at `sup:3515` as a raw exception. This is the 11 Nov failure. |
| 3a | `gates.snapshot_source` `gates:465` | Topic list and deck overlays for the source key. | overlay files or rows | nothing | Raises on a failed overlay read. |
| 3b | `gates.fingerprint_from` `gates:392` | Hash of per-scenario counts, linked event ids, coverage status, baseline. | in-memory inputs | nothing | Pure. |
| 3c | `state.scenario_rows` `state:257` | One row per active scenario with its supporting, challenging and unchecked event lists (full event dicts). | in-memory inputs | nothing | Pure. |
| 3d | `forecast_bundle_html.explorer_events` `:73` | Every deck event not held or merged, deduplicated, ten fields each. | in-memory events | nothing | Pure. |
| 3e | `_writer_versions` `sup:1038` | Prompt version and model of each writer. | tool loader | nothing | Swallows every error and returns an empty record (`:1050`). |
| 3f | `_publication_data_note` `sup:1591`, `left_out_note` `sup:1571`, `dlv._data_quality_note` `dlv:395` | The collection-gap sentence and the "approved after the read" sentence. | `data/wiley_horizons/collection_gap.json`, `payload.extraction_coverage` | nothing | Swallows every error and returns None (`sup:1595`, `dlv:405`). A broken gap file means the caveat is silently left out. |
| 3g | `pub.build_snapshot` `pub:1077` | Builds the snapshot dict, JSON round-trips it, hashes it. | arguments only | nothing | `PublicationError` when: prose carries another assessment version (`:1096`); `freshness_checked` is False and any scenario is ready or qualified (`:1115`); prose cites an evidence id no usable assessment holds (`:1123`). |
| 3h | `stale_carried_locks` `sup:1111` | Lists locked text written against an older assessment version. | arguments | nothing | Pure. |
| 3i | `_cited_events` `sup:1537` | Fetches the event rows for cited ids that the deck events do not hold. | `extracted_events` | nothing | `PublicationError` on a failed read. |
| 3j | `bundle_state_from` `sup:1405` | blocked / qualified / ready from the frozen scenarios. | snapshot | nothing | Pure. |
| 4 | Reviewer model call `sup:3537` | Paid call. It runs **after** the freeze. | | review row | |
| 5 | `dlv._saved_render_inputs` `dlv:919` | Two more full loads of the brief, the claim checks again, evidence hash compared with the gated one. | brief row twice | nothing | `BundleRequiresReviewError` on a failed load, a changed evidence hash, a claim finding, or a brief that changed during the checks. |
| 6 | `dlv._build_snapshot_or_raise` `dlv:841` | Takes the stored snapshot and checks it matches the brief just read. | in-memory payload | nothing | `BundleRequiresReviewError` when the snapshot fails its own hash or `is_current` is False. |
| 7 | `dlv._render_download` `dlv:873` then `pub.render_format` `pub:1268` | Renders the PPTX. | snapshot | render cache file in the temp dir (`dlv:909`) | `PublicationError` becomes `BundleRequiresReviewError`. |

### A2. A download (any of the four formats, the preview deck, the audit export)

Routes: `export_bundle_pptx` `routes:1458`, `.md` `:1520`, `.html` and `.docx` just below, `preview_brief_pptx` `routes:2183`, `brief_audit_export` `routes:2225`. All are `GET`. All return the header `X-Publication-Hash` (`routes:1437-1441`, `:2220`, `:2252`).

| Step | Function | What it does | Reads | Writes | Raises or refuses when |
|---|---|---|---|---|---|
| 1 | `generate_bundle(from_saved=True)` `dlv:1107` | If a cached deck exists, checks the gates and returns it. Else, if a saved brief exists, renders it. **Else runs the full paid pipeline** (`dlv:1205`). | render cache dir, brief row | render cache | See B3. |
| 2 | `require_all_gates` `dlv:591` | `_require_gates` plus the claim checks, then re-reads the brief and compares brief keys. | brief row at least 4 times (see B8) | nothing | `BundleRequiresReviewError` with every finding. |
| 2a | `_require_gates` `dlv:531` | Link audits, input gates, render fingerprint, brief key. | `extracted_events`, protocols, recount tables, brief row | nothing | `BundleRequiresReviewError` when any audit or gate fails, or the load, fingerprint or overlay read fails. |
| 3 | `_checked_brief_items` `dlv:625` | Reads the brief once more and checks its key is the gated key. | brief row, latest assessment per topic, assessment history | nothing | `BundleRequiresReviewError` when the key differs or the overlays cannot be read. |
| 4 | `_publication_for_render` `dlv:794` | Returns the stored snapshot if it passes its own hash and `is_current`. Otherwise **freezes a new one** (default `allow_refreeze=True`). | gated inputs | `payload.publication_snapshot` again, when it refreezes | `BundleRequiresReviewError` when the brief cannot be read, when the snapshot is stale and refreeze is not allowed, or when the refreeze raises `PublicationError`. A database write error during the refreeze escapes as a raw 500. |
| 4a | `_saved_runs` `dlv:728` | Forecast runs and prior assessments for a refreeze. | forecast tables | nothing | `PublicationError` when the load fails or a topic has no run. |
| 4b | `_saved_eos` `dlv:753` | Black Swan scenarios for a refreeze: the old snapshot's, else the latest saved scan within 90 days. | old snapshot, `saved_eos` | nothing | `PublicationError` when a read fails or a topic has none. |
| 5 | `_fingerprint_after_freeze` `dlv:701` | After a refreeze, one more full load and fingerprint. | brief row | nothing | `BundleRequiresReviewError` when the brief key or evidence hash moved. |
| 6 | `_render_kwargs` `dlv:864` | Renderer arguments from the snapshot. Only the topic list is used from it. | snapshot | nothing | Pure. |
| 7 | `_render_download` `dlv:873` | `pub.render_format` for one format. | snapshot | nothing | `BundleRequiresReviewError` from a `PublicationError`. Any other renderer exception is a raw 500. |
| 8 | `_write_render_cache` `dlv:909` | PPTX only. | | temp-dir file | Swallows write errors (logged). |

`generate_bundle_docx` `dlv:1229`, `generate_bundle_html` `dlv:1320`: same steps 2 to 7. They raise `ValueError` (HTTP 422) when the period has no saved payload. `generate_bundle_markdown` `dlv:1291` calls `_render_saved_brief` `dlv:983`, which is steps 2 to 7.

Render cache functions: `_render_cache_dir` `dlv:454`, `_render_cache_key` `dlv:469` (cadence, period, full/updates, 16 hex of the render hash, 16 hex of the publication hash), `invalidate_render_cache` `dlv:493`, `_read_any_render_cache` `dlv:885`, `_read_render_cache` `dlv:897`, `_write_render_cache` `dlv:909`. They touch only the temp directory. All swallow I/O errors. The key holds the publication hash, so a stale file cannot be served for a new snapshot.

### A3. Approval

Routes: `approve_brief` `routes:2255` and `approve_bundle_review` `routes:1826`, both admin only, both call `_approve` `routes:1799`, which calls `approve_release` `dlv:1552`.

In order, `approve_release`:

1. Refuses with `ValueError` (422) when no approver (`:1583`).
2. Refuses when neither `publication_hash` nor `manifest_hash` is given (`:1585`).
3. `require_all_gates` (`:1589`).
4. `_publication_for_render(allow_refreeze=False)` (`:1590`). Refuses when the stored snapshot fails its own hash or is not current. It never freezes.
5. Refuses when the given `publication_hash` is not the snapshot's (`:1592`).
6. `bundle_state_from`; refuses when blocked (`:1599`). A qualified bundle passes.
7. `_checked_brief_items` (`:1605`); refuses when there is no payload, no items or no `release_hash` (`:1606`).
8. Refuses when the snapshot hash in the brief just read differs (`:1610`).
9. `frozen_stale_problems` `dlv:1497`; refuses when any ready or qualified scenario's evidence pack hash differs from the one its assessment recorded (`:1613`).
10. `release_files(snap, updates_only=False)` and again with `True` (`:1617`). Each is `pub.render_all` (five formats), `pub.build_manifest`, `pub.cross_format_problems`. Refuses on any cross-format problem (`:1621`).
11. Refuses when a given `manifest_hash` matches neither manifest (`:1623`).
12. Refuses when the review row is `revision_requested` or holds reviewer errors, unless `override_reviewer` (`:1632`).
13. Writes `payload.release_approval` (`:1641`): hashes, both manifests, **the full snapshot** (`:1651`), an empty `sends` list, and `history` from `pub.carried_history` (`pub:1390`).
14. `upsert_forecast_bundle_review(status="approved", approved_by, approved_at)` (`:1653`).

`pub.history_entry` `pub:1377`: an earlier approval keeps its hashes and manifests. It also keeps **its full snapshot** if it was ever sent (`pub:1385`).

### A4. Send

Route: `send_bundle` `routes:1646` (admin only) calls `deliver_bundle` `dlv:1854`.

1. With `scheduled`, `latest_unsent_approved_period` `dlv:1718` picks the period. Otherwise the period named, or the current period.
2. `_approved_release` `dlv:1681`: review row must be approved with approver and time (`_row_problems` `dlv:1525`); `require_all_gates`; `_checked_brief_items`; `release_problems` `dlv:1473` (the record's `release_hash` must equal the one just computed, and the record's approver and time must equal the row's); the record must hold manifests; `_publication_for_render(allow_refreeze=False)`; snapshot hash must equal the record's `publication_hash`; `frozen_stale_problems`. Any failure raises `ReleaseNotApprovedError`.
3. `release_files(snap, updates_only=...)` (`:1928`): all five formats rendered again. `manifest_problems` `pub:1416` compares each file's sha256 with the approved manifest. Any difference refuses.
4. Re-reads the review row; refuses if it changed (`:1939`).
5. Collects recipients; `ValueError` when none (`:1955`).
6. `_record_send(status="sending")` `dlv:1657` writes `payload.release_approval.sends` through `facade.set_bundle_payload_path` (`facade:15495`, a `jsonb_set` on the whole payload). If this write fails nothing is sent (`:1992`).
7. `email.send_email` with the PPTX only.
8. `_record_send(status="sent" or "failed", replace_last=True)`. A failure here is only logged (`:2013`).
9. `shipped_at` on the review row; failure only logged (`:2020`). `last_delivered_at` per topic.

### A5. The snapshot's keys

Sizes are the measured ones from the brief. "Readers" covers the four renderers, the audit export, the cross-format check, the staleness check, approval and send.

| Key | Size | Readers | Can it be dropped or slimmed with no change to any file or check? |
|---|---|---|---|
| `schema` | tiny | `pub.snapshot_problems` `pub:1166` | Keep. |
| `renderer_version` | tiny | none (the manifest uses the constant, `pub:1411`) | Could go; no gain. |
| `cadence`, `period_label` | tiny | `pub.render_inputs`, audit export | Keep. |
| `frozen_at` | tiny | audit export; PPTX chart axis year (`forecast_bundle_pptx.py:83`) | Keep. |
| `frozen_by` | tiny | none | No gain. |
| `evidence_hash`, `assessment_version`, `versions` | small | audit export | Keep. |
| `topic_assessment_versions` | small | none found | No gain. |
| `source_key` | tiny | `pub.is_current` `pub:1173` (every download, approval, send) | Keep. |
| `scenarios` | 3.8 MB | every renderer (register lines, argument lines, evidence ids); PPTX slide notes (raw `limits`, `reasons`, `unchecked_events`); audit export; cross-format check; `bundle_state_from`; `frozen_stale_problems` | Keep as is. Each entry's raw `limits` list is printed in the PPTX speaker notes (`forecast_pptx_export.py:1021`) and in the audit export (`pub:1241`). |
| `scenario_rows` | 8.3 MB | PPTX (`frozen_row`: the supporting and challenging lists, coverage, methodology slide); HTML (every linked event, `forecast_bundle_html.py:147-151`); DOCX and Markdown tables | The event dicts inside could be cut to the fields the renderers read, but two of those reads go through `retrieval`: the PPTX picks the source link from `retrieval.passages[].uri` (`forecast_pptx_export.py:925`), and the HTML calls `source_checked(e)` (`forecast_bundle_html.py:58`), which reads `retrieval` and other row fields. Slimming here needs renderer changes. Not free. |
| `events_by_topic` | 72.4 MB (`retrieval` 48.2 MB) | Only `state.evidence_index` `state:548`, for the ids the arguments cite. It reads `id`, `actor`, `action`, `subject`, `event_date`, `date_basis`, `source_urls` and the first passage quote in `retrieval`. No renderer reads any other event from this key when a snapshot is given: the PPTX passes it to `_add_key_insights_slide` and `_add_cross_cutting_themes_slide`, and both take the snapshot branch (`forecast_pptx_export.py:1804`, `:2973`); the HTML, DOCX and Markdown builders ignore it when `publication` is given (`forecast_bundle_html.py:156`, `forecast_bundle_docx.py:145`, `forecast_bundle_markdown.py:280`). `sup._cited_events` reads its ids at freeze time. | **Yes, the biggest safe saving.** Keep only the cited events, and of those the eight fields above with `retrieval` cut to `{"passages": [{"quote": first quote}]}`. Every rendered byte stays the same. It must be done inside `build_snapshot` before the hash. One other reader exists outside the scope: `pub.retained_bundle_source` `pub:132-137` copies `events_by_topic`, `eos_per_topic` and `coverage` out of the stored snapshot for the reviewed-topic-report bundle, and that path computes scenario rows from them (`pub:1336-1344`). Slimming changes that path's output. I did not review it. |
| `theme_events` | 3.6 MB | PPTX themes slide notes only. It reads the first 6 events per topic (`forecast_pptx_export.py:2979`) and the set of `source_checked` values across the topic's list (`:2997`). Totals come from `tallies`. | Yes: keep 6 per topic with `id`, `actor`, `action`, `subject`, `event_date`, `date_basis`, `source_urls`, `source_checked`. The "source-checked first, then newest" wording at `:2997-2998` reads the whole list, so freeze that one boolean per topic, or the note text can change. |
| `tallies` | small | PPTX, Markdown | Keep. |
| `new_surprise_labels` | small | PPTX updates-only deck | Keep. |
| `explorer_events` | 6.0 MB | HTML only: every row is embedded in the page and listed (`forecast_bundle_html.py:156`, JS `renderEvents`, no cap) | No. Dropping any changes the HTML. It is already ten fields per event. |
| `coverage` | 4.1 MB | `pub.render_inputs` passes it to the PPTX and HTML builders, which use frozen rows instead when a snapshot is given. Also `pub.retained_bundle_source` (see above). | SUSPECT droppable for the four formats. The same records are already inside each scenario row and each scenario entry. I did not trace every helper that receives `coverage=`. |
| `items` | not measured | every renderer (assessment, run, prior); audit export (`report_history`) | Keep. |
| `bundle` | 12.1 MB after the fix (was 77.5 MB) | Renderers read these keys only: `exec_summary`, `expert_commentary`, `strategic_overview`, `whats_changed`, `cross_cutting_themes`, `executive_decision_framework` (`forecast_bundle_pptx.py:185-223`, `forecast_bundle_html.py:181-186`). The rest is a copy of `coverage`, `extraction_coverage`, `evidence_run`, `scenario_assessments`, lock fingerprints and `precedence_review`. | Yes: keep the six prose keys. I did not read the Markdown and DOCX builders line by line for other `bundle_synthesis` keys; grep the two files for `synth.get(` before cutting. |
| `bundle.duplicate_review` | 65.4 MB | **No renderer and no check.** grep finds it only in the duplicate decider (`wiley_event_extraction.py:1703`, `:1717`, `:1812`, `:4350`), the facade writer (`facade:15365`) and `sup._EXTERNAL_SECTIONS`. | Already left out (`pub:55`, `pub:1150`). It still sits on the brief row and is still hashed into the brief key (see B4). |
| `eos_per_topic` | not measured | PPTX Black Swans slide, Markdown; `_saved_eos` on a refreeze | Keep. |
| `data_quality_note` | tiny | PPTX, HTML | Keep. |
| `limits` | 3.2 MB, 11,818 lines | Audit export only (`pub:1236`) | It can be dropped from the stored snapshot only if `render_audit_export` rebuilds it from `scenarios` with `pub.publication_limits` plus the three appended groups (`sup:1505`, `:1514`, `pub:1126`). Otherwise no: the audit file would change. |
| `carried_locks_older`, `writer_omissions` | small | `bundle_state_from` | Keep. |
| `cited_events` | small | `state.evidence_index` | Keep. Each row carries full `retrieval`; it could be cut to the first quote. |
| `bundle_state` | small | the build's progress event (`sup:3521`) | Keep. |
| `hash` | tiny | every render (`pub:1168`), approval, send, cache key | Keep. |

After the safe cuts (events to cited-only, themes to 6, bundle to prose) the snapshot would be roughly 179.9 − 65.4 − 72 − 3.5 − 12 ≈ 27 MB, most of it `scenario_rows`, `explorer_events`, `coverage` and `scenarios`. Measure it; I did not.

### A6. What each format prints

No format prints the 17,763 events as such except the HTML.

| Format | Events | Limit lines | Scenario rows | Caps |
|---|---|---|---|---|
| PPTX | On each scenario slide at most 4 supporting and 3 challenging (`forecast_pptx_export.py:908-909`). In that slide's speaker notes, every linked event of the scenario, checked and unchecked, with URLs (`:1029-1048`), no cap. Themes slide notes: 6 per topic. Evidence index slides: one line per cited id, 6 lines a slide. | Register slides print the grouped lines from `pub.displayed_limits`. Speaker notes print every raw limit of the scenario (`:1021`), so all 11,818 lines go into notes. | 29 scenario slides, plus register slides at 4 lines a slide or fewer (`:2826`). | Slide text capped; notes and register uncapped. |
| HTML | All of `explorer_events` (up to 17,763 less held, merged and repeated rows), embedded as JSON and all listed on page load. Every linked event per scenario in the drawer. | Grouped lines in the register section. | 29 | None. |
| DOCX | None listed. Evidence index: cited ids only. | Grouped lines, one paragraph each. | One table row per scenario (29). | None needed. |
| Markdown | None listed. Evidence index: cited ids only. | Grouped lines. | 29 table rows. | Prose lists capped at 3. |
| Audit JSON | Evidence index lines only. | All raw lines twice: `limits` and each scenario's `limits`, plus the grouped lines in `argument_lines`. | 29 scenario records. | None. |

File size and time at this scale. I did not run a render, so these are estimates from the code.

- HTML: about 6 MB of explorer JSON plus the linked events and the register. Expect 7 to 10 MB. The browser builds about 17,000 rows at load.
- Audit JSON: `limits` (3.2 MB) twice plus arguments, indented. Expect 8 to 10 MB.
- DOCX, Markdown: small, unless the limit grouping fails (next point).
- PPTX: the size depends on one thing I could not check without the data. `displayed_limits` (`pub:795`) groups only lines that start with `E<digits>:` and only when a scenario has more than 24 of them. It groups by the reason text after removing URLs and event ids. If the reason text still differs per event (a title, a date, a count), nothing collapses, and the register prints up to 11,818 lines at 4 or fewer a slide: about 3,000 slides. python-pptx gets slow at that size, and the cross-format check then opens the deck twice per check. If the grouping works, expect a few hundred register slides. **Test this for free first** (section C, step 6).

---

## B. Defects and risks, most severe first

**B1. The approval writes a second full snapshot into the same row, which pushes it past 256 MB. VERIFIED (code path), size by arithmetic.**
`dlv:1641-1652`, key `"snapshot": snap` at `dlv:1651`; writer `facade:15515`.
Trigger: any approval of Q4 2026 after a successful freeze. Row = about 78 MB brief + 114.5 MB `publication_snapshot` + 114.5 MB `release_approval.snapshot` ≈ 307 MB.
What happens: `ProgramLimitExceeded` from the `UPDATE`. It is not a `BundleRequiresReviewError`, so `_approve` (`routes:1806-1811`) does not catch it and the admin gets a 500, after all gates and ten renders have run.
Copies of the snapshot in the row, with today's sizes:

| After | Copies | Row size |
|---|---|---|
| freeze | 1 (`publication_snapshot`) | ≈ 192.5 MB |
| a refreeze (any download after any change) | still 1, replaced | ≈ 192.5 MB |
| approval | 2 | ≈ 307 MB, refused |
| second approval, first never sent | 2 (history keeps hashes only, `pub:1383`) | ≈ 307 MB |
| send | 2 (only the `sends` list is written, but `jsonb_set` rebuilds the whole payload, `facade:15505`) | must already fit |
| re-approval after a send | 3 (history keeps the sent snapshot, `pub:1385`) | ≈ 421 MB |

Nothing in the reviewed code reads `release_approval.snapshot`. The send renders from `payload.publication_snapshot` (`dlv:1705`) and compares hashes (`dlv:1709`). `history_entry` only copies it forward. So the copy can move out of the payload (a file or its own table row) without changing any check.

**B2. The freeze write has no size check and its error is not handled, and it runs after the writers are paid. VERIFIED.**
`sup:1526`; caller `sup:3513-3519` catches only `PublicationError`.
Trigger: a snapshot plus existing payload over 256 MB.
What happens: raw exception, build fails, writer spend is lost. The reviewer call (`sup:3537`) has not run yet, so that part is saved. `duplicate_review` on the row is 65.4 MB and grows with every decided pair, so the 63 MB of headroom after the fix is not stable.
A free guard exists: build the snapshot in memory and ask PostgreSQL for the size of the merged value in a `SELECT` before any writer runs (section C, step 4).

**B3. A PPTX download can start the full paid build. VERIFIED.**
`dlv:1179` then `dlv:1205`; `_has_saved_brief` `dlv:1005`; `facade.get_forecast_bundle_synthesis` `facade:9718-9720` returns `{}` on any exception.
Trigger 1: the render cache is cold (every save empties it) and the read of the brief row fails once: a statement timeout, a dropped connection, a `MemoryError` while parsing a 190 MB payload. `_has_saved_brief` then says False and the download falls through to `_run_synthesis_pipeline`. That clears the approval (`dlv:340`) and pays for every writer and the reviewer.
Trigger 2: the route has no `period_label` parameter (`routes:1459-1463`); the period is "now" (`dlv:1157`, `dlv:42`). On 1 January 2027 a click on the PPTX download targets Q1 2027, finds no saved brief and starts a paid build of a new quarter. The HTML, Word and Markdown routes raise 422 in the same state; only the PPTX builds.
The row is now large enough that trigger 1 is realistic.

**B4. The "is this still the brief?" key hashes sections that background jobs keep writing, so a snapshot goes stale without any edit. VERIFIED mechanism; SUSPECT how often it fires.**
`pub:52`, `pub:683-684`, `pub:703`: `content_payload` leaves out only `publication_snapshot` and `release_approval`. So `brief_key`, and through it `source_key` and `is_current`, cover `duplicate_review`, `coverage`, `extraction_coverage`, `evidence_run`, `scenario_assessments`, `whats_changed`, `precedence_review` and the lock fingerprints. `sup:1826-1836` lists exactly these as sections other jobs write.
Trigger: the duplicate decider records one pair (`wiley_event_extraction.py:1812`), or the directed search, extraction or the assessment controller writes its section, after the freeze.
What happens:
- During a build, between the freeze (`sup:3513`) and `_build_snapshot_or_raise` (`dlv:1216`): "the publication snapshot is not the brief this build saved; build again", after the reviewer has been paid.
- Before approval: `approve_release` refuses with the stale message (`dlv:1590`). The reviewer downloads again, which refreezes and gives a new hash to review.
- After approval: `release_hash` (`gates:499-502`) also covers these sections, so the send refuses with "the evidence, prose, locks or overlays changed after the approval" (`dlv:1488`).
The scheduled evidence monitor (`app/tasks/wiley_evidence_monitor.py`) holds off only when the review row is `approved` and not yet sent (`:761-772`). Between freeze and approval it is free to run. I did not read the monitor in full.

**B5. Approval and send compare frozen assessments with live events. SUSPECT for Q4 2026 while the quarter is still open.**
`dlv:1497-1522` (`frozen_stale_problems`), `sup:689` (`_stale_map`), `wiley_assessment_controller.py:2916` (`pack_hash_now`), `:1948` (`select_events`).
Trigger: after the freeze, any event row linked to a scenario (active, rejected or candidate link) is added, edited, merged or re-linked, or a research run of that assessment gets a new event. Q4 2026 runs to 31 December and extraction is still live.
What happens: that scenario reads as "older than its evidence now". Approval refuses (`dlv:1613`), send refuses (`dlv:1712`). The message says to build again, which is a paid build and can start paid controller runs.
Also the live items: `gates._load_inputs` takes the **latest** assessment per topic (`sup:3908`) and adds its history (`wiley_report_history.py:128`). A new forecast assessment for any of the six topics changes the brief key, with the same effect as B4.

**B6. A failed read of the scenario assessments looks like "nothing assessed", and in the staleness check that is a pass. VERIFIED.**
`sup:621-632` (`_load_assessments`) wraps `facade.get_forecast_bundle_synthesis` in `try`, but that facade method never raises (`facade:9718-9720`); it logs and returns `{}`. `wiley_narrative_review.py:2233` says the same in a comment. So `AssessmentsUnreadable` cannot be raised by a failed read and `actx["read_error"]` is never set.
Trigger: one failed read of the brief row inside `_assessment_context`.
What happens:
- In `frozen_stale_problems` (approval and send): `assessments = {}`, `_stale_map` returns `({}, True)` at `sup:700`, the function returns no problems. The staleness check passes without checking anything.
- In a refreeze on a download (`dlv:828`): every scenario freezes as `missing`, the bundle is blocked, and this blocked snapshot overwrites the good one. The guard at `sup:1483` was written for this case and does not fire.

**B7. Any GET download rewrites the snapshot when it is stale. VERIFIED.**
`dlv:794` (`allow_refreeze=True` by default), called from `dlv:993`, `:1279`, `:1361`, `routes:2206`, `routes:2244`.
Trigger: any of B4 or B5, or an editor save, then any download of any format, the preview deck or the audit export.
What happens: a 115 MB write into the row (which rewrites the whole 190 MB payload), a new publication hash, and any approval of the old hash is void. No model call is made on this path as far as I read (`_assessment_context` says "Reads only; runs no controller", `sup:771`; I did not read `default_deps` or the three link audits to confirm they never write or call a model). If the write fails for size, the download is a raw 500.

**B8. Every download, approval and send reads and hashes the whole row many times on the event loop. VERIFIED count, SUSPECT duration.**
Full-row reads per approval: `link_audit_findings` (at least one, `wiley_event_extraction.py:4350`), `_load_inputs` in `_require_gates` (`dlv:548`), `_load_recount` (`gates:178`), `narrative_preflight_blocking` (at least one), `_read_brief` (`dlv:613`), `_checked_brief_items` (`dlv:634`), `_load_assessments` (`sup:628`). That is at least seven reads of a payload that is about 190 MB after the freeze. Each is parsed into Python objects.
Full hashes: `evidence_fingerprint(with_content=True)` serialises the payload **with the snapshot in it** twice (`gates:497-502`; `_content_payload` at `gates:424` removes only the approval). The brief key serialises the 78 MB content payload at `dlv:557`, `:614`, `:637` and inside `is_current`. `snapshot_problems` re-hashes the whole snapshot on every `render_format` call (`pub:1274`), so an approval hashes it 11 times (once at `dlv:820`, ten in the two `render_all` calls).
All of this is synchronous code called directly from `async` functions: the routes are `async def`, `_require_gates` and `_render_download` are plain calls with no thread hand-off. The site's event loop is blocked for the whole request. I did not measure it; expect minutes for an approval. Memory notes for this site mention an event-loop watchdog; I did not read it.
Also: `get_brief` (`routes:2039`) returns the whole payload to the editor page (`facade:9935`), so after a freeze the editor loads about 190 MB of JSON.

**B9. The approval renders ten files and the send renders five more, in one request each. SUSPECT timeouts.**
`dlv:1617-1620` (both flags, five formats each), `dlv:1928`.
Trigger: any approval. Only the PPTX is emailed, but the HTML, DOCX, Markdown and audit are rendered and read back each time, and the cross-format check opens each PPTX and DOCX twice (`pub:1552` and `:1558`, each calling `_text_lines`).
What happens: a long request. If nginx cuts it, the server keeps going and writes the approval while the admin sees an error. I did not read the nginx config.

**B10. PPTX size depends on whether the limit grouping collapses. SUSPECT.**
`pub:795-832`, `forecast_pptx_export.py:2810-2851`. See A6. Worst case about 3,000 register slides. The same lines also go, ungrouped, into the speaker notes of 29 slides (`forecast_pptx_export.py:1021`), which is about 3.2 MB of notes text. If writing the notes raises, it is only logged (`:1050`) and the deck ships without them.
The emailed attachment is this PPTX (`dlv:2001`). I did not check the mail provider's size limit.

**B11. The snapshot hash is checked after a JSONB round trip that `roundtrip()` does not fully imitate. SUSPECT, low.**
`pub:352-356`, `sup:1520-1525`.
`roundtrip` copies JSON text and JSONB key order. PostgreSQL also rewrites numbers: a float that Python prints as `1e+16` comes back as the integer `10000000000000000`, and the canonical form differs. Keys added after the round trip (`cited_events`, `bundle_state`, `carried_locks_older`, `writer_omissions`, `sup:1504-1524`) are hashed straight from Python values.
Trigger: any float of 1e16 or more anywhere in the snapshot.
What happens: every render refuses with "the publication snapshot does not match its own hash; build again" right after a successful freeze. Section C step 5 tests it for free.

**B12. Slimming must happen before hashing; three hashes cover the snapshot. VERIFIED.**
- `snap["hash"]` covers every key (`pub:1157`, `sup:1525`) and is re-checked on every render (`pub:1168`). Editing a stored snapshot breaks it.
- `render_hash` and `release_hash` cover the payload including `publication_snapshot` (`gates:424-428`, `:497-502`). Editing a stored snapshot after an approval voids the approval.
- `source_key` does not cover the snapshot (`pub:683`), so it is unaffected.
So: slim in `build_snapshot` (and in `freeze_publication` for `cited_events`), then freeze, review and approve the new hash. Do not rewrite a stored snapshot in place.

**B13. Swallowed errors that change what is published. VERIFIED.**
- `sup:1591-1598` and `dlv:402-406`: a broken or unreadable `collection_gap.json` drops the data-quality caveat from every format without a finding.
- `sup:1050`: writer versions missing from the audit export, logged only.
- `pub:1221-1226`: if the evidence index cannot be built for the audit export, the export carries the error text as its index and still gets hashed into the manifest. The other four formats call `evidence_index_lines` directly and would raise, so the formats would disagree only in the audit file, which the cross-format check does not compare for the index.
- `forecast_pptx_export.py:1050`: scenario notes dropped on any error, logged only.
- `dlv:2013`, `:2020`: after the email goes out, a failed record write leaves the entry at "sending" and `shipped_at` empty. The scheduled job treats "sending" as sent (`dlv:1735`), so no second email. A person can still send by hand twice.

**B14. A database error during approval or send is a 500, not a refusal. VERIFIED.**
`routes:1806-1811` catches `BundleRequiresReviewError` and `ValueError` only. `routes:1663-1684` catches those and `ReleaseNotApprovedError`. A `ProgramLimitExceeded` or timeout from `dlv:1641` or from a renderer surfaces as an unexplained server error.

**B15. Approval binds to a renderer constant that nobody bumps automatically. SUSPECT.**
`pub:38` `RENDERER_VERSION`, `pub:1411`. The send compares file hashes too (`pub:1427`), so a renderer change between approval and send is caught as "the pptx file differs from the approved one". That is safe, but it means any deploy that touches a renderer, a font, the template image or python-pptx between approval and send voids the approval. Approve and send in one sitting.

---

## C. What can be tested for free

### Pure functions (given a snapshot dict; no database, no model)

- `pub.snapshot_problems`, `pub.render_inputs`, `pub.frozen_rows`, `pub.register_lines`
- `pub.render_format`, `pub.render_all`, `pub.render_audit_export`, `pub.normalize_zip`. They import the renderers, which read template images from disk and draw charts. I did not read `wiley_three_horizons_viz` or `topic_report_reviewed_sections.tracking_bundle_items`; confirm they open no database connection (the block in step 1 will show it).
- `pub.build_manifest`, `pub.manifest_problems`
- `pub.cross_format_problems`, `pub.register_problems`, `pub.argument_problems`, `pub.extract_register`
- `sup.bundle_state_from`, `dlv.release_files`, `dlv.release_problems`, `dlv._row_problems`, `dlv._render_kwargs`
- `pub.history_entry`, `pub.carried_history`, `pub.send_entry`, `pub.displayed_limits`, `pub.publication_limits`

Pure given loaded inputs: `pub.build_snapshot`, `pub.is_current`, `pub.brief_key`, `pub.source_key`, `gates.fingerprint_from`, `state.scenario_rows`, `sup.stale_carried_locks`, `sup.left_out_note`.

Read-only (database reads, no writes as far as I read): `gates._load_inputs`, `gates.snapshot_source`, `sup._assessment_context`, `dlv._saved_runs`, `dlv._saved_eos`, `sup._cited_events`, `dlv.frozen_stale_problems`.

Not safe to call unguarded: `sup.freeze_publication` (writes at `sup:1526`), `dlv._publication_for_render` with the default `allow_refreeze=True`, every `generate_bundle*` function and every download route (they refreeze, and `generate_bundle` can start the build), `dlv.approve_release` (writes at `dlv:1641`, `:1653`), `dlv._record_send`, `dlv.deliver_bundle` (email).

### Rehearsal order, no writes

1. **Block writes.** Replace `facade.update_bundle_payload_section`, `facade.set_bundle_payload_path`, `facade.upsert_forecast_bundle_review`, `facade._execute_with_rollback` and the email service with functions that record their arguments and return. Run on a read-only database session if one is available, so a missed write fails loudly.
2. **Load once.** `inp = gates._load_inputs("quarterly", "Q4 2026")`, then `gates.run_input_gates(..., inputs=inp)`, `source = gates.snapshot_source(inp)`, `h = gates.fingerprint_from(inp["items"], inp["events_by_topic"], inp["payload"].get("coverage"))["hash"]`. Time the load and note the process memory.
3. **Freeze in memory.** `actx = await sup._assessment_context(db, c, p, inp["items"])`, `runs = dlv._saved_runs(c, inp["items"])`, `eos = dlv._saved_eos(db, inp["items"], None)`, then `snap = sup.freeze_publication(db, c, p, runs_by_topic=runs, eos_per_topic=eos, evidence_hash=h, actx=actx, frozen_by="rehearsal", inputs=inp)` with the write blocked in step 1. This runs the real path, including `_cited_events`. Check `snap["bundle_state"]["state"]` is not `blocked`.
4. **Size, exactly as PostgreSQL counts it, without writing.** `v = json.dumps(snap, default=str)`. Then run one `SELECT`:
   `SELECT pg_column_size(payload || jsonb_build_object('publication_snapshot', CAST(:v AS jsonb))) AS after_freeze, pg_column_size(payload || jsonb_build_object('publication_snapshot', CAST(:v AS jsonb)) || jsonb_build_object('release_approval', jsonb_build_object('snapshot', CAST(:v AS jsonb)))) AS after_approval FROM forecast_bundle_synthesis WHERE cadence = 'quarterly' AND period_label = 'Q4 2026'`.
   If either value would pass the limit, the `SELECT` raises the same `ProgramLimitExceeded` and nothing is written. As the code stands, expect `after_approval` to raise (B1).
5. **Round trip.** `stored = json.loads(the result of SELECT CAST(:v AS jsonb)::text)`, then `pub.snapshot_problems(stored)` must be `[]` (B11). Use `stored` from here on, since that is what a real download renders.
6. **Count before rendering.** `lines = pub.register_lines(stored)`; print `len(lines)` and the number that contain `· Limit:`. This predicts the register slide count (about a quarter of the line count) and settles B10 in seconds.
7. **Render.** For `updates_only` in `(False, True)`: `files, manifest, cross = dlv.release_files(stored, updates_only=updates_only)`. Record the time per call, `len(files[fmt])` for each format, the slide count of the PPTX, and assert `cross == []`.
8. **Repeatability.** Call `dlv.release_files` again in a fresh process and compare `manifest["manifest_hash"]` with step 7. The send depends on this being identical (`dlv:1930`).
9. **Approval's remaining checks.** `sup.bundle_state_from(stored)`; `await dlv.frozen_stale_problems(c, p, stored, inp["items"])` must be `[]`; `pub.is_current(stored, inp["payload"], inp["items"], list(inp["synth"].get("locked_keys") or []), h, **source)` must be True. Run this step again an hour later without touching anything: if it turns False or lists stale scenarios, B4 or B5 is live and an approval will not hold.
10. **Reviewer gate.** Read `facade.get_forecast_bundle_review`; if status is `revision_requested` or any finding has severity `error`, the approval needs `override_reviewer=True` (`dlv:1632`).

Steps 2 to 10 make no model call. Step 7 is the slow one; everything before it should take a few minutes at most on this data.
