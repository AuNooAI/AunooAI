# Stage 5: zoom-out review

Target: `docs/pipelines/08e_NEWS_PROCESSING_REVIEW_FIXES_SPEC.md` (full file), 15 Nov 2026.
Reviewer: `egm:egm-zoom-out`, isolated from the session and from CLAUDE.md.

**Result: no Blockers, 4 Majors, 7 Nits.** The reviewer confirmed the spec's file and line
citations against the checkout. It could not re-run the database measurements.

## Major

1. **Fix 1 leaves a second path to the same damage (spec lines 69-74).**
   `scripts/backfill_english_titles.py:88` and `scripts/backfill_english_text.py:133` still
   decide with the old `looks_english()` and send headlines to the model with their own prompt.
   A re-run after the fix would rewrite English headlines again. The spec should route the
   scripts through `english_title()` or say they are retired.
2. **The repair's go/no-go test contradicts the rule it applies (lines 109-116, 90-98).** The
   repair reverts every row whose original passes `looks_english_text()`. The spec itself shows
   real Italian and Norwegian translations pass that rule (2 of 28, about 7%). A 50-row sample
   will usually contain one, so the gate "no real translation in the sample" fails by design.
   The spec should accept the loss in words or use a narrower selector.
3. **The evidence for Fix 1 is from one site, and rollout copies it to all (lines 76-81, 96-98,
   248-249).** The "32 instead of 1,826" and "two misses in 14 days" figures are from bugfixing,
   which is mostly English. A site that collects German would lose headline translations at a
   rate nobody has measured. Add a per-site measurement before copying.
4. **Fix 3 misstates how group floors reach the function (lines 199-208).** The group floor is
   read inside `get_relevance_threshold()` (`automated_ingest_service.py:2052-2055`), in the
   same `try` as the site-wide read. With the proposed fallback, a failed read applies 0.4 to a
   group configured at 0.25. Also, an empty settings row makes the function return `None`
   today, not `0.0`.

## Nit

5. The answer check rejects some good English answers, because `looks_english_text()` counts
   "de", "la", "las", "el", "en" as foreign ("Las Vegas casino hit by ransomware"). It also does
   not catch an invented English headline for a title that still reaches the model.
6. The Fix 2 timing was measured on a two-column `ILIKE`; the real condition spans six columns.
7. "So the health alerts see it" (line 200): no alert that keys on error-level log lines was
   found.
8. The trigram follow-up is more detail than deferred work needs.
9. "Open question for Oliver", "Seen while measuring" and the build-time estimates are outside
   the three fixes.
10. Tests and the repair script could extend existing files
    (`tests/test_ingest_translation_and_collectors.py`, `scripts/backfill_english_titles.py`).
    `--sample N` duplicates the fixed sample of 50.
11. After Fix 1 the module docstring and `looks_english()` describe a rule the headline path no
    longer uses; `looks_english()` keeps one caller (`market_assessment.py:1270`). The spec does
    not say whether `duplicate_of` links or embeddings need a refresh after titles are restored.
