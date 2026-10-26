# Stage 8: intermediate zoom-out review of SPEC_reddit_seeding_detection.md

One reviewer ran on 26 Oct 2026, the zoom-out persona, on the full file. It had the reports from stages 5–7.
It was a general-purpose stand-in, so the review was not fully isolated.

**Verdict:** the detection approach holds up, but the way the spec acts on a detected group should change
before anyone fixes the wording. The reviewer found 2 Blockers, 3 Majors and 2 Nits.

## What I (the Elephant) checked

- **Which code produced "Theme 7".** The phrase "AI SOC Platform Adoption Challenges" is stored in
  `bw_market_topics`, the output of `app/services/market_topics.py`. That is the front-page "being discussed"
  list, built by one cheap model call over the market's matched headlines. The spec names neither the
  module nor the table. `market_topics.compute()` reads through `market_corpus.articles()`, which leaves out
  rows marked `review_verdict = 'excluded'`.
- **The Mate posts' review state.** Thirteen of the cluster's posts are in `bw_market_articles`, all from
  `term_match`. Twelve have no review verdict, and one is `excluded` / `off_topic`. `market_briefing.build_facts`
  reads only `review_verdict = 'signal'` rows, so it did not cite these posts. The spec's Step 8 filters
  `market_themes` and `market_briefing`, which were not the readers that failed.
- **The user's standing rule against human review steps.** On 6 Oct 2026 the owner asked for "no more
  human review": no hand-labelling, review pages or "you mark these" steps. Blocker 2 below proposes analyst
  confirmation before exclusion, which conflicts with that rule. I keep the reviewer's finding, because the
  risk it names is real, but I record a different fix in the consolidated report.

## Blockers

1. **Exclusion should live on the post's market row, not in a filter in each reader** (lines 196–212,
   221–223, 372–378). `bw_market_articles.review_verdict = 'excluded'` already lasts through rescans, and about
   20 readers honour it. Among them are `market_corpus.articles()` and therefore `market_topics` and
   `market_themes`, plus the report HTML, metrics, publishing, horizon, findings, the monitor routes and the
   MCP brand tools. `review_check` (JSONB) already holds per-pass verdicts. One state written there reaches
   every reader, including the one that produced Theme 7.
2. **An automatic grade should not remove evidence on its own** (lines 176–194, 221–223, 270–273). The
   reviewer proposes that analyst confirmation sets the exclusion and the grade only sets the triage order.
   That would make groups recomputable evidence, and it would remove the lifecycle Blockers from stages 6
   and 7. *Elephant note: this conflicts with the no-human-review rule. The consolidated report proposes an
   automatic gate with a tighter rule instead.*

## Majors

3. **Later posts by flagged accounts are never caught** (lines 138–143). The nine accounts wrote 14 posts
   over two months. A single later post with no burst and no copy joins no group. The spec should decide
   whether a flagged account's later posts in the market are held back, and store that decision per
   account.
4. **Briefings that already cited the posts are not covered** (lines 17–20, 274–275). Something needs to
   list the published pieces that cited a flagged group's posts, so they can be withdrawn or annotated.
5. **The copy check needs exact wording, though every post already has an embedding** (lines 128–133).
   Posts paraphrased by a language model would get past it. A cosine check on `articles.embedding` is a
   plain measurement and costs no API call. It belongs in the Alternatives section at least.

## Nits

6. A REST route, a panel and an MCP tool are three ways to see groups in release one, which is more than
   needed.
7. Results stay inside one market on one site, though the same accounts may post in neighbouring markets.

## Which fixes change the architecture, and which are wording

**Architecture (decide first):**
- where exclusion lives (the market row);
- what gate sets it;
- whether flagged accounts are remembered;
- Xpoz lookups stay (only 23% of authors have dates) and need a budget guard and a rule for authors with
  no date;
- reuse `vendor_name_terms()` and `_content_words()`;
- the grading changes: merge P1 and P3, require a primary account signal, demote A2, scale A1 with group
  size.

**Wording:**
- the counts and date ranges;
- cross-references and definitions;
- section order and the Risks rewrite;
- the six-hour and same-author rules;
- the Alternatives section;
- the run cadence and `asyncio.to_thread`;
- the API schema and the briefing mark.
