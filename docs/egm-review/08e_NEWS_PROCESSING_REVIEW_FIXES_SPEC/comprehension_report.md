# Stage 6: comprehension review

Target: `docs/pipelines/08e_NEWS_PROCESSING_REVIEW_FIXES_SPEC.md` (full file), 15 Nov 2026.
Reviewer: `egm:egm-comprehension`, isolated from the session and from CLAUDE.md. The question it
answers: could someone who has never seen this work build it from the document alone?

**Result: not yet. 2 Blockers, 9 Majors, 5 Nits.** The code citations it checked are accurate.
It did not verify the measured figures.

## Blockers

1. **The repair's go/no-go rule will trip, and the spec gives no next step (lines 109-116).**
   The script reverts every row whose original passes `looks_english_text()`. The spec's own
   Italian and Norwegian examples pass that test, so their real translations are reverted. The
   spec says to run "only if no pair in the sample is a real translation" and does not say what
   to do when one is. A sample of 50 from up to 1,798 rows also cannot show none exist.
2. **The test fixture is not in the document (lines 122, 51).** The test needs "the 26 damaged
   English headlines". Five are listed. The rest are the output of a query over a rolling 14-day
   window, and the repair itself clears `original_title` on those rows, so the query will stop
   returning them. Put the 26 strings and the 2 real translations in a checked-in fixture.

## Major

3. **Fix 3's statement about groups is wrong (lines 201-202, 208).** Feed floors are passed in
   and bypass the function. Group floors are read inside it
   (`automated_ingest_service.py:2052-2055`). "Returns nothing" must mean `None`, or a group
   floor of 0 becomes 0.4.
4. **Fix 3's failure cases are underspecified (lines 187-190, 199-200).** One `try` wraps both
   lookups, so a failed group lookup skips the site-wide one. The spec does not say whether that
   case should then try the site value. An empty settings row returns `None` today and logs
   nothing; the spec does not say whether the new error line fires for it.
5. **"So the health alerts see it" names no alert (lines 200-201).** The health scripts match on
   journal text. The log message text is not specified.
6. **"Both callers go through `english_title()`" is incomplete (lines 69-70).**
   `scripts/backfill_english_titles.py:88`, `scripts/backfill_english_text.py:133` and
   `app/services/market_assessment.py:1270-1271` also use `looks_english()`. The two scripts
   could reintroduce the damage.
7. **The answer check's behaviour and cost are not stated (lines 82-84).** No log line is
   specified for a rejected answer. A correct English answer with an accented name and no listed
   English function word ("Zürich Insurance Q3 Results") is dropped. The check does not stop an
   invented English headline.
8. **The repair script's contract is incomplete (lines 107-116).** Missing: how the site is
   chosen, how `--sample N` relates to the sample of 50, which `ingest_status` values are
   included, transaction behaviour, how the CSV is used to undo, and the expected row count
   under the rule the script uses (1,798 is the count for the ASCII rule).
9. **Downstream copies of the damaged title are not addressed (lines 105-116).** The analysis
   cache stores the translated title (`article_analyzer.py:435-437`). The spec is silent on that
   cache, embeddings, title-based duplicate links and published pages.
10. **Fix 2's tests do not name the database (lines 177-181).** `LIKE` ignores case for ASCII on
    SQLite, so on a SQLite fixture the tests pass before the fix. The existing tests are not
    named.
11. **Terms the reasoning relies on are undefined or unlinked.** "Auspex", "the facade",
    "keyword group", "approved", "the usual rule for fixes", "when ingest is between runs"
    (`scripts/restart_when_quiet.sh` exists and is not referenced), and the service log command
    for the 30-day check.

## Nit

12. The description of `looks_english_text` is slightly off (lines 78-79): the accent rule
    applies whenever the English and foreign counts tie.
13. Test inputs are missing (lines 123-126): the German and Japanese headlines and the fake
    model's answers, which must themselves pass the new check.
14. The Fix 2 timing is for two columns; the query searches six. The table does not say which
    columns produced 17/317.
15. Two of the linked specs are in `docs/`, not "this folder". WP6c, WP6d and WP7 are not tied to
    `08_INGEST_FIX_SPEC.md`.
16. Terms in the closing sections are undefined: "fallback model", "Jev shadow score",
    "reranker", "market topics", "the title rule", "relevance test set", and who Oliver is.
