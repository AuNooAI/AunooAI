# Consolidated review: three fixes from the news and social processing review

Target: `docs/pipelines/08e_NEWS_PROCESSING_REVIEW_FIXES_SPEC.md`, 15 Nov 2026.
Mode: all five stages, run without check-ins. The spec was not edited during the review.

## Verdict

**The three defects are real and the spec is not ready to build.** Reviewers confirmed the cited
code and found no reason to drop a fix. Two things stop a build: the repair of stored rows would
revert real translations under a gate that cannot pass, and the main regression test passes
against today's broken code. Both are in Fix 1. Fix 2 and Fix 3 need small corrections.

| Stage | Reviewer | Blockers | Majors | Nits | Report |
|---|---|---|---|---|---|
| 5 | Zoom-out | 0 | 4 | 7 | `zoom_out_report.md` |
| 6 | Comprehension | 2 | 9 | 5 | `comprehension_report.md` |
| 7 | Design, structure, style | 3 | 18 | many | `critic_report.md` |
| 8 | Zoom-out, second pass | 0 | 3 | 12 | `intermediate_zoom_out_report.md` |
| 9 | Implementation readiness, codebase details | 2 | 12 | 8 | `implementation_readiness_report.md` |

Counts for stages 7 and 9 are after merging duplicate findings between reviewers.

**How isolated the review was.** Every reviewer was a registered `egm:egm-*` agent with no
conversation history and no CLAUDE.md. None could query the database, so the spec's row counts,
timings and log search are confirmed only by the author. The style reviewer ran once, in
Stage 7.

**Where reviewers disagreed.** Stage 7 raised "no alternatives for Fix 2 and Fix 3" as a Blocker
under the feature-spec standard. Stage 8 called a full alternatives section ceremony for a
one-token and a three-line change and asked for one sentence each. This report sides with
Stage 8 and lists it as a Major. Stage 7 also asked for hand-labelling, a caller inventory, an
option flag, fidelity guards and separate `try` blocks; Stage 8 declined each with a reason, and
those are listed under "Declined".

## Actions, most important first

### Blockers

**B1. Decide what the stored-row repair does with real translations.**
- The repair reverts every row whose original passes `looks_english_text()`. The spec's own
  Italian and Norwegian examples pass it. At 2 in 28, roughly 100 of 1,798 rows are good
  translations, and a sample of 50 would hold 3 or 4, so "run only if none" fails by design.
- The Stage 7 suggestion, telling a rewrite from a translation by shared words, cannot work:
  "Nvidia, KAIST…" and "Samsung, SKT…" share none, like a real translation.
- Recommended (Stage 8): delete the gate. State that the repair makes stored rows match the new
  rule, that a reverted real translation shows its original headline over an English summary,
  and that the CSV restores it. The dry run reports the count and a sample for information.
- Also state that the code change ships whether or not the repair runs.
- Raised by: stages 5, 6, 7, 9.

**B2. Make the regression test able to fail.**
- `translate_title()` catches every exception and returns `None`
  (`title_translation.py:204-219`), so "a fake model that raises" gives the same result as never
  calling it.
- Use a fake that records calls and assert none were made, or patch `translate_title` itself.
- Raised by: stages 7, 9.

### Major: change what gets built

**M1. Drop Fix 1's answer check.**
- After the stricter rule, none of the 26 headlines reaches the model, and the spec cites no
  case the check stops that the rule does not.
- It discards correct translations: the foreign word list contains `ces`, `dos`, `la`, `de`,
  `die`, `der`, `el`, so "Toyota unveils solid-state battery at CES" and "Banco de España raises
  rates" fail it. That cost falls on sites that translate the most.
- It does not catch an invented English headline, and it does not cover social titles or the
  backfill scripts.
- Add one sentence to "What we give up": a headline that still reaches the model can still be
  mistranslated.
- Raised by: stages 5, 6, 7, 8, 9.

