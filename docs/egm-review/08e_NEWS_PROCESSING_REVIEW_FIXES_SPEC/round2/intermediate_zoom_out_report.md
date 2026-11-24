# Round 2, stage 8: intermediate zoom-out review

Target: `docs/pipelines/08e_NEWS_PROCESSING_REVIEW_FIXES_SPEC.md` as revised on 15 Nov 2026.
Reviewer: `egm:egm-zoom-out`, isolated, given the three round 2 reports and four open design
questions.

**Result: pass with findings. No Blockers, 5 Majors, 7 Nits.** Most of what stages 6 and 7 ask
for is detail on the repair script and on Fix 3's fallback. Shrinking those two parts removes
about half the requests. Fix 1's code change and Fix 2 stay as they are.

## Verdicts on the four open questions

| Question | Verdict |
|---|---|
| Stored-row repair | Approved rows only. No `--undo`, `--limit` or random sample. |
| Fix 3 | Reduce it to "stop swallowing the failed read". Dropping it is second best. The spec's current design is the worst of the three. |
| Fix 2 | Plain `ILIKE`. |
| Rollout step 5 | A per-site stop condition for Fix 1 only. No word-list change in this spec. Fix 2 and Fix 3 go everywhere. |

## Major

1. **Reduce Fix 3: delete the `try/except` so a failed read raises
   (`automated_ingest_service.py:2051-2060`).**
   - The gate already handles a raise. The call at `:1143` sits in the `try` opened at `:1136`;
     its `except` at `:1199-1222` files the article as `relevance_check_failed` with null
     scores, and `app/tasks/enrichment_retry_sweep.py:46` retries that state. No lasting 0.4
     verdict, no ledger entry, no unmarked reject.
   - The facade read does raise (`database_query_facade.py:165-171`).
   - What falls away: the `RELEVANCE_FLOOR` fallback (a reader-side constant that would override
     a group set at 0.25); the missing-row branch (ingest fails closed today, so leave it and
     correct lines 249-252); the rescore route change (a raised read is already skipped at
     `keyword_monitor.py:2802`); the new test file. One test remains: the lookup raises, the
     call raises.
   - Three callers to check first: `market_post_relevance.py:322-323` sets `self._svc` before
     reading the floor, so a raise leaves `_threshold` as `None` for the object's life (swap the
     two lines); `automated_ingest_service.py:1746` (a raise fails the batch under the `try` at
     `:1729`; the `except` was not read); `:841` (reads the floor once per result for a counter).
   - The spec's rejection of "fail the run" does not apply: on the main path the article is
     deferred and retried, not lost.
2. **Repair approved rows only.**
   - Not "no repair": invented headlines are visible to readers on approved rows.
   - Not all statuses: no reader outcome for the other 1,680 or so, and they are the only reason
     for `--limit`, the random sample and `--undo`.
   - About 114 rows on bugfixing can be printed in full. The dry run prints each as a JSON line
     of `uri`, `title`, `original_title`; redirected to a file, that is the backup. Keep the
     guarded `WHERE … AND original_title = :o`. Drop `--undo`.
   - Still to settle: about 8 of 114 real translations are reverted at the 2-in-28 rate, and the
     operator reads the list first. Vector hits return the title held in index metadata
     (`auspex_tools.py:972-977`), so say in one sentence whether those rows are re-indexed.
3. **Make rollout step 5 a stop condition for Fix 1.** No word-list change here: the list is
   shared with bodies and summaries and its comment records words left out on purpose. Fix 2 and
   Fix 3 go to every site ungated. For Fix 1, dry-run the repair on each site first; if it holds
   real translations beyond a number Oliver sets, do not roll Fix 1 out there and raise it. The
   repair script imports only `looks_english_text`, which the sites already have, so that one
   file can be copied and dry-run before the code change.
4. **Keep Fix 2 as plain `ILIKE`.** Auspex detects an acronym at `auspex_tools.py:928` but
   appends the lowercased word at `:932`, so "SOC" already searches `%soc%` today: it matches
   "social" and misses "SOC". Plain `ILIKE` adds the real hits and no new false ones. Auspex's
   keyword hits go to the reranker (`:946-951`). The smart-case variant would break goal 2 and
   the spec's own test: "SEKOIA" would stop finding "Sekoia raises funding". One count would
   close the point: rows matched by "SOC" with `LIKE` and with `ILIKE`.
5. **Three factual corrections whatever is decided.**
   - Lines 249-256: the missing-row case and the route's "same fault" are described wrongly.
   - Line 129: "accented headlines are sent as before" is false.
   - Lines 102-103, 109-112: `scripts/backfill_english_text.py:133` does not send a title to the
     model. Drop that file from Fix 1. The change in `scripts/backfill_english_titles.py:88`
     stays.

## Nit

6. Reword goal 1 to what the design delivers; give step 4 a countable pass condition; read the
   32 headlines still sent and state how many are English.
7. A "Fix 1: alternatives" section is worth three lines. Building any of its options is not.
8. No tests needed for the backfill edit or the rescore route.
9. Test set-up detail belongs to the implementer. Keep two clauses: the fake's answer differs
   from its input, and the new row uses its own topic.
10. Name the mechanism behind the 24-hour wait or delete the rule.
11. One sentence on what "bugfixing", "production data" and "the live server" refer to. Fix "the
    same 20,000 items".
12. Decline: the list of undefined terms, a consistent home for risks, exact log wording,
    rollback ordering, "keep the last floor read", and the four case-sensitive topic listing
    functions (a separate defect).

## The spec after these changes

| Fix | Change |
|---|---|
| Fix 1 | One call in `english_title()`, the docstring, one call in `scripts/backfill_english_titles.py`, a short approved-only repair script |
| Fix 2 | Seven `.like(` to `.ilike(` in `search_articles()`, unchanged |
| Fix 3 | Remove one `try/except`, swap two lines in `market_post_relevance.py`, one test |
