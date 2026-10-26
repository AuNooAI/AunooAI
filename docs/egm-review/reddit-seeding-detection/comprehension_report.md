# Stage 6: comprehension test of SPEC_reddit_seeding_detection.md

One reviewer ran on 26 Oct 2026, the comprehension persona, checked against
`re-implementation-standard.md`. FeatureRange was lines 1–292 and DetailedRange lines 293–383. The reviewer
was a general-purpose stand-in for the `egm:egm-comprehension` agent, so the review was not fully isolated
(see the stage 5 report).

**Verdict:** fail. A new engineer would have to make their own choices in five places, and each one changes
which groups get flagged. The places are the grading rule, how stage 2 treats authors it can't look up, how
groups are formed, how stored rows are updated, and how often the detector runs.

## Blockers

1. **The grading rule is ambiguous (lines 178–184).** "P2+ counts as two" appears only in the Probable
   rule. If it also applies to Possible, P2+ alone grades a group possible, which breaks "no single signal
   can flag a group". The spec doesn't say whether "one signal" means exactly one or at least one. Three post
   signals with no account signal has no grade. Nor does the spec say how P4 "not measurable" or an
   account that wasn't looked up counts.
2. **The lookup scope contradicts A3 (lines 161–164, 170).** Xpoz is called only for authors not stored in
   `social_accounts`, but A3 needs a fresh lookup of stored accounts that have no date, such as
   WatestacyrDisal881.
3. **Step 4 writes columns that don't exist (lines 337–338).** `social_accounts` has no karma column and no
   way to record "not found", and the migration in Step 3 adds neither.
4. **The rules for storing and updating groups conflict (lines 200, 209–212).** The spec says both "one row
   per run" and "update". Matching runs against open groups only, so a dismissed group found again comes
   back as a new open row. "Half its posts" doesn't say half of which group. The spec doesn't say which
   group wins when several match, what `fingerprint` is for, or what happens to a group that later runs no
   longer find.

## Majors

5. **The account counts in the motivating case don't add up (lines 11–13, 47, 81, 139).** The spec gives
   5, 6, 9 accounts and 14 posts. Only four handles are listed, and the Step 2 test fixture depends on the
   full list.
6. **The same-author edge rule can be read two ways (lines 138–143).** It could need a copy or burst edge on
   both ends or on one end. Read the first way, the 14 posts are never collected.
7. **Bursts aren't fully defined (lines 134–137, 151).** "Within six hours" could be a fixed window or a
   chain of gaps. The spec doesn't say whether overlapping bursts merge, or whether subreddit names are
   normalised.
8. **The copy check's text handling isn't stated (lines 59–61, 130–133).** The spec doesn't say how text is
   split into words, whether it is lowercased, or whether stop words are removed. Without that, nobody can
   reproduce the figures in section 3.
9. **Short-name generation has gaps (lines 115–119).** Multi-word product keywords, keywords with nothing to
   strip, word boundaries ("Mated", "Mateo") and the case rules for masking are not covered.
10. **P3 and P5 are underspecified (lines 153, 155).** Two vendors can both pass the 80% bar. "Median for
    their subreddits" isn't defined. The RSS Reddit collector stores no upvotes
    (`app/collectors/reddit_collector.py:87–93`), so many posts may have no value for P5.
11. **Supporting signals have no stated effect (lines 155, 170–171).** The spec should say outright that
    they are evidence only.
12. **A1 and A2 don't handle accounts with no creation date (lines 168–169).** The spec doesn't say whether
    those accounts count in the denominator. `account_created_at` is text, so the date format and time zone
    need stating.
13. **The spec never says how a market maps to its posts (lines 97, 289–290).** The answer is
    `market_topic_name()`. The `social_meta` keys and the readable-articles filter aren't named.
14. **"Once a day" can't be built as described (lines 229–232).** Nowhere records the last run, and the
    spec doesn't say whether detection still runs above 5,000 posts.
15. **The connection type and async model aren't stated (lines 326–345).** `tick()` is `async def`, and
    the copy check is CPU-bound work.
16. **The briefing "mark" is undefined (lines 221–223, 374–376).** It is unclear whether dismissed probable
    groups are still filtered. No format is given for the mark, and no URL for the panel link.
17. **The sweep has no way to reach other sites (lines 270–273, 355–356).** The spec doesn't say how the
    script connects to each site's database.
18. **The panel copies a layout nobody can see (line 217).** There is no response schema for the API or the
    MCP tool. The `market` argument type isn't given, and neither is who may call the tool.

## Nits

19. The two pair counts (103,000 and 118,000) aren't explained.
20. Several terms are never defined: monolith, saas, Xpoz, the bugfixing site, market topic, MCP, and "no AI
    to check AI".
21. The vendor roles in `bw_market_brands` aren't listed.
22. `market_seeding_group_posts` has a single `role` value, and no key or uniqueness rule.
23. The admin check for dismissing isn't named.
24. Two `cluster()` functions exist, so 4.8 and Step 8 should name the same module.
25. In Step 6, Step 5 already writes in production, which conflicts with section 7's "tighten before
    writing".