**M2. Change the two backfill scripts to the new rule.**
- `scripts/backfill_english_titles.py:88` and `scripts/backfill_english_text.py:133` use
  `looks_english()`. The first selects exactly the rows the repair restores, so one re-run undoes
  the fix. One word changes in each.
- Leave `app/services/market_assessment.py:1270`, which compares two headlines' languages.
- Raised by: stages 5, 6, 8, 9.

**M3. Correct Fix 3 and widen it by one caller.**
- "Groups never reach this function" is false: the group floor is read inside it
  (`automated_ingest_service.py:2052-2055`). Say what happens: a failed read applies 0.4 to every
  topic for that run, group floors included.
- Return the floor on an exception and when the site value `is None`. Do not use `or`, so a
  configured 0 survives.
- A second zero fallback is at `app/routes/keyword_monitor.py:2795-2801`
  (`score >= (group_thr or 0.0)`). Include it or say why not.
- The settings column is `NOT NULL DEFAULT 0.0` (`app/database_models.py:544`), so the `None`
  case is a missing row. A new site reads a real zero floor, which this fix does not change.
- Drop "so the health alerts see it"; no alert matches on log level.
- Fix 3's test must build the service itself: `tests/_cdq_ingest_fakes.py:120` replaces the
  function under test with a lambda.
- Raised by: stages 5, 6, 7, 8, 9.

**M4. Say what Fix 2 changes for callers, and measure the real query.**
- State the behaviour change in one sentence: an uppercase acronym typed in a search box now
  also matches lowercase substrings. Auspex already lowercases its terms, so its noise from
  `%term%` is unchanged.
- Replace the two-column timing with one timing of the six-column condition, which runs twice
  per call (count, then page).
- Correct "56 call sites": reviewers counted 37, 6 of them in tests.
- Put the tests in `tests/test_query_facade.py` (`:170-197`), which runs on real PostgreSQL.
  `LIKE` ignores ASCII case on SQLite, so the test would pass there before the fix.
- Raised by: stages 5, 6, 7, 8, 9.

**M5. Check each site before enabling Fix 1 there.**
- The numbers are from bugfixing, which is mostly English. The exposure is unaccented
  Latin-script headlines with no listed function word, such as a short German one. Japanese and
  accented headlines are still sent, because both rules test the script first.
- The repair's dry run on a site already counts the translations the new rule would not have
  made. Add one sentence to Rollout: read it before enabling, and add function words first if it
  shows many real translations.
- Raised by: stages 5, 7, 8.

### Major: make the document buildable

**M6. Put the test inputs in the spec.** Name the headlines inline: the five in the table,
"Penguin Solutions…", the two known misses, one German and one Japanese headline that the new
rule does send. The query cannot rebuild the list once the repair has run. Use
`tests/test_ingest_translation_and_collectors.py`, which already tests `looks_english_text`.
Raised by: stages 5, 6, 7, 8, 9.

**M7. Finish the repair script's description in three sentences.** It follows
`scripts/backfill_english_titles.py` (run from the site's tree, `--dry-run` as an explicit
flag). It guards each update with `AND original_title = :o`. The undo file goes somewhere
durable, not `/var/tmp`, and the spec gives the restore step. Drop `--sample N`. Raised by:
stages 5, 6, 7, 8, 9.

**M8. Say what is left alone after the repair.** One sentence each: the analysis cache expires
in 24 hours (`app/analyzers/cache.py:15`), so no purge; embeddings, duplicate links and
published pages are not refreshed. Raised by: stages 5, 6, 7, 8, 9.

**M9. One sentence of alternatives for Fix 2 and Fix 3.** Fix 2: stop lowercasing in Auspex
(fixes one caller, not the search box); full-text search (a feature). Fix 3:
`max(threshold, RELEVANCE_FLOOR)` (would override a group set at 0.25); fail the run (stops
ingest for a transient error). Gather Fix 1's three rejected options into one place. Raised by:
stage 7; reduced by stage 8.

