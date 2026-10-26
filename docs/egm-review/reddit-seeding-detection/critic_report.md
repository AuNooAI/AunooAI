# Stage 7: critic review of SPEC_reddit_seeding_detection.md

Three reviewers ran in parallel on 26 Oct 2026 on the feature part of the spec (lines 1–292):

- the design critic and the structure reviewer, both checked against `feature-spec-standard.md`;
- the style reviewer, checked against its persona, because no style standard ships with the plugin.

All three were general-purpose stand-ins for the `egm:*` agents, so the review was not fully isolated.

**Verdict:** fail. The design critic and the structure reviewer both failed the spec, because it has no
"Alternatives considered" section. The design critic also found that one burst counts as two signals. The
style reviewer raised two Blockers about contradictions in the text.

## What I (the Elephant) measured to check the findings

The design critic asked how common the account signals are among ordinary authors. I measured this on the
topic's 294 Reddit authors, using the creation dates stored in `social_accounts`:

- **Only 68 of 294 authors (23%) have a stored creation date.** The spec's claim that "the data is
  already in hand" is true for the nine Mate accounts and the three August accounts, but not for the topic
  in general. The Xpoz lookups in stage 2 are needed, which overturns stage 5's Major 6 (drop the
  lookups).
- **A2 (young accounts) is close to useless as a primary signal.** 43% of authors were under 12 months
  old at their first post. In random groups of authors from the same topic, A2 fires 40% of the time for
  groups of three, 57% for four, and 36% for five.
- **A1 (creation wave) holds up.** It fires for 1.4% of random groups of three, 4.1% of four and 7.8% of
  five. It rises with group size, so the rule may need to scale with size.
- **Default-pattern handles:** 30 of 68 (44%). This confirms that A4 is supporting evidence only.
- **Upvotes are stored for all 487 posts** (`social_meta.likes`). Stage 6's Major 10 assumed they might be
  missing. They are present for this topic, though other collectors may differ.

So the August group grades probable only because of A1, and the Mate group has A1 too. If A2 is demoted,
both known groups still grade probable.

## Blockers

1. **There is no "Alternatives considered" section** (design critic, structure reviewer). These options
   need a reason for rejection:
   - a Reddit-aware rule in the saas clustering pass, or porting that pass;
   - a per-vendor burst alert with no group graph;
   - scoring accounts only;
   - an analyst-triggered check instead of a daily job;
   - MinHash from the start;
   - flagging posts for review without grading them.
2. **One burst counts as two signals, P1 and P3** (design critic, and stage 5). A burst is three authors
   naming the same vendor, so it almost always meets P3. One organic news day plus A2 would grade probable.
   The measurement above makes this worse, since A2 fires by chance about half the time. Fix: count P3
   only when the anchor vendor also appears outside the burst posts, or merge P1 and P3 into one signal.
3. **The rules for storing and updating groups contradict each other** (style reviewer, and stage 6). The
   spec says both "one row per run" and "update in place". The fingerprint plays no part in matching, and
   dismissed groups can't be matched.
4. **The account counts don't add up** (all three reviewers, and stages 5 and 6). Section 1 gives 5, 6 and 9
   accounts. In the data, the nine accounts wrote 14 posts in the topic, starting 3 September. The
   21 October burst came from five accounts. Eight accounts have creation dates, and six of those fall in
   two batches.

## Majors

5. **"No single signal can flag a group" is false as written** (design critic, structure reviewer). P2+
   counts as two, and "two post signals, no account signal" is graded possible. Fix: require a primary
   account signal for every stored grade.
6. **The briefing filter removes posts with no human check, and the acceptance bar is loose** (design
   critic). Up to one in three removals may be organic, under section 7.2's rule. Fix: an analyst confirms
   a group before it changes briefings, or the bar is set much tighter. The spec should also state that
   dismissing a group returns its posts to briefings.
7. **Who may see the panel and the MCP tool isn't settled, yet the briefing links to the panel** (design
   critic, stage 5). Settle access before the briefing change ships.
8. **Same-author posts drive grading and removal** (design critic). An author's unrelated posts count
   towards P3's 80% bar and are dropped from briefings. Fix: show them as context only, and compute P3
   and the filter on posts joined by copy or burst edges.
9. **The handling of missing accounts is undefined for A1 and A2** (design critic, stage 6). The spec
   needs a denominator rule, and a rule for upgrading a group once more accounts are looked up. This
   matters more now that 77% of authors have no stored date.
10. **The Risks section has gaps** (structure reviewer). It has no mitigation for the 1,000-character cut,
    and no entry for scalability, security or reputation. "Reddit removes posts" is not a risk.
11. **Goals and non-goals come after the design** (structure reviewer, design critic). Move section 5 up.
12. **The cross-references are wrong** (structure, style). "Section 9, step 1" and "section 9 step 4"
    should read "implementation plan, step N".
13. **The same-author edge rule contradicts itself** (structure reviewer, and stage 6).
14. **"Within six hours" is ambiguous** (style reviewer, and stage 6).
15. **The false-alarm test has no named reviewer and no rule for possible groups or "can't tell"**
    (style reviewer).
16. **"Seeding" is never defined** (style reviewer). It needs a one-sentence definition that says the
    spec measures coordination patterns, not intent.
17. **The Mate group's date range has no source in the text** (style, structure). The data starts
    3 September, and the spec should say so.

## Nits

- The pair counts (103,000 against 118,000) aren't explained. About 50 pairs between 0.3 and 0.6 go
  unmentioned (all three reviewers).
- "A few seconds" is not measured, and P4's cost isn't given. Run the work in `asyncio.to_thread`
  (design critic, stage 5).
- Xpoz cost: 2 credits per Reddit call and no daily Reddit budget, so up to 50 credits per market per day
  (design critic).
- P5, A3 and A4 should be stated as evidence only. Karma is fetched but no signal uses it.
- The P4 claim for Mate needs the phrase's frequency in the topic, and needs to say whether the 2 October
  post is in the group.
- Two users sharing one news link could produce a copy edge. Add it as a risk.
- "90 days apart" repeats the 90-day window.
- Define saas and the "no AI to check AI" rule. Link the analyst's write-up.
- "Most authors have a default name" should be a count: it is 30 of 68.
- `owned_social and owned_web` should read "or". "No account signal" should read "no primary account
  signal".
- Name the briefing mark. Explain the "Nua" collision. Rename the "Post A / Post B" headers.
- Give P2+ its own table row. Fix the over-wide line 291.
