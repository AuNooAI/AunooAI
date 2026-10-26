# Consolidated EGM review: SPEC_reddit_seeding_detection.md

Run on 26 Oct 2026 as the uninterrupted full flow (stages 5–9), with 9 reviewers in total. The `egm:*`
agent types were not registered in this session, so every reviewer was a general-purpose stand-in told to
read only its persona, its standard and the spec. That instruction could not be enforced, so the review was
not fully isolated. The spec has not been edited. The stage reports are in this folder.

## Resolution (26 Oct 2026)

The owner took all three recommendations, and amended the human-review rule. It now reads: keep human
review to a minimum, as a last resort, or when it is truly necessary for data quality and reliability.
Revision 2 of the spec applies every architecture change, wording fix and plan fix listed below.

A simulation of the revised rules over the topic's last 90 days found two more defects, both fixed in
revision 2:
- **The August group never formed.** Two copy pairs shared only an author, so each pair had two authors.
  Seed posts by one author are now linked.
- **The most-named vendor in the Mate group is Dropzone or Prophet, not Mate.** The panel now shows
  vendor counts and vendor swaps ("Torq → Mate"), never a single beneficiary.

With both fixes, the rules produce exactly the two known groups, both graded probable.

## Verdict

The detection method holds up. The way the spec acts on what it detects does not.

**What holds up.** The copy check with vendor names masked, and the burst check, pick out both known groups
and rarely fire by chance. Every signal is a plain measurement.

**What doesn't.** Three things:
- The spec filters two readers that did not cause the incident.
- It counts one burst as two signals.
- It treats "young account" as strong evidence, but that check fires for about half of random groups of
  ordinary authors.

The text also has a run of contradictions that block implementation: the account counts, the
group-storage rules, the grading edge cases, and missing columns.

## New facts the review produced

Measured or checked by me during the review:

1. **"Theme 7" came from `market_topics`, not from the briefing.** It is stored in `bw_market_topics`.
   `market_topics.compute()` reads through `market_corpus.articles()`, which already leaves out rows marked
   `bw_market_articles.review_verdict = 'excluded'`. Twelve of the 13 Mate posts linked to the market have no
   review verdict. `market_briefing.build_facts` reads only `signal` rows and never cited them.
2. **Young accounts are normal in this topic.** 43% of authors with a known date were under 12 months old
   at their first post. In random groups of authors, A2 fires 36–57% of the time, depending on group size.
   A1 (creation wave) fires 1.4% for groups of three, 4.1% for four and 7.8% for five.
3. **Only 68 of the topic's 294 Reddit authors (23%) have a stored creation date.** The Xpoz lookups in
   stage 2 are needed.
4. **The nine accounts wrote 14 posts in the topic from 3 September to 21 October.** The 21 October burst
   came from five of them.

## Changes to the architecture (decide these first)

1. **Store the exclusion on the post's market row.** Set `review_verdict = 'excluded'` and
   `review_kind = 'seeding'` on `bw_market_articles`, with the evidence in `review_check`. About 20 readers
   already honour this, including the one that produced Theme 7. Step 8's edits to each reader are dropped,
   and only the "N posts left out" line is kept. *(Stages 5, 8, 9.)*
2. **Recompute groups each run and store only decisions.** Detection is recomputed from the posts on every
   run. What gets stored is the exclusion on each post and, per group, a dismissal with a reason. This
   removes the fingerprint and overlap matching, the "one row per run" against "update in place"
   contradiction, and groups that never close. *(Stages 6, 7, 8.)*
3. **Tighten the grading rule.**
   - Merge P1 and P3, or count P3 only outside the burst.
   - Require A1 for any grade.
   - Make A2, A3, A4 and P5 evidence only.
   - Scale A1 with group size. A1 fires 7.8% by chance for groups of five, so groups of five or more may
     need two waves, or a tighter window.

   Re-check both known groups after the change. On the measured data, both still grade probable on
   P2+ and A1. *(Stages 5, 7.)*
4. **Keep the Xpoz lookups, routed through the existing guard.** Calls go through
   `paid_call_guard` / `_charge`, with a per-run cap and a defined rule for authors with no date. Record
   "not found" in `social_accounts.metadata`, and treat an Xpoz outage as "not looked up". *(Stages 6, 7, 9.)*
5. **Reuse `market_corpus.vendor_name_terms()` and `_content_words()`.** This keeps one vendor matcher and
   one meaning of "near-duplicate". *(Stages 5, 9.)*
