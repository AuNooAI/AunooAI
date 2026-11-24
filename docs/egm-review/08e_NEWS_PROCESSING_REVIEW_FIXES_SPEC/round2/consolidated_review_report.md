# Consolidated review, round 2: three fixes from the news and social processing review

Target: `docs/pipelines/08e_NEWS_PROCESSING_REVIEW_FIXES_SPEC.md` as revised on 15 Nov 2026
after round 1. Mode: all five stages, run without check-ins. The spec was not edited during
this round. Round 1 reports are one folder up.

## Verdict

**Fix 1's code change and Fix 2 are ready to build. Fix 3 is not.** The round raised one
Blocker, against the repair script's description, down from seven in round 1. On Fix 3: its description of today's behaviour is wrong in two places, and the
fallback it proposes can write rejections that last 30 days. The repair script and the per-site
rollout still leave decisions open, and the reviewers' answer to both is to make them smaller.

| Stage | Reviewer | Blockers | Majors | Nits | Round 1 blockers |
|---|---|---|---|---|---|
| 5 | Zoom-out | 0 | 2 | 6 | 0 |
| 6 | Comprehension | 1 | 11 | 9 | 2 |
| 7 | Design, structure, style | 0 | 15 | many | 3 |
| 8 | Zoom-out, second pass | 0 | 5 | 7 | 0 |
| 9 | Implementation readiness, codebase details | 0 | 11 | 8 | 2 |

Counts for stages 7 and 9 are after merging duplicates. Every reviewer was a registered
`egm:egm-*` agent with no conversation history and no CLAUDE.md, told not to read round 1. None
could query the database, so the row counts and timings rest on the author's measurements.

**What round 1 fixed.** The repair gate that could not pass, the test that could not fail, the
answer check, the missing alternatives for Fix 2 and Fix 3, and the count that did not add up
are no longer raised. Two reviewers hand-traced all eleven Fix 1 test headlines and every code
reference they checked is accurate.

## Actions, most important first

### A1. Fix 3: replace the fallback floor, or drop the fix

The spec says a failed read lets everything in, and proposes returning 0.4. The caller trace in
`implementation_readiness_report.md` shows three problems.

- **A missing settings row fails closed today.** `relevance_accepted()`
  (`automated_ingest_service.py:104-115`) returns False for a `None` floor, so the main gate
  rejects. The spec's change would turn that into accept-at-0.4 for good.
- **A 0.4 fallback can poison the saved-rejections ledger.** The batch and each article read the
  floor separately (`:1746`, `:1143`). If the first succeeds at 0.25 and the second falls back
  to 0.4, an article scoring 0.3 is rejected and saved under the key for 0.25. Healthy runs then
  skip it for up to 30 days. Today's 0.0 fallback never rejects, so it cannot do this.
- **The rescore route does not have "the same fault".** A failed read there writes no verdict
  today. The change would make it write one at 0.4.

Reviewers split on the remedy. Stage 8 said delete the `try/except` so the function raises: the
main gate already files such an article as `relevance_check_failed` and retries it (`:1199-1222`).
The stage 9 trace shows a raise is safe at the main gate but drops the whole batch at `:1746`
and ends the progressive run at `:841`.

**Recommended.** Make the raise apply to the main gate only: the gate at `:1143` asks for the
floor in a way that raises on a failed read, and every other caller keeps today's behaviour.
That meets goal 3 through a path that already exists, writes no guessed verdict, and touches no
other caller. Leave the missing-row case and the rescore route alone and describe them
correctly. Dropping Fix 3 is the fallback choice: no occurrence was found in 30 days.

Raised by: stages 6, 7, 8, 9.

### A2. Repair approved rows only

- The repair selects rows of any status, about 1,798, when 114 are approved and visible. No
  reader outcome is given for the rest, and they are the only reason for `--limit`, the random
  sample and `--undo`.
- 114 rows can be printed in full. The dry run prints each as a JSON line; saved to a file, that
  is the backup. Keep the guarded update. Drop `--undo`, `--limit` and the sample.
- At the 2-in-28 rate about 8 of the 114 are real translations. The operator reads the list
  before running, so it is a decision, not an estimate.
