# Stage 7: critic review

Target: `docs/pipelines/08e_NEWS_PROCESSING_REVIEW_FIXES_SPEC.md` (full file), 15 Nov 2026.
Reviewers: `egm:egm-design`, `egm:egm-structural`, `egm:egm-style`, each isolated from the
session and from CLAUDE.md. Design and structure were judged against the feature-spec standard.
None could query the database, so the spec's counts and timings are unverified by them.

| Reviewer | Blockers | Majors | Nits |
|---|---|---|---|
| Design | 2 | 9 | 6 |
| Structure | 1 | 6 | 8 |
| Style | 0 | 6 | 18 |

Findings below are merged where two reviewers made the same point. The reviewer is in brackets.

## Blockers

1. **The repair reverts real translations and its gate cannot pass (lines 105-116). [design]**
   The repair selects rows whose original passes `looks_english_text()`. The spec's own Italian
   and Norwegian examples pass it. At 2 in 28, about 100 of the 1,798 rows would be good
   translations reverted, and a 50-pair sample would hold 3 or 4, so "run only if none" fails by
   construction. Suggested: a second condition that separates a rewrite from a translation (the
   stored title fails the English check, or the two titles share most of their words), an
   exclusion list, and a stated action when the sample holds a real translation.
2. **The main regression test cannot fail (lines 122, 127-128). [design]** The test uses "a fake
   model that raises if called". `translate_title()` catches every exception and returns `None`
   (`title_translation.py:204-219`), which gives the same result as never calling the model. The
   fake must record calls and the test must assert a count of zero.
3. **Fix 2 and Fix 3 show no alternatives (lines 141-208). [structure, design]** The standard
   fails a spec that proposes one path with no rejected options.
   - Fix 2: stop lowercasing in Auspex; `lower(col) LIKE lower(:kw)`; word-boundary match;
     Postgres full-text search. The trigram index is framed as a follow-up, not an alternative.
   - Fix 3: fail the run; retry; keep the last value read; `max(threshold, RELEVANCE_FLOOR)` as
     `market_post_relevance.py:370` does.
   - Fix 1's rejected options are scattered across three subsections.

## Major

4. **The answer check misses the worst damage and adds a failure (lines 82-84). [design]** An
   invented English headline passes it. That stays possible for every headline that still
   reaches the model, which on a Japanese site is most of them. It also throws away correct
   answers that keep a foreign name: "Banco de España raises rates", "Zürich Insurance acquires
   Müller". Suggested: say so, and reject an answer only when foreign words outnumber English.
5. **The evidence for the new rule measures one direction, with a tool the spec rejects (lines
   61-63, 76-81, 100-103). [design, style]** "A library judged 16 of 1,826 foreign" uses the
   library the spec calls unreliable on short text, and does not name it. Nobody counted how
   many real foreign headlines are among the 1,794 that stop being sent. Suggested: hand-label
   200 of them.
6. **One site's numbers, copied to all sites (lines 248-249). [design]** The module's comments
   mention a Japanese customer site and Turkish vendor posts. Require the reproduce query and a
   dry-run count on each site before enabling. "The usual rule for fixes" is undefined.
7. **The repair ignores what was derived from the damaged title (lines 105-116). [design]** The
   analysis cache holds the rewritten title (`article_analyzer.py:423-437`), so a cache hit
   could write it back. Story links, embeddings and published pages are not mentioned. The
   `original_summary IS NULL` filter also leaves out news rows where both fields were
   translated; count them.
8. **"Speed does not change" is not shown (lines 160-167). [design, style]** The timing is a
   two-column `ILIKE` in one topic. The real query ORs six columns and runs twice per call
   (count, then page), so Auspex's six terms are up to 12 scans. There is no `LIKE` baseline.
9. **Ignoring case makes short searches noisier, and the 56 callers are not looked at (lines
   156-163). [design]** With `%term%` and no case, "US" matches "business" and "AI" matches
   "said". Tag matching loosens the same way, and result counts change for every caller.
   Suggested: classify the callers and give before and after counts for "AI", or make it an
   option.
10. **Fix 3's fallback has unstated effects and one false statement (lines 197-202). [design]**
    One `try` covers both lookups, so a failed group read applies 0.4 to a group set at 0.25,
    and rows rejected in that window may never be re-scored. 0.4 is hard-coded though the site
    value is a setting. "Groups never reach this function" is false. Suggested: separate `try`
    blocks, group then site then constant.
11. **"No occurrence found" covers half the defect (lines 192-195). [design]** An empty settings
    row returns `None` and logs nothing. A caller then evaluates `score >= None`
    (`automated_ingest_service.py:841`), which raises `TypeError`. The spec did not search for
    that.
12. **The counts do not add up (lines 9, 21, 212-222). [structure, style]** Eleven gaps, three
    fixed, "the other eight": the table has nine rows and one row holds two ideas.
13. **"Three are real defects with evidence" overstates Fix 3 (lines 9-11). [style]** Fix 3 was
    found by reading code and has no observed case.
14. **No Risks section, no Goals and Non-goals section, and the three fixes do not share a
    layout (whole document). [structure]** Only Fix 1 has a cause, a trade-off and a reproduce
    query. Fix 2 and Fix 3 have no rollback note.
15. **The glossary leaves out terms the text relies on (lines 24-32). [structure, style]** Auspex,
    keyword pass, fallback model, Jev shadow score, reranker, WP6a to WP7, and Oliver's role.
16. **Cross-references are bare filenames, two in the wrong folder (lines 10, 218-222).
    [structure]**
17. **"The prompt already says the right thing and the model ignored it" contradicts "It usually
    does" (lines 65, 86). [style]**
18. **The Fix 1 test inputs are not all named (lines 123-124). [style]** The German and Japanese
    headlines are unspecified.

## Nit

- Social titles built from a translated body skip `english_title()`, so the answer check does
  not cover them (`title_translation.py:331-336`). `looks_english()` stays in use at
  `market_assessment.py:1270-1271`. [design]
- The undo CSV in `/var/tmp` can be cleared by tmp cleanup. The script should write in one
  transaction and skip rows changed since the dry run. [design]
- "56 call sites" and "63 `.like(` calls" need the command that produced them; a plain grep for
  `search_articles(` gives 73 hits. The Fix 3 citation should be lines 2051-2060. [design]
- The Techmeme observation is a live zero-floor case of the kind Fix 3 is about; say where it is
  tracked or why it is acceptable. [design]
- "How to reproduce" sits after "Tests" inside Fix 1 but is cited from Rollout. The open question
  and the "seen while measuring" list interrupt the path from fixes to rollout. [structure]
- Repeated H3 text ("Problem", "Change", "Tests") makes anchors collide. Code references mix full
  paths and bare line numbers; `english_fields` is cited at its definition (`:299`), the call is
  at `:344`. Two lines exceed the wrap width. Sources are not links. [structure]
- Wording: "It is a three-line fix", "damaged", the scare quotes on "translated", "the only way
  in", "would make these searches fast", "returns nothing" for `None`, "today" and "last week"
  without dates, "here" for bugfixing, "says little", "one model marking another", "If it grows"
  with no threshold, and the unverifiable build-time estimate. [style]
