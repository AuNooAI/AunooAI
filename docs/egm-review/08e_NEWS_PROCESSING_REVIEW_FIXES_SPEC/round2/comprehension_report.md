# Round 2, stage 6: comprehension review

Target: `docs/pipelines/08e_NEWS_PROCESSING_REVIEW_FIXES_SPEC.md` as revised on 15 Nov 2026.
Reviewer: `egm:egm-comprehension`, isolated, told not to read the round 1 reports.

**Result: not yet. 1 Blocker, 11 Majors, 9 Nits** (round 1: 2, 9, 5). The three code changes are
small and mostly unambiguous. The gaps are in the new repair script, the rollout order and the
test set-up.

## Blocker

1. **The repair script's contract is incomplete and contradicts the rollout (lines 141-156,
   324-325, 334-335).** It is the only new program and it rewrites stored rows. Left to guess:
   - whether a dry run needs, writes or ignores the `--backup` file (line 150 calls it required;
     rollout step 3 dry-runs first and adds `--backup` after);
   - whether `--undo` restores a row only if it is still in the repaired state;
   - whether `--days` exists (the model script has it, defaulting to 30; 1,798 is all-time);
   - what "`--dry-run` as an explicit flag" means for the default;
   - commit granularity and behaviour on a failed update;
   - the final report of rows updated and rows skipped, and what `--limit` cuts.

## Major

2. **Goal 1 is absolute, but the strict rule still sends some English headlines (lines 47,
   107-108, 326-327).** "Las Vegas…", "Tour de France…" and "Nestlé…" still go to the model,
   because `las`, `de`, `la`, `el`, `en` are in the foreign list and an accent breaks a tie. The
   spec does not say how many of the 32 still sent are English, so rollout step 4 has no pass
   condition.
3. **Two ordering rules are stated without their mechanism (lines 160-162, 322-323).** Why the
   24-hour wait: which code path re-reads the cache for a stored row? Why restart before the
   repair: the only re-processing path the spec names is a manual script run, which a restart
   does not affect.
4. **`RELEVANCE_FLOOR` is not defined and is easy to confuse with the site setting (lines
   265-266, 26).** Both are 0.4 on bugfixing. The constant's comment
   (`article_visibility.py:47-50`) calls it the reader-side floor for legacy rows. Say why it is
   the right ingest fallback and that it is 0.4 on every site whatever that site's setting.
5. **The log requirement cannot be met for the `None` case (lines 267-268).** The existing
   message ends in an exception, and a missing row has none. Give the exact text for each case.
6. **The Fix 3 test set-up is missing prerequisites (lines 292-300).** `__new__` skips the
   constructor that sets `self.logger` (`automated_ingest_service.py:331`), and the fallback now
   logs. The cases do not say a topic is passed; without one the group lookup is never called.
   No case covers the site lookup raising, or the route change.
7. **The Fix 2 test can break its neighbours (lines 233-238).** The file uses module-scoped rows
   and exact-set assertions on one topic (`:170-179`, `:195-200`). A new row left there fails
   them. Say which topic, that the row must pass the readable rule, and that it is deleted
   afterwards. The cited lines are 182-184.
8. **The fake model's interface is not stated (lines 169-184).** It is passed as
   `english_title(title, ai_model=fake)` and must expose `generate_response(messages)`. Its
   answer must differ from the input, or the "Sent" cases return no original. "Its answer is
   stored" is loose: `english_title()` returns a pair and stores nothing.
9. **The second script change is described inaccurately (lines 102-103, 109-112).**
   `scripts/backfill_english_text.py:133` does not send a title to the model. It uses the loose
   rule to decide whether to replace a title with one cut from the translated summary. The
   stated reason covers only the titles script. Both scripts also need their import line
   changed (`:27`, `:31`).
10. **Rollout step 5 assumes unstated procedure (lines 328-332).** The repair script is new
    code, so it must be copied first on its own. "Copied", "many" and who decides are undefined.
    Adding function words is a further code change with no scope or test.
11. **The environment is confusing to a fresh reader (lines 3-5, 11-12, 222).** The site is
    "bugfixing (database `test`)" yet defects were "measured in production data" on "the live
    server". The relation between the named sites is not explained.
12. **The repair's row set is not the set the numbers describe (lines 135-138, 145-146).** 1,798
    and "about 100" come from an ASCII filter. The script selects by the strict rule and
    `original_summary IS NULL`, which adds accented English originals and drops ASCII originals
    with foreign function words. No expected count is given for the real selection.

## Nit

- State the strict rule's key consequence outright: a Latin-script text with no listed function
  word and no accent counts as English. That is the whole mechanism of Fix 1.
- "17 of 317" is raw `LIKE` on two columns; the function matches six and applies the readable
  rule, so its real numbers differ.
- "The same 20,000 items" has no antecedent; the earlier sample is 17,366.
- Undefined terms: topic, AI analysis step, vector index, future signal, service journal,
  recorded floor, service user, the site's tree, market topics.
- `--max 30` is not explained.
- The replacement comparison in the rescore route is not written out; say the surrounding
  `try/except` stays.
- "Not refreshed" for embeddings and duplicate links does not say what is visible.
- Rollback does not give the order of `--undo` and the code revert.
- "Seven `.like(` calls" should be reconciled with "line 5868 and lines 5874-5879" once.