**M10. Fix the claims that overstate.**
- "Eleven gaps, three fixed, the other eight": the table has nine rows, one holding two ideas.
- "Three are real defects with evidence": Fix 3 has no observed case.
- "The model ignored it" against "It usually does".
- "A language-detection library judged 16 of 1,826 foreign": name `lingua`, which the spec
  rejects 40 lines later, and call the figure an estimate.
- "Speed does not change": say neither operator uses an index.
- Raised by: stages 7, 8.

**M11. Rollout.** Add the test command, the restart command (`scripts/restart_when_quiet.sh`),
one sentence that Fix 2 and Fix 3 roll back by revert, and the reason for restarting before the
repair. Name the site list or link the copy rule. Raised by: stages 6, 7, 9.

### Nits worth doing while editing

- Define Auspex in Terms. Move "Open question for Oliver" and "Seen while measuring" out of the
  spec, which removes most other undefined terms.
- Line references: `translate_title` `:196-224`; `english_fields` calls `english_title()` at
  `:344`; `_query_terms` `auspex_tools.py:914-934`; the Fix 3 function is `:2037-2060`.
- Two of the linked specs are in `docs/`, not `docs/pipelines/`.
- Update the module docstring at `title_translation.py:11-22`.
- The rule sends a headline on any tie with an accent, not only with no English function word.
- Wording: "damaged", "It is a three-line fix", "the only way in", "today" and "last week"
  without dates, "here" for bugfixing.

## Declined, with the reason

| Request | From | Why not |
|---|---|---|
| Hand-label 200 headlines to measure misses | Stage 7 | A miss is one untranslated headline over an English summary, visible and reversible. The per-site dry run gives the count. |
| A fidelity guard (names and numbers must survive translation) | Stage 7 | German capitalises every noun, so the guard rejects good translations. No observed case needs it once English headlines stop reaching the model. |
| Caller inventory and an opt-in flag for Fix 2 | Stage 7 | The noise comes from `%term%`, which exists today. The facade already has six `.ilike(` calls. |
| Separate `try` blocks in Fix 3 | Stages 6, 7 | When one read raises, the database is failing and the other usually fails too. |
| Search the log for `TypeError` | Stage 7 | The fix covers that path whether or not it has occurred. |
| Risks, Goals and Non-goals sections, uniform layout per fix | Stage 7 | "Checked and not in this spec" already states the non-goals. |
| A checked-in fixture file of 26 headlines | Stages 6, 9 | The rule is deterministic; eight inline strings cover each class. |
| A full contract for the repair script | Stages 6, 9 | Premature detail; the sibling script is the pattern. |
| Anchor names, wrap width, source links, grep commands for counts | Stage 7 | No effect on the build. |

## Traceability

| Action | Stage 5 | Stage 6 | Stage 7 | Stage 8 | Stage 9 |
|---|---|---|---|---|---|
| B1 repair gate | M2 | B1 | B1 | M2 | B1 |
| B2 test cannot fail | | | B2 | N4 | B2 |
| M1 drop answer check | N5 | M7 | M4 | M1 | M4 |
| M2 backfill scripts | M1 | M6 | | N6 | M8 |
| M3 Fix 3 | M4, N7 | M3, M4, M5 | M10, M11 | N7 | M3, M6, M11 |
| M4 Fix 2 | N6 | M10, N14 | M8, M9 | N8, N9, N10 | M12 |
| M5 per-site check | M3 | | M6 | M3 | |
| M6 test inputs | N10 | B2, N13 | M18 | N5 | M9 |
| M7 repair script | N10 | M8 | nit | N14 | M10 |
| M8 derived copies | N11 | M9 | M7 | N11 | M5 |
| M9 alternatives | | | B3 | N12 | |
| M10 overstated claims | | | M5, M12, M13, M17 | N15 | |
| M11 rollout | | M11 | M14 | N13 | M7 |
