# Weekly LinkedIn post: select in code, write one development at a time, check in code

Status: draft for review, 9 November 2026. Replaces the one-call composer in
`app/services/market_weekly_post.py`. Written after the 9 Nov posts for AI in the SOC and
Securing AI went out as paraphrased hook lines ("launched a named feature that keeps the hunt
running") and five prompt revisions in one morning did not reach the bar.

## 1. What is wrong today

`compose()` makes one model call. The call gets about a hundred vendor posts and third-party
articles as one line each and is asked to pick the news and write five bullets. Four things
follow from that shape, and no prompt rule fixes any of them:

1. **It reads the wrong field.** The line per post is `articles.title`, which for a LinkedIn post
   is the page name plus the post's opening hook. The review pass has already written every
   signal post as a headline and a one-line summary in our words (`bw_market_articles.
   review_headline`, `review_summary`), checked against the post by Jev (`review_check`, read
   through `market_post_review.passes()`). 821 of 848 signal posts since 27 September have one.
   The market report page uses them (`market_assessment.checked_writing()`). The weekly post
   ignores them.
2. **Selection and writing happen in the same breath.** The model picks an item and, to justify
   the pick, packs every attribute of it into one sentence: "lists the AI apps, agents and tools
   running in a company's estate, who owns each one, what it can reach and which actions run
   without an approval step".
3. **Nothing checks the output except citations.** Length, vocabulary, sentence shape and AI
   tells are prompt wishes. The codebase's rule is that a model drafts and code decides
   (`docs/AI_DESIGN_PATTERNS.md` 6.6, 6.9, 8.1; memory "heuristics over prompt rules").
4. **No reader.** The prompt did not say who reads the post until today. The executive briefing
   has had a CISO persona since it was built (`executive_briefing_service.DEFAULT_PERSONAS`).

## 2. What the post is

Unchanged. A line naming the market and the week, three to five bullets grouping the week's
developments by kind (launches, open source, partnerships and integrations, funding, analyst
mentions), the chart movers line, the open-roles line, the vendor count. Code writes every line
with a number in it. Nothing posts to LinkedIn; the post is mailed to the editors with its
sources. Readers of the post: CISOs and senior security decision makers who do not follow these
vendors.

## 3. Pipeline

Three stages, each a function in `market_weekly_post.py`, each testable on its own.

### 3.1 Candidates: the reviewed developments of the week

Input is the week's `bw_market_articles` rows with `review_verdict = 'signal'` for the market's
non-excluded vendors, joined to `articles` for the body and date, plus third-party coverage as
today. The existing repeat check (`drop_repeats`, 2 Nov) runs here, on the same keys.

A development is one row with these fields:

| field | from |
|---|---|
| vendor | `bw_brands.display_name` |
| kind | `review_kind` |
| headline | `review_headline`, only if `passes(review_check, "headline")` |
| summary | `review_summary`, only if `passes(review_check, "summary")` |
| body | `articles.summary`, whitespace collapsed, first 600 characters |
| is_news | `review_check.is_news` (0 to 1) |
| corroborated | true if a third-party article of the week names the vendor and shares three words with the headline after the stop list (same Jaccard idea as `repeat_of`) |
| rank, momentum | the vendor's row in the current `bw_market_vendor_chart` week, if any |
| cite_id, uri | as today |

A row with no passing headline is not a candidate. The headline is the one field written to
report, not to hook; without it we are back to the opening line.

### 3.2 Selection, in code

No model. One score per development:

```
score = is_news
      + 0.30 if corroborated
      + 0.20 if kind in (launch, funding, acquisition, partnership)
      + 0.10 if kind in (open_source, award)
      + 0.10 if momentum > 0 or rank <= 20
      - 0.50 if the headline matches a lead-generation shape (see 3.4)
```

Then, per kind, in the post's fixed kind order:

- take the highest-scoring developments, at most one per vendor per bullet, at most three per
  bullet, at most five bullets;
- drop kinds with nothing left;
- `customer`, `hiring`, `research`, `incident`, `other` never appear (hiring and rankings have
  their own lines; the rest are not what the post is for).

Weights are constants at the top of the module with the reason for each in a comment. They are
not tuned on this week's data; they are a first cut to be read against four past weeks (section
5) and adjusted once.

Why code and not the executive briefing's selection agent: the fields that agent would score
(relevance, novelty, credibility) are already in the row as `is_news`, the repeat check and
`corroborated`. Running a model to re-derive them adds a call and a verdict we would then have
to check. If the first-cut weights fail the four-week read, the selection agent is the next
thing to try, with its scores logged and the pick still made in code.

### 3.3 Writing, one development per call

