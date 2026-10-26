# Stage 5: initial zoom-out review of SPEC_reddit_seeding_detection.md

One reviewer ran on 26 Oct 2026, the zoom-out persona, checked against `zoom-out-standard.md` on the full
file. The `egm:*` reviewer agent types were not registered in this session, so the reviewer was a
general-purpose agent told to read its persona file and not to read CLAUDE.md or memory. That instruction
was not enforced, so the review was not fully isolated.

**Verdict:** pass, with no Blockers, 7 Majors and 3 Nits.

## Majors

1. **The filter covers only two readers (lines 8–9, 221–223, 238, 372–376).** Seeded posts would still be
   counted in `market_topics` (run from `tick()` by `_refresh_topics`), the corpus section of
   `market_report_html`, `market_corpus.sentiment_trend`, the Voices view and the MCP social-post tools.
   The codebase already has a pattern for this: one shared SQL predicate that every reader applies
   (`market_corpus.own_voice_sql`). The spec also doesn't name the code that produced "Theme 7".
   `market_briefing.build_facts` doesn't call `market_themes`, so the check in section 7 item 3 can't be
   repeated.
2. **The spec rebuilds vendor-name loading (lines 111–124, Step 2).** `market_corpus.vendor_name_terms()`
   already loads the same names, and it also honours `config.news_keyword_excludes` and
   `config.name_context`. The second of those exists to prevent the short-name collisions that section 6
   worries about. The detector should build its short names on top of it.
3. **Vendor-masked word Jaccard already exists (lines 59–62, 130–133).** `market_corpus._content_words()` and
   `cluster()` use threshold 0.55 and a minimum of 6 words. The spec should reuse the tokenizer, or say why
   it needs a different one, so that "near-duplicate" doesn't mean two things on one page.
4. **P1 Burst almost always implies P3 Anchor vendor (lines 134–137, 151–153, 180–183).** A single burst
   therefore counts as two primary signals. One genuine news event discussed across subreddits, plus young
   accounts (A2), would grade probable. That breaks the claim that no single signal can flag a group.
5. **Supporting signals never affect the grade (lines 155, 172–174).** P5, A3 and A4 change nothing. The
   spec should either say they are evidence for the analyst to read, or cut them.
6. **Paid Xpoz lookups aren't backed by a measured need (lines 160–164, Step 4).** Both known groups grade
   probable from stored data alone. The sweep should first measure how many group authors are missing from
   `social_accounts`. If the lookups stay, they should go through the existing `_charge` / `xpoz_budget`
   guard.
7. **The stored-group lifecycle contradicts itself (lines 200–212, 216–218, 282–283).** The spec says both
   "one row per group per run" and "update the existing row". Matching by URI hash adds nothing once
   matching by overlap exists. Nothing closes a row when its posts are regraded or age out, so a probable
   row would hide its posts forever. A single `role` value can't hold both copy and burst. Open question 3
   (whether subscribers can see groups) is answered by default, because the panel ships in the Voices view
   for everyone.

## Nits

8. **`tick()` runs more often than once a day (lines 229–232, 347–348).** The spec should follow the
   `_refresh_horizon` pattern: check the age of the stored result, then run the work in `asyncio.to_thread`
   on its own connection.
9. **The account counts are hard to follow (lines 11–13, 47, 139, 60, 230).** The opening gives 5, 6 and 9
   accounts without saying how they relate. The two pair counts, about 103,000 and 118,000, differ because
   of the 30-word filter, and the spec doesn't say so.
10. **Step 2 drops to function signatures (lines 305–315).** The module boundary is the part that matters.
