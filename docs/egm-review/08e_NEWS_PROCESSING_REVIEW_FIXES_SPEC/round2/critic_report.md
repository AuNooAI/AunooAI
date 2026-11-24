# Round 2, stage 7: critic review

Target: `docs/pipelines/08e_NEWS_PROCESSING_REVIEW_FIXES_SPEC.md` as revised on 15 Nov 2026.
Reviewers: `egm:egm-design`, `egm:egm-structural`, `egm:egm-style`, each isolated and told not to
read the round 1 reports.

| Reviewer | Blockers | Majors | Nits | Round 1 |
|---|---|---|---|---|
| Design | 0 | 6 | 6 | 2, 9, 6 |
| Structure | 0 | 5 | 7 | 1, 6, 8 |
| Style | 0 | 9 | 20 | 0, 6, 18 |

**No Blockers.** The design reviewer still calls the spec not ready to build: Fix 1 has no
alternatives section, and Fix 3 misdescribes today's behaviour in one case.

## Major: substance

1. **Fix 3 misdescribes the missing-row case, and the fix flips it (lines 249-252, 265-268).
   [design]** With a `None` floor, `relevance_accepted()`
   (`automated_ingest_service.py:104-115`) does `float(threshold)`, catches the error and
   returns False. Ingest today rejects every article that lacks an engine accept: it fails
   closed, not open. Only the rescore route's `or 0.0` accepts everything. Fix 3 would turn a
   site with no settings row from reject-nearly-all into accept-at-0.4, for good, with an error
   log on every call. Rollout copies it to six sites without checking the row exists.
2. **The rescore route does not have "the same fault" (lines 254-256, 269-270). [design]** A
   read that raises is caught by the surrounding `except` and no verdict is written. Only the
   missing-row path reaches `or 0.0`. After the change, a failing read writes a verdict at 0.4
   where it wrote nothing before. No test covers the route.
3. **Fallback decisions are lasting and unmarked (lines 272-274, 283-288). [design]** Articles
   rejected under the fallback are stored as `filtered_relevance` with a recorded floor of 0.4.
   Nothing marks them, nothing re-scores them, and a decision ledger replays earlier verdicts
   (`:1130-1132`). `market_post_relevance.py:323` reads the floor once per scorer object. Not
   considered: file the article as `relevance_check_failed`, a state that already exists, is
   never shown and is retried (`:1207`); or keep the last floor read.
4. **Goal 1 is absolute; the design is not, and Fix 1 has no alternatives section (lines 47,
   105-118). [design, structure]** 32 headlines still reach the model and the spec does not say
   how many are English. "Los Angeles…", "El Salvador…" and "Nestlé appoints…" still go. Options
   to reject or adopt in a "Fix 1: alternatives" section: accept an answer only if it is
   English; require shared names between an ASCII input and the answer; use the summary's
   language, as `english_fields()` does at `:337`.
5. **The repair's cost rests on 2 in 28 from one site, and nothing stops a bad run (lines
   122-139, 328-332). [design, style]** 2/28 of 1,798 is 128, and the sample supports anything
   from dozens to hundreds. 1,798 is the ASCII set, not the set the repair selects. The dry run
   is "not a pass or fail", yet step 5 uses "if many" as a gate with no number. On jabra, "Jabra
   stellt neue Headsets vor" has no listed function word: new ones stop being translated and
   stored ones are reverted.
6. **Fix 2 trades acronym precision for recall with no acronym measured (lines 212-218).
   [design]** On this site "SOC" would match "social", "associate" and "society". Results are
   ordered by date with no ranking, so extra matches push real hits off page one. Not
   considered: ignore case only when the term has no uppercase letter, with Auspex keeping the
   case of terms it already detects as acronyms (`auspex_tools.py:928`).
7. **"Accented headlines are sent as before" is false (line 129 against 37-38). [style]** An
   accented English headline with more English function words is no longer sent.
8. **Rollout step 5 holds a second procedure and its order conflicts with steps 1-3 (lines
   328-332). [structure, style]** The repair script is new code; the step does not say how it
   reaches a site before "the code". It does not say whether steps 2-4 repeat per site.
9. **Listed changes with no test (lines 302-313). [structure]** The repair script, the two
   backfill edits and the rescore route.

## Major: wording and traceability

10. "The same 20,000 items" (line 343) has no antecedent; the `lingua` rejection rests on one
    example with no error count. [structure, style]
11. "It should return only real translations" (lines 326-327) cannot be applied; "real
    translation" is not defined. [style]
12. "Relevance floor" means a setting in Terms and a code constant in Fix 3, both 0.4. Add the
    constant to Terms. [style]
13. "That is the safer of the two errors" (line 274) gives no reason. [style]
14. "The model that judges borderline articles" and "the small decision model Jev" (lines 341,
    367) are undefined. [style]
15. Risks have no consistent home: an H3 in Fix 1, a list in Fix 2, a paragraph in Fix 3.
    [structure]

## Nit

- `scripts/backfill_english_text.py:133` does not call the model for the title; the stated
  reason applies only to the titles script. Drop that change or justify it separately. [design]
- Embeddings are built from the title (`vector_store_pgvector.py:114-146`) and vector hits
  return the stored title (`auspex_tools.py:977`), so Auspex may keep showing an invented
  headline for the 114 approved rows. Say whether re-embedding 114 rows is cheap enough. [design]
- `--undo` needs the same kind of guard as the forward update. [design]
- Four listing functions match topic text case-sensitively (`database_query_facade.py:6183`,
  `:6382`, `:6484`, `:6592`), the same class of defect, ruled out with no reason. [design]
- Fix 3's tests omit "site-wide lookup raises". The timing claim gives no run count. One
  sentence on why user-typed `%` and `_` are acceptable. [design]
- Bare `:NNN` references; cross-references by partial title; the pytest command is wrapped
  inside a code span; "same spec" in table rows; long table cells; two "Files changed" rows
  with no Fix number. [structure]
- "Live data", "production data" and "the live server" for bugfixing; "never lets an article in
  at a floor of zero" overstates; "plain ASCII"; "a different job"; "This is the fix"; "made-up
  score"; "too small to read"; "the site holds 12 such labels". [style]