For each selected development, one call to the post model (`MARKET_WEEKLY_POST_MODEL`, Opus 5
on the sites that post). The model sees one development: vendor, kind, headline, summary, body
excerpt, and for a partnership the partner's name from the headline. It is asked for one or two
sentences, under a word cap, in the reader's terms, with the two example sentences from today's
prompt (the SenseOn bad case and its rewrite, the Bricklayer bad case and its rewrite) as the
only style guidance. The system message names the reader.

Batching: developments of one kind may go in one call with numbered output, as the review pass
does (`market_post_review`), to keep calls to about five a week. Each numbered answer is checked
on its own; a bad one does not fail the batch.

### 3.4 Checks, in code

Each sentence set passes all of these or is sent back once with the failing check named, then
dropped:

| check | rule |
|---|---|
| length | at most 2 sentences, at most 32 words in total |
| names | contains the vendor's display name or its first word; contains the product, partner or report name as the headline gives it (string match after normalising case and punctuation) |
| shape | no comma list that mixes nouns with "who", "what", "which" or "how" clauses: regex on `, (who|what|which|how) `; no semicolons; no dashes of any kind |
| vocabulary | none of: leverage, seamless, empower, robust, comprehensive, enable, ensure, end-to-end, cutting-edge, next-generation, holistic, defined limits, named feature, recent report, a new way to |
| tells | `humanize_mcp.detection.detect_ai_tells(sentence)` returns nothing (already used on report excerpts in `market_assessment.py:1905`) |
| facts | every number, date and capitalised name in the sentences appears in the headline, summary or body (the 6.9 preflight idea; names compared after the same normalisation) |
| hook | the sentence is not a question and does not start with a verb-less fragment (`market_assessment._is_hook`) |

Lead-generation shape, applied at selection (3.2) as a penalty and here as a drop if the model
still wrote it: the headline or body offers an assessment, diagnostic, checklist, report
download, free trial or demo, and names no product. Detected by a word list on the headline
(`diagnostic`, `assessment`, `checklist`, `download`, `free`, `guide`, `playbook`) when the
post URL is under a `/demand/`, `/resources/`, `/lp/` or similar path or is a LinkedIn post.
This is the SenseOn case: a seven-day inventory offered from a "Confessions of a Head of
SecOps" page is a sales offer, and belongs in the post only if the editors say so.

A dropped development is logged with the failing check and its sentence. The mail to the
editors lists dropped developments under the sources, so a good item lost to a strict check is
one paste away from the post.

### 3.5 Assembly

As today: bullets in kind order, the movers line, the open-roles line, the vendor count. Store
in `bw_market_weekly_posts` with `sources` as now, plus a `dropped` list in the same JSON
(`[{vendor, headline, check, sentence}]`) so the next week's repeat check and the editors can see
them. `model_used` records the writer.

## 4. Cost

About five writer calls a week per site on Opus 5, each under 2,000 input tokens, so under ten
cents a week. The one-call composer was one Opus call of about 15,000 input tokens. The review
pass that produces the headlines already runs and is not changed.

## 5. Verification before it ships

1. Dry runs (compose, no store, no mail) for both posting markets (bugfixing market 2, aisecurity
   market 1) for the weeks of 12, 19, 26 October and 2 November. Eight posts. Oliver reads them.
   The bar: every sentence is one a CISO who has never heard of the vendor understands on first
   reading, and nothing in the post is a sales offer dressed as a launch.
2. For the same eight weeks, the dropped lists, so the selection weights and the checks can be
   read against what they threw away.
3. `tests/test_market_weekly_post.py` extended: a test per check in 3.4 with the 9 Nov sentences as
   fixtures (the SenseOn list sentence fails `shape`, "a named feature" fails `vocabulary`, the
   Bricklayer sentence fails `tells` or `length`), a selection test with a fixed set of rows, and
   the existing repeat-check tests kept.
4. The old `compose()` is removed, not left as a fallback (memory: disable replaced paths).

## 6. Rollout

Canonical commit here, copy to aisecurity (posts), ctem, dalet, jabra (do not post, carry the
file). `MARKET_WEEKLY_POST_MODEL` stays per site. The first unattended run is Sunday 16 November
00:00; the editors' mail for that week is the acceptance test.

## 7. Out of scope

- Changing what the review pass extracts. If the headlines prove too thin for a kind (funding
  amounts, partner roles), that is a change to `market_post_review`, specified separately.
- The monthly briefing, which shares `build_facts` and keeps the title-only list it was built for.
- Posting to LinkedIn.

## 8. Effort

Three to four hours of agent work: candidates and selection one, writing and checks one, tests and
the eight dry runs one, rollout and docs under one.
