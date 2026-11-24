# Round 2, stage 9: implementation readiness

Target: `docs/pipelines/08e_NEWS_PROCESSING_REVIEW_FIXES_SPEC.md` as revised on 15 Nov 2026.
Reviewers: `egm:egm-implementation-readiness` and `egm:egm-codebase-details`, each isolated and
told not to read the round 1 reports. The style reviewer ran once, in stage 7.

| Reviewer | Blockers | Majors | Nits | Round 1 |
|---|---|---|---|---|
| Implementation readiness | 0 | 6 | 7 | 2, 7, 6 |
| Codebase details | 0 | 9 | 9 | 1, 8, 7 |

**No Blockers.** The application code changes for Fix 1 and Fix 2 can be written now. The weak
part is Fix 3: the spec never lists the callers of `get_relevance_threshold()`, and three of its
statements about them are wrong. The repair script, the per-site rollout and one backfill edit
also leave decisions open.

## What each caller of `get_relevance_threshold()` does

The function is at `app/services/automated_ingest_service.py:2037-2060`. Traced by the codebase
reviewer.

| Caller | Gets 0.0 today (a read raised) | Gets `None` today (settings row missing) | If the function raised |
|---|---|---|---|
| `:534` hybrid scoring, when no floor was passed in | every scored article is "relevant" | `score >= None` raises, caught at `:600`, falls back to scoring every article with the language model only | caught at `:600`, same fallback |
| `:841` progress counter | every result counted relevant; statistics only | raises, caught at `:917`, the progressive run ends | same as `None` |
| `:1143` the main gate (value reused at the final gate) | every article passes both gates and a floor of 0.0 is stored on the row | `relevance_accepted()` (`:104-115`) returns False; everything without an engine accept is rejected. **Fails closed.** | caught at `:1199`; the article is saved as `relevance_check_failed` with no scores and retried. The run continues. |
| `:1746` version key for the saved-rejections ledger | nothing is rejected, so nothing is recorded | harmless | caught at `:1949`; **the whole batch is dropped** |
| `market_post_relevance.py:323` | 0.0 is cached for the life of the scorer; every post is accepted for the rest of the run | cached `None`; accepted only by an engine | caught at `:348`; that post is unread; the scorer stays half-loaded with floor `None` |
| `brand_ingest_hooks.py:77` | topic scorer says relevant | raises, caught at `:94`, "unavailable" | caught at `:94`, "unavailable" |
| `routes/keyword_monitor.py:2795-2801`, its own copy | not applicable | `(group_thr or 0.0)`: every rescored article approved | today a failed read is caught at `:2802` and no verdict is written |

## Major

1. **The missing-row case is the opposite of the problem statement (lines 249-252, goal 3).
   [codebase]** Today it rejects everything at the main gate, pays for a model score per
   article, ends the progressive run and makes brand scoring unavailable. Only the rescore route
   treats it as zero. The fix turns all of these into a 0.4 floor without saying so.
2. **A fallback floor of 0.4 can write rejections that outlast the fault (lines 265-274).
   [codebase]** `:1746` and `:1143` read the floor separately. If the batch read succeeds (0.25)
   and an article read fails (0.4), an article scoring 0.3 is rejected and written to the
   saved-rejections ledger (`:1183-1186`) under the key for 0.25. Later healthy polls return
   "already rejected" (`:1120-1132`) for up to 30 days. Today's 0.0 fallback cannot do this,
   because it never rejects. The scorer at `market_post_relevance.py:323` holds 0.4 for its
   whole run.
3. **"Fail the run" is rejected on a premise the code contradicts (lines 287-288). [codebase]**
   A raise at the main gate does not stop ingest; it lands in the existing "decision
   unavailable" path and is retried. Raising is unsafe at other callers: `:1746` drops the
   batch, `:841` ends the progressive run. The choice has to be made per caller.
4. **The rescore route change alters behaviour the spec does not mention (lines 254-256,
   269-270). [both]** A failed read writes no verdict today. After the change it writes one at
   0.4. Untested.
5. **The "one-word change" crashes `scripts/backfill_english_titles.py` (line 109). [both]**
   Line 27 imports `looks_english` and not `looks_english_text`. Its docstring (`:3-4`) also
   names the loose rule.
6. **`scripts/backfill_english_text.py:133` is mischaracterised (lines 101-103). [codebase]** The
   loose rule there does not decide a model call. Switching it would leave a post with a
   translated body and an untranslated title, and move the script away from the live path
   (`title_translation.py:331`).
7. **The repair script leaves choices open and has no tests (lines 141-156). [both]** Whether a
   dry run needs `--backup`; the `--undo` guard; no forward guard on `title`; commit
   granularity; whether `--days` carries over. No test for selection, the refuse-if-exists rule,
   the conditional update or the undo.
8. **The Fix 2 tests can break their neighbours and pass for the wrong reason (lines 233-238).
   [both]** A new row left in the shared topic breaks exact-set assertions (`:170-179`,
   `:195-200`). The helper builds `summary` from the URI, so a URI containing "sekoia" passes
   before the fix. `tags` must be a list; a bare string becomes single-letter patterns.
9. **The Fix 3 test plan is incomplete (lines 292-300). [both]** A service built with `__new__`
   has no `logger`. Missing: the site read raising, a call with no topic, a configured zero.
10. **Per-site rollout leaves a judgement and an unspecified code change to the operator (lines
    328-332). [both]** "Many" has no number. Some sites may run an older ingest service whose
    function takes no topic (comments at `brand_ingest_hooks.py:68-70`,
    `market_post_relevance.py:324-333`), so "Fix 3 is copied with it" may not be a straight
    copy.
11. **No phasing, and rollback is under-specified (lines 319-323, 334-335). [readiness]** One
    commit for three independent fixes means backing out Fix 1 on one site removes the other
    two. If the code is reverted while repaired rows stand, the old rule sends them to the model
    again; say which comes first.

## Nit

- Logging at error per call gives two or more error lines per article in an outage; the facade
  already logs each failed read (`database_query_facade.py:166`). [codebase]
- The route already builds `AutomatedIngestService(db)` per article at `:2799`; reuse it.
  [both]
- `app/routes/keyword_monitor.py:190` has a third fallback for the same setting, 0.39, used for
  statistics. [codebase]
- `english_fields()` has three call sites: `database_query_facade.py:514`,
  `market_collect.py:318`, `scripts/restore_social_text.py:199,234`. All inherit the fix.
  [codebase]
- More stale text in `title_translation.py`: `:50-54`, `:144`, `:339-342`. [both]
- 31 non-test call sites of `search_articles` plus 5 test calls. The keyword test is at lines
  182-184. [codebase]
- `looks_english()` also returns True for an empty title; "only if" overstates. [codebase]
- The fake model's interface, the log text for the `None` case, and the docstring wording are
  not given. [readiness]

## Confirmed correct

Both reviewers traced all eleven Fix 1 test headlines through the strict rule by hand; each
lands as the spec says. All `title_translation.py`, `search_articles()`, Auspex and
`article_visibility.py` references match. `app/database.py:1810` delegates to the facade, so
there is no second copy of the search to change. The linked specs and scripts exist.