- This answers the one Blocker of the round (stage 6: the script's contract is incomplete) by
  removing most of the contract.
- Say in one sentence whether the 114 rows are re-embedded. Vector search returns the title held
  in the index (`auspex_tools.py:972-977`), so Auspex may keep showing an invented headline.

Raised by: stages 5, 6, 7, 8, 9.

### A3. Make the per-site step a stop condition, and separate the fixes

- Remove "add that language's function words". The word list is shared with post bodies and
  summaries on every site, and its comment records words left out on purpose.
- For Fix 1 on each site: copy the repair script alone (it needs only `looks_english_text`,
  which the sites have), dry-run it, and if the list holds real translations beyond a number
  Oliver sets, do not roll Fix 1 out there. jabra collects German news and is the likely case:
  "Jabra stellt neue Headsets vor" has no listed function word.
- Fix 2 does not depend on language and goes to every site.
- One commit per fix, so Fix 1 can be held back or reverted on one site without the others.
- Check before copying Fix 3 that the site's ingest service has the same function signature;
  comments in the code say some sites ran an older one.

Raised by: stages 5, 6, 7, 8, 9.

### A4. Correct three statements and one crash

- **`scripts/backfill_english_titles.py`** needs its import changed at line 27 as well as the
  call at line 88, or it raises `NameError`.
- **Drop `scripts/backfill_english_text.py` from Fix 1.** Line 133 does not send a title to the
  model, and changing it would leave posts with a translated body and an untranslated title.
- **"Accented headlines are sent as before" is false.** An accented English headline with more
  English function words is no longer sent.
- **Goal 1 is absolute and the design is not.** "Los Angeles…", "El Salvador…" and "Nestlé
  appoints…" still reach the model. Reword the goal, read the 32 headlines still sent and state
  how many are English, and give rollout step 4 a countable pass condition.

Raised by: stages 6, 7, 8, 9.

### A5. Keep Fix 2 as plain `ILIKE`, and add one count

Stage 7 proposed ignoring case only for lowercase terms. Stage 8 showed that would break goal 2
and the spec's own test, and that Auspex already searches `%soc%` today: it matches "social" and
misses "SOC". Add the rows matched by "SOC" with `LIKE` and with `ILIKE`, so the effect on the
search box is a number.

Fix 2's tests need three clauses: the new row uses its own topic or is deleted; its URI does not
contain the search word (the helper builds `summary` from the URI); `tags` is passed as a list.

Raised by: stages 6, 7, 8, 9.

### A6. Smaller edits

- Add a three-line "Fix 1: alternatives" section: accept an answer only if English; require
  shared names; a language library. Each with its reason.
- Name the mechanism behind the 24-hour wait or delete the rule. Nobody could trace which path
  writes a cached title back to a stored row.
- Fix "the same 20,000 items" (the earlier sample is 17,366) and give the `lingua` error count.
- One sentence on what "bugfixing", "production data" and "the live server" refer to.
- The fake model's answer must differ from its input.
- Update the stale comments at `title_translation.py:50-54`, `:144`, `:339-342`.
- The keyword test is at lines 182-184; there are 31 non-test call sites of `search_articles`.

## Declined, with the reason

| Request | From | Why not |
|---|---|---|
| Smart-case matching for Fix 2 | Stage 7 | Breaks goal 2; adds a mode a search-box user cannot see. |
| An output check or shared-names guard for Fix 1 | Stage 7 | The second mechanism the spec declines; German capitalises every noun. List it under alternatives. |
| Keep the last floor read | Stage 7 | Caching with no proven need. |
| Tests for the repair script, the backfill edit and the rescore route | Stages 7, 9 | The repair shrinks to a printed list and a guarded update; the route change is removed by A1. |
| A full command-line contract for the repair | Stages 6, 9 | Removed by A2. |
| A consistent home for risks; definitions for every term | Stages 6, 7 | Polish. Define `RELEVANCE_FLOOR` only if A1 keeps it. |
| Fix the four case-sensitive topic listing functions | Stage 7 | A separate defect; note it under open items. |
| Move the five open items out of the spec | Stage 5 | They are the author's findings for the product owner and take 20 lines. |

## Traceability

| Action | Stage 5 | Stage 6 | Stage 7 | Stage 8 | Stage 9 |
|---|---|---|---|---|---|
| A1 Fix 3 | N6 | M4, M5, M6 | M1, M2, M3 | M1 | M1, M2, M3, M4, M9 |
| A2 repair scope | M2 | B1, M12 | M5 | M2 | M7 |
| A3 per-site step | M1 | M10 | M5, M8 | M3 | M10, M11 |
| A4 corrections | N5 | M2, M9 | M4, M7 | M5, N6 | M5, M6 |
| A5 Fix 2 | N8 | M7 | M6 | M4 | M8 |
| A6 smaller edits | N3, N4 | M3, M8, M11 | M10 to M15 | N7 to N11 | nits |
