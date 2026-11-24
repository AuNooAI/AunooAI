# Market page pipeline: root cause analysis, 18 Nov 2026

Written from the code at commit `abcc4b04` and from counts taken on the live
aisocnews.com data (market 2, last 30 days) on 18 Nov 2026. Every statement
below cites the code or a count. Where something was not checked, it says so.

## 1. What the pipeline does to one vendor post

File `app/services/market_post_review.py` unless another file is named.

| # | Step | Who decides | What it decides | Where |
|---|---|---|---|---|
| 1 | Pick posts not yet read | SQL | which posts are read | `candidates`, line 317 |
| 2 | First reading, twice | Kimi K2.5 | is it news, what type, the customer, the headline and the summary, all in one reply | `_judge` 538, `judge_each` 609, prompt 96 |
| 3 | Check | Jev | up to ten questions, each a score from 0 to 1 | `check_one` 953, questions 762 |
| 4 | Second look at posts step 2 called not news | Jev | is it news after all | `_find_missed` 1401 |
| 5 | Correction | Claude Sonnet 5 | may change everything: news or not, type, headline, summary | `_correct` 1140, prompt 1098 |
| 6 | Check again | Jev | as step 3 | `_validate` 1082 |
| 7 | Judge | Claude Opus 5 | right or wrong, and which part | `judge_before_posting` 1290 |
| 8 | Correction and judge again, or summary removed | Sonnet, Jev, Opus | as 5 to 7 | 1310 to 1342 |
| 9 | Hold | code, on Jev's scores and the judge's answer | posted or not | `_hold_what_is_unconfirmed` 1346 |
| 10 | Store, once | SQL | the stored answer is kept and not asked again | `store` 1536 |
| 11 | Turn the stored type into an event | code, a fixed map | 8 of the 11 types become events | `entity_event_extractors/owned_post.py` 321 |
| 12 | Build the page | code: word patterns, more score cut-offs, merging | what is shown, under which type | `market_assessment.py` 2206, 2467, 533, 1156 |

A press article takes a different route (`review_earned`, line 2307 onward):
its own prompt, its own Jev check, its own judge prompt.

## 2. Counts on the live site (aisocnews.com, 30 days)

- The review stored 472 posts as news.
- 217 of those are of types this page never shows as developments: 114
  research, 79 awards, 16 "other", 8 listings (`owned_post.py` 332;
  `market_assessment.py` 114 and `includes_research` 2814).
- 255 are of types the page does show. Of those, 162 are behind a development
  on the page. The other 93 were left out at step 12:
  - 46 by a separate market-relevance question (one Jev score, pass mark 0.5;
    `market_scope.py` 21, `market_post_relevance.py` 55 and 393). One of them
    is "VigilBase launches iOS, iPad, Mac and Apple Watch app", scored 0.17.
  - 23 hires by a word pattern for senior titles (`market_assessment.py` 570).
  - 17 customers by the customer-fit check (line 2540).
  - 3 by a confidence cut-off of 0.6 (line 1153).
  - 4 by other rules.
- The page shows 116 developments: 99 rest on a source the judge passed, 17
  are our own counts of jobs and headcount.

## 3. Root causes

**3.1 No decision has one owner.** "Is this news" is decided in seven places:
the first reading, Jev's `is_news` score (cut-off 0.4, line 671), the second
look (cut-off 0.7), the corrector, the judge, the market-relevance question,
and the page's word patterns (`_NOT_EVENT`, `is_noise`, `_SERIES`,
`milestone_post`). "What type is it" is decided in six: the first reading,
Jev's type choice, the corrector, the judge, the fixed map at step 11, and the
page's patterns that retype an item (`_refine_product` 498 turns a launch into
an expansion; `_refine_funding` 491 turns funding into a customer). Each place
was added after a specific wrong item, which the code comments name. Any one of
them can overturn the others, and no test covers the chain as a whole.

**3.2 The first reading makes two decisions in one reply** (prompt lines 96 to
219): what the post is, and how to word it. Every later step inherits that
mix, so a step cannot fix one without being able to change the other.

**3.3 The corrector can take an item off the page and nothing checks it.** Its
prompt tells it to set the verdict to commentary or noise when it sees no news
(lines 1102 to 1104), and its answer is applied as given (lines 1177 to 1184).
Measured today: 79 posts run three times, 9 came out differently between runs,
and the corrector was the step that differed in 7.

