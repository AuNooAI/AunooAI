# Stage 9: implementation readiness

Target: `docs/pipelines/08e_NEWS_PROCESSING_REVIEW_FIXES_SPEC.md` (full file), 15 Nov 2026.
Reviewers: `egm:egm-implementation-readiness` and `egm:egm-codebase-details`, each isolated from
the session and from CLAUDE.md, judged against the implementation-readiness standard. The style
reviewer was not run again: it read the same full file in Stage 7 and the spec has not changed.
Neither reviewer could query the database.

| Reviewer | Blockers | Majors | Nits |
|---|---|---|---|
| Implementation readiness | 2 | 7 | 6 |
| Codebase details | 1 | 8 | 7 |

**Result: not ready as written.** Fix 2 and Fix 3 need small additions. Fix 1's tests and repair
script leave real decisions to the implementer.

## Blockers

1. **The repair reverts real translations and its gate has no "no-go" branch (lines 107-116).
   [both]** Same finding as Stages 6 and 7. A bulk write to stored rows with the key decision
   left open.
2. **The main regression test cannot fail (line 122). [readiness]** `translate_title()` catches
   every exception (`title_translation.py:217-219`), so "a fake model that raises" passes
   against today's code. Name the mechanism: a fake that records calls, or an assertion on
   `looks_english_text(headline)`.

## Major, new at this stage

3. **A second zero-floor fallback exists and the spec does not mention it. [codebase]**
   `app/routes/keyword_monitor.py:2795-2801` calls `get_min_relevance_threshold()` directly and
   then tests `score >= (group_thr or 0.0)`. When the read returns nothing, every rescored
   article is approved. `automated_ingest_service.py:2082` and `:2103` also fall back to
   `"min_relevance_threshold": 0.0`; not traced whether that value gates anything.
4. **The answer check rejects correct translations more often than the spec implies (lines
   82-84). [codebase]** `_FOREIGN_STOPWORDS` (`title_translation.py:55-72`) holds tokens common
   in English headlines once lowercased: `ces`, `dos`, `la`, `los`, `las`, `el`, `del`, `die`,
   `de`, `von`, `der`, `se`, `es`, `il`. "Toyota unveils solid-state battery at CES" scores 0
   English, 1 foreign, so a correct translation of a Japanese headline is discarded.
5. **The analysis cache can put a rewritten title back (lines 105-116). [codebase]**
   `analyze_content` returns a cached result before it reaches `english_title()`
   (`article_analyzer.py:323-328`), and the ingest service writes `original_title` from it
   (`automated_ingest_service.py:1622-1625`). Stage 8 found the cache expires after 24 hours
   (`app/analyzers/cache.py:15`), which bounds this; the spec should say so.
6. **Fix 3's test helper replaces the function under test. [codebase]**
   `tests/_cdq_ingest_fakes.py:100-120` builds the service and swaps `get_relevance_threshold`
   for a lambda (`:120`). A test that uses it unchanged tests the lambda.
7. **Rollout depends on unstated knowledge (lines 241-249). [readiness]** No restart command, no
   test command, no site list, no rollback for the code. The reason for "restart before repair"
   should be written: the old code would rewrite the restored rows again.

## Major, repeated from earlier stages

8. The two backfill scripts keep the old rule (`scripts/backfill_english_titles.py:88`,
   `scripts/backfill_english_text.py:133`). The first selects exactly the rows the repair
   restores and its docstring calls it "safe to re-run". It is also the template for the repair
   script. [both]
9. The 26 headlines are not in the document, and the repair removes the query's ability to
   return them. [both]
10. The repair script's mechanics are open: whether `--dry-run` is the default, statuses
    included, batch and commit pattern, undo procedure, expected row count. [both]
11. "Groups never reach this function" is wrong; a failed group read returns 0.4. [both]
12. Fix 2 and Fix 3 name no test file. Fix 2's cases belong in `tests/test_query_facade.py`
    (`:170-197`), which runs on real PostgreSQL. [both]

## Nit

- `keyword_monitor_settings.min_relevance_threshold` is `nullable=False, default 0.0`
  (`app/database_models.py:544`). The `None` case is a missing row, not an empty value, and a new
  site legitimately reads a zero floor, which Fix 3 does not change. [codebase]
- `english_fields` has more entry points than "the insert path":
  `database_query_facade.py:514`, `app/tasks/rss_feed_monitor.py:875-876`,
  `app/services/market_collect.py:318`, `scripts/restore_social_text.py:199,234`. All reach
  `english_title()`, so the fix covers them. [codebase]
- "56 call sites" is not reproducible: 37 calls through the facade or its wrapper, 6 of them in
  tests. "63 `.like(` calls" is correct. [codebase]
- Line references: `translate_title` is `:196-224`; `_query_terms` is `auspex_tools.py:914-934`
  with the lowercase at `:925` and the search call at `:987-988`; the Fix 3 fallback is at
  `automated_ingest_service.py:2057-2060` and the function starts at `:2037`. [both]
- The rule sends a headline on any tie with an accent, not only with "no English function word"
  (`title_translation.py:161-165`). [both]
- Fix 2 changes seven `.like(` calls: line 5868 and lines 5874-5879. `%` and `_` typed by a user
  stay wildcards, as today. [readiness]
- The module docstring (`title_translation.py:11-22`) will describe the old rule. [both]
- No single list of files created and modified. [readiness]

## Confirmed correct by the codebase reviewer

- `english_title()` has exactly two callers: `title_translation.py:344` and
  `article_analyzer.py:423`.
- The five example headlines and both known misses return True from `looks_english_text`; the
  French Macron headline returns False.
- The `LIKE` conditions, the `0.0` fallback and its warning text, `RELEVANCE_FLOOR = 0.4`, the
  RSS "0 = skip filtering" setting, and the `RERANK_ENABLED` default.
- `article_visibility.py` imports only SQLAlchemy at top level, so the ingest service can import
  it safely.
- No migration is needed.