6. **Add an "Alternatives considered" section.** Cover:
   - saas cohorts made Reddit-aware;
   - a burst-only alert;
   - account-only scoring;
   - an on-demand check;
   - MinHash;
   - an embedding cosine check on `articles.embedding`, which is the one to compare during the sweep,
     because paraphrased posts get past the copy check.

   *(Stages 7, 8.)*

## Decisions for the owner

1. **Who or what sets the exclusion?** Stage 8 proposed that an analyst confirms each group first. That
   conflicts with the standing rule of no human review steps (6 Oct 2026). **Recommendation:** set the
   exclusion automatically, only for groups that pass the tightened rule in item 3, and only after the
   cross-site sweep shows few false alarms. Possible groups are shown on the panel but never excluded.
   Dismissing a group is an optional undo that brings its posts back. Nobody has to act for the detector to
   work.
2. **Should flagged accounts' later posts be held back?** These accounts posted again and again. A later
   post with no copy or burst joins no group. **Recommendation:** store a per-market list of accounts from
   excluded groups, and mark their later posts in `review_check` as "from a flagged account". Exclude those
   posts only if they also join a group. This avoids silently excluding an account for ever on the
   strength of one group.
3. **Who can see the panel and the MCP tool?** Naming a vendor as the beneficiary is a reputational claim.
   **Recommendation:** admins only in release one, settled before the exclusion ships. Published pieces that
   cited the excluded posts get listed on the group, so they can be annotated (stage 8, Major 4).

## Wording fixes (no design impact)

- State the group once: 9 accounts, 14 posts, 3 Sept to 21 Oct, 5 accounts in the 21 October burst.
  Explain the two pair counts.
- Define "seeding" as a coordination pattern, not intent. Also define saas, Xpoz, market topic and the
  "no AI to check AI" rule.
- Move Goals and non-goals before the design. Rewrite Risks: add reputation, scale and shared news links,
  and drop "Reddit removes posts".
- Fix the cross-references to read "implementation plan, step N".
- Make "within six hours" one fixed window, anchored at the first post. Same-author edges run from a seed
  post to the author's other posts in the window, and pulled-in posts don't seed further edges.

## Implementation plan fixes

- Gate the run with a `SOURCE_SEEDING` constant, using `_is_due` / `open_run` / `close_run` with a daily
  cadence, inside `asyncio.to_thread` on its own connection. Ship it behind a flag that is off until the
  sweep passes.
- Name the migration `mm_042` (down_revision `mm_041`) and apply it by name. Drop the ORM models.
- Make the sweep run per site from each tenant tree with `max_lookups=0`, list the sites, and name the
  output file.
- `load_posts`: take the topic from `market_topic_name()`, parse a timestamp, normalise the author to
  `handle_canonical`, and treat P5 as missing when there are no upvotes.
- UI and MCP: put the API calls in `ui/src/services/marketMonitorApi.ts`, build with `ui-next/deploy.sh`,
  gate admin actions with `require_admin`, and use the `brand_tools.py` handler pattern with
  `market` / `market_id`.
- Tests: add unit tests for every grade boundary, the short-name rules, missing dates and the lookup cap.
  Add fixtures for storage and a mocked Xpoz client.
- Move Step 1 after Step 2 so it imports the module. Give each step a check.

## Traceability

| Consolidated item | Raised in |
|---|---|
| Arch 1, exclusion on the row | S5 M1, S8 B1, S9 B1 |
| Arch 2, recompute and store decisions | S5 M7, S6 B4, S7 B3, S8 B2, S9 M10 |
| Arch 3, grading | S5 M4–M5, S6 B1, S7 B2 and M5, plus the Elephant measurement |
| Arch 4, Xpoz | S5 M6 (reversed by measurement), S6 B2–B3, S7 M9, S9 B4 |
| Arch 5, reuse | S5 M2–M3, S9 M9 and nit |
| Arch 6, alternatives | S7 B1 (two reviewers), S8 M5 |
| Decision 1 | S7 M6, S8 B2 |
| Decision 2 | S8 M3, S8 N7 |
| Decision 3 | S5 M7, S7 M7, S8 M4, S9 M11 |
| Wording | S5 N9, S6 M5–M8, S7 B4 and M11–M17, S9 M13 and nits |
| Plan | S9 B2–B3, M5–M8, M11–M12, S5 N8 |
