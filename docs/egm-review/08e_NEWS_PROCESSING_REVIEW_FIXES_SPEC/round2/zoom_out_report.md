# Round 2, stage 5: zoom-out review

Target: `docs/pipelines/08e_NEWS_PROCESSING_REVIEW_FIXES_SPEC.md` as revised on 15 Nov 2026
(381 lines). Reviewer: `egm:egm-zoom-out`, isolated, told not to read the round 1 reports.

**Result: pass with findings. No Blockers, 2 Majors, 6 Nits.** The three code changes are close
to the smallest that work. The complexity sits in the Fix 1 repair and the multi-site rollout.
The reviewer confirmed every line reference and traced each test headline through the strict
rule. It could not check production counts or timings.

## Major

1. **Rollout step 5 carries an unscoped side task (lines 328-332, 122-129).** "If many are real
   translations, add that language's function words to `_FOREIGN_STOPWORDS` first" has no
   threshold, no test and no entry in "Files changed". The list is shared: editing it changes
   what the strict rule decides for post bodies and summaries on every site
   (`title_translation.py:313`, `:337`; `market_collect.py:314`). Its comments say words were
   left out on purpose to protect English text (`:56-57`). Either make the word-list change part
   of Fix 1 with its own measurement, or make step 5 a stop condition: do not roll out to that
   site, raise it.
2. **The repair is the largest new code and has no goal or alternatives (lines 133-165).**
   - It selects rows of any status, 1,798, when 114 are approved and visible. No reason is
     given for the other 1,680 or so.
   - It reverts about 100 correct translations to make rows "match the strict rule", which is
     not a user outcome. The 100 extrapolates 2 in 28 from one site to seven.
   - Backup, refuse-if-exists, guarded update, `--undo`, `--limit`, random sampling and a
     24-hour ordering rule are heavy for a one-off.
   - Not considered: repair approved rows only, a set small enough to read before running; or
     leave old rows alone. `--undo` is the most speculative part.

## Nit

3. An older guard for the same defect stays unmentioned: `english_fields()` at
   `title_translation.py:337-343` skips the model for a title with no function word over an
   English body. Say whether it stays.
4. Two more texts go stale: the comment at `:50-54` and the `looks_english_text` docstring at
   `:144`. Note what `looks_english()` is still for.
5. `scripts/backfill_english_titles.py` calls itself a one-off, and the spec argues re-running
   it is dangerous. Say why it is kept in sync and not retired.
6. Fix 3's "keep the single `try`", "`is None`", log text and test construction recipe are below
   spec altitude. The route already builds `AutomatedIngestService(db)` at `:2799`.
7. Five backlog items sit in a fix spec (lines 351-372). Move them out and keep a pointer.
8. If `pg_trgm` is taken up later it should replace the `ILIKE` path, not sit beside it.

## Endorsed

Narrowing the model's input in Fix 1 over an output check or a library; rejecting "stop
lowercasing in Auspex" and full-text search in Fix 2; rejecting `max(threshold, floor)` and
failing the run in Fix 3.