**3.4 Jev's scores change between runs, and fixed cut-offs depend on them.**
Measured today: 23 items scored three times, all 23 differed, by up to 0.09.
Eleven cut-offs use these scores (lines 667 to 698, plus 0.6 at
`market_assessment.py` 1153 and 0.5 in the relevance question). The request to
Jev carries no setting for repeatable answers (`typesafe_client.py` 52 to 66).

**3.5 Three type lists that do not match.** The review has 11 types. The list
it treats as page events has 7 (`EVENT_KINDS`, line 706) and leaves out
research. The page map has 8 and adds types the review never assigns, such as
product expansion. Two effects, both in the code: types outside `EVENT_KINDS`
skip the type dispute and the news check (lines 1046 to 1056); and whether an
item is a launch or an expansion is decided by a word pattern at step 12, after
the judge has finished.

**3.6 I counted the wrong thing.** The re-read figures I reported ("513 of 646
still posted", "55 recovered") counted rows the review stored as news. On this
site 217 of 472 such rows can never be developments. The awards and research
recovered on 17 Nov changed that count and did not change the developments
list.

**3.7 The measurements are weak.** The weekly grader does read the page
(`scripts/market_quality_sample.py` 129), but it is Claude Opus 5, the same
model as the judge. The 38 test cases are past mistakes, so they show whether
an old mistake returns and not how often new ones occur. No sample has been
checked by a person. Until today no step had been measured on its own.

**3.8 Press has a second way onto the page.** A press article not attached to
a stored event is typed by word patterns on its title and shown under the
publisher's headline, without the review being consulted
(`market_assessment.py` 579 to 588 and 2532 to 2586). On today's page all 99
non-count items rest on a judged source, so this route is not putting anything
on the page right now. It is open in the code.

## 4. What has been tried

From `git log` for the review module and from this session.

| Date | Change | Result |
|---|---|---|
| 16 to 26 Sep | Tighter prompt; temperature 0; Jev checks every judgement; a corrector added | not measured at the time |
| 27 Sep | Role and exact-figure checks; milestone pattern; Sonnet 5 as corrector; one page rule; weekly graded sample | weekly error rate exists from here |
| 30 Sep to 9 Oct | Wire releases read; Jev checks press types; ad campaigns not launches; customer-fit check | not measured separately |
| 5 to 15 Nov | Product flaws as incidents; market-relevance question for vendor posts | not measured separately |
| 17 Nov | "Is it new" question for launches; summary may not add details; full source text; one post per call; Opus judge before posting; second look at posts called not news; press given the same steps; listing type; summary removed when only the summary is wrong | graded error on aisocnews from 8 of 69 to 4 of 120. I did not measure which change produced it |
| 17 Nov | Data repairs: 1,270 stored scraper error texts ignored; Google SecOps and FortiRecon registered against the right pages; three rebrand aliases | part of the same before and after figures |
| 18 Nov | Judge told that a company's new name is the same company; parent-page rule | not measured separately |
| 18 Nov | Third read with a majority vote | no effect (47 of 49 stable before, 46 of 49 after); removed |
| 18 Nov | Classify first, then write, with a writer that cannot change the type | 36 of 38 test cases against 38 of 38 for the live code; not deployed; saved as a patch |

Every row is a change inside steps 2 to 9. None of them touched steps 11 and
12, where 93 of 255 reviewed items are decided again.

## 5. What is not known

- The true error rate. Only a model has graded the page.
- The error rate of each decision on its own.
- Whether the 93 items left out at step 12 are right to be left out. I counted
  them and read three examples of each kind; I did not grade them.
- Whether the press path has the same faults. I read its code and did not
  measure it.
- How much of the drop from 12% to 3% came from the data repairs and how much
  from the added checks.

## 6. Code repairs verified on 18 Nov 2026

The review above describes the original implementation. A subsequent code
review reproduced deterministic failure paths independently of model quality:

- A missing checker response left a vendor post as `signal`. The final judge
  skipped it because it had no check, but storage still saved it as a signal.
- An exception during revalidation left the earlier draft's check attached.
  Changing a draft also retained its earlier check and judge.
- Missing checker questions were treated as affirmative through downstream
  defaults. An incomplete checker reply is now an unavailable check.
- An unavailable final judge became permanent commentary because ordinary
  candidate selection did not retry it. Transient holds now carry `retryable`
  in `review_check` (under `press` for press). Followed-account posts retain
  their pending marker until the review completes. Explicit exclusions are
  not selected by this retry condition.
- Empty model readings were not counted as failed posts. The collection run
  also ignored individual-post failures, press-stage failures and unavailable
  validation when deciding whether to report success. These now affect its
  status and error field. Failed/partial reviews have an hour's retry cooldown.
- The corpus press path could originate a development from an unread or
  rejected article by matching its title. It now requires a signal with a
  successful final judge and uses the stored review kind. Unread reports can
  still attach as evidence; title patterns cannot originate their development.
- `research` reached event extraction but was absent from `EVENT_KINDS`, so
  it skipped the news/type objections. It now receives those checks. This
  does not turn on research developments for markets where they are disabled.

Validation: the initial 25 isolated cases reproduced 23 failures against the
unchanged code. The expanded 31-case suite passes with the patch, with model
and checker calls mocked. The existing focused suite has 244 passes and one
pre-existing public-route allowlist failure before and after. Nearby follow,
findings, corpus and scope tests have 39 passes and one pre-existing scope
allowlist failure (`market_review.py`); that failure was also verified against
the unchanged code.

In one repeatable-read, read-only database snapshot of market 2, the original
and patched page both produced the same 116 developments, with no additions,
removals or changes to their types/headlines. All three patched candidate
queries (vendor, press and followed accounts) executed successfully. The page
comparison blocked model/checker calls. No stored articles or review decisions
were reprocessed as part of that comparison.

These repairs do not establish a human-verified error rate or resolve every
design issue above. In particular, the corrector can still downgrade a signal
without a final judge of that downgrade; vendor-page heuristics and separate
market/customer/actor eligibility checks still exist. The 93 exclusions in the
original analysis have not been declared mistakes or bulk-restored. Model
variance, truncation in historical sources and coverage gaps remain separate
work. Source installation and service activation are distinct; no running
service is restarted by this patch.


## 7. Whole-pipeline review and live-cycle verification

The complete system review is in
[MARKET_PIPELINE_SYSTEM_REVIEW_2026-11-18.md](MARKET_PIPELINE_SYSTEM_REVIEW_2026-11-18.md).
It covers source identity and capture, collection/coverage, ingestion and
normalisation, market admission, all review lanes, event extraction and merging,
measurement comparability, scheduling, publication consumers, public HTML/cache,
and the limitations of the current quality tests.

The authorised cycle ran 08:32:13–09:01:35 UTC on 18 November. Developments rose
from 116 to 121. Read-only follow-up verified all five developments with newly
added source evidence on the public section pages. This establishes delivery,
not correct content: the review reproduced a Vigil 1.0/1.1 merge with the wrong
displayed release date, a CrowdStrike cluster combining distinct announcements,
and a Google-parent/Google Cloud Security comparison creating a false decline
in the development output. The report distinguishes observed public defects,
read-model defects, legitimate exclusions and unmeasured risks.

Activation clarification for section 6: the first mechanical repair was
activated by the approved service restart at 08:20:06 UTC. The later source
coverage/accounting changes were not followed by another restart or a full
activation check. The proposed content rewrite remains isolated and unvalidated.
Data quality is not fixed. The system review records the integrated repair
sequence and source-to-publication acceptance cases; it does not claim those
repairs have already been implemented.

## 8. Live repair for release grouping and headcount comparisons

At 10:46:35 UTC on 18 November the service restarted with the tested
release and measurement changes. The restart also loaded the previously
installed provider accounting changes.

- Product candidates must agree on the release before general story
  similarity can combine their evidence. Different explicit versions and
  different regional availability claims stay separate. A chain of
  overlapping headlines cannot merge a product release into an unrelated
  one. An uncertain date cannot displace an established event date.
- LinkedIn headcount comparisons require matching provider identities
  across consecutive exact observations. When a provider ID is missing,
  a comparison can use matching profile URLs from both observations.
  An identifier change starts a new baseline. The normalizer retains the
  estimate flag, and public findings check older headcount events against
  their original observations before using them.
- The retained-input replay rendered Vigil 1.0 on 28 October and 1.1 on
  11 November with separate sources. It kept only the Saudi launch's own
  source under CrowdStrike's card and excluded the incomparable Google
  headcount event from extraction and publication. The public launch and
  hiring sections were verified at 10:48 UTC.

280 focused tests passed. A new paid collection cycle was unnecessary
for this check because it replayed the inputs that caused the published
errors. General decision lineage, policy invalidation, and automatic
continuation from late inputs remain open as documented in section 7.
