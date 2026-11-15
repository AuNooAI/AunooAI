# A vendor's certification, rebrand and in-market releases belong in its market

_15 Nov 2026. Status: built on bugfixing, see "State"._

## Terms

- **Sites.** Three running copies of the app, each with its own database: bugfixing (database
  `test`), ctem, aisecurity. Code is committed on bugfixing and copied to the other two.
- **Market.** A list of tracked vendors plus the articles about them. "The SOC market" is
  market id 2 on bugfixing ("AI in the SOC").
- **Article.** Any stored item: a news report, a page from a vendor's site, or a social post
  from X, Bluesky or Reddit. A vendor's LinkedIn post is called a LinkedIn post.
- **Decision model.** Jev, the small model the app calls for yes/no questions. It returns a
  score from 0 to 1.
- **The check** (called "the door" in code). `app/services/market_admission.py`, added on
  14 Nov 2026 in commit `b4e2bd70`. Before an article is written to a market it asks the
  decision model one question. A score of 0.5 or more admits the article.
- **Refusal.** An article the model scored under 0.5, stored in `bw_market_refusals` with the
  route it came by (`entered_by`) and who decided (`engine`; `jev_market_door` is the model).
- **Vendor's record.** The link between an article and a vendor (`bw_article_categories`). The
  vendor tools read it. It does not depend on the check.

## Problem

In its first day the check completed 159 scheduled runs with no errors. Reading what it decided
showed that it kept some real vendor news off the market.

On the SOC market the model had refused 434 articles that sit on a tracked vendor's site or name
one. All 434 stayed stored and on the vendor's record, but the market's news list and events
left them out. Of the 45 highest-scoring refusals for naming a vendor, most were research and
how-to pages. Four were company news or a release of the in-market product:

| Vendor | Title | Score | Kind |
|---|---|---|---|
| Sekoia | Sekoia Obtains ENS Alta Certification for the Spanish Market | 0.27 | certification |
| Sekoia | Sekoia's New Identity: Designed for Clarity | 0.29 | rebrand |
| Bricklayer AI | Introducing Custom RBAC: Granular Access Control for Enterprise Security Teams | 0.46 | release |
| Rapid7 | Simplify User Access Management with SCIM on Rapid7 Command Platform | 0.24 | release |

## Cause

A third-party article that names a vendor, and a page on a vendor's site, are both judged by
`market_admission.vendor_questions`. That question accepted the market's subject and six kinds
of company news: funding, acquisition, people joining or leaving, layoffs or hiring, a named
customer, a breach. It had no place for a certification or a rebrand. It said nothing about
releases, and it was not told what the vendor sells, so it could not tell a release of the
in-market product from a release of another product line.

| Route | `entered_by` | Question | A refusal is stored in |
|---|---|---|---|
| Third-party article naming a vendor | `vendor_name` | `market_admission.vendor_questions` | `bw_market_refusals` |
| Page on the vendor's site | `owned_page` (scan), `owned_domain` (14 Nov backfill) | the same | `bw_market_refusals` |
| Vendor's LinkedIn post | not recorded | `market_post_relevance.vendor_post_questions` | the post's row in `bw_market_articles` |

## Goals

- A tracked vendor's certification or rebrand is in its market.
- A release for the product the vendor sells in the market is in the market.
- The refusals made under the old wording are asked again once, on each site.

## Non-goals

- **LinkedIn posts are not changed.** Their question refuses a release that does not state its
  purpose for the market. That clause was added on 20 Oct 2026 after LiteLLM's posts about model
  and provider support reached the AI security page as launches. No wrongly refused LinkedIn
  post has been found, so there is no evidence to reverse it.
- **Awards, partnerships and expansion are not added.** No refused example of one has been
  found. An award about the market's subject already gets in.
- No wrong-refusal rate is targeted or reported. Operators have labelled 11 articles on the SOC
  market, which is too few to measure one.
- No change to storage, the vendor's record, the general question for articles that name no
  vendor, the 0.5 pass mark, sources or search terms.
- Articles already in a market are not asked again, so no article now in a market is removed.
- No nightly counter. The query under "Reading the refusals" can be run when a refusal is
  questioned.

## The rule

1. **Company news belongs whether or not it concerns the market's subject.** Funding, an
   acquisition or merger, an executive joining or leaving, layoffs or a reported hiring drive, a
   named customer, a breach of the vendor itself, a rebrand, a certification or compliance
   attestation.
2. **A certification that the article says is only for another product line does not belong.**
3. **A new feature, capability or integration belongs when it is for the product the vendor's
   own description says it sells for this market.** The article need not say what the product
   does for the market. A release for another product line does not belong. A routine version,
   patch or maintenance note that names no new feature does not belong.
4. **A job advert, job alert or list of vacancies is not hiring news.**
5. **Threat or malware research, an account of an attack campaign or of the vendor's work
   against one, and how-to guides** belong only when they are about the market's products or
   the work those products automate.
6. **Outages are judged as before**: an outage of another product line does not belong.
7. **A vendor with no description** is sent as "not on record". Rule 1 applies in full. Rule 3
   then falls back to whether the release is about the market's subject. On the SOC market 127
   of 129 vendors have a description.
8. **An article naming several vendors** is asked about the first vendor the scan matched.

The wording that carries the rule is in `market_admission.vendor_questions`. It is the fourth
version; see "How the wording was settled".

## Alternatives considered

| Alternative | Why not |
|---|---|
| Let company news skip the check, as LinkedIn posts with a funding, acquisition, hiring or customer label do | Articles have no kind label. The only labeller for them (`market_collect._categorize`) matches keywords, so "certification" in a how-to would admit it. |
| Lower the pass mark on vendor routes | The four examples scored 0.24 to 0.46. A mark low enough to admit them admits most of the research pages too. |
| Admit a vendor's press or newsroom pages without asking | All four examples are blog pages. |
| Leave it to an operator to add missed articles by hand | It needs a person to read refusals every day. |
| Change the LinkedIn question the same way | It reverses a recorded fix with no example to justify it. |
| Narrow sources or search terms | Press releases are wanted, and none of the 30 rejected news articles naming a vendor in 30 days was vendor news. |
| Skip social accounts that are always refused | It would remove none of the 190 admitted social posts on ctem's global market. |

## Risks and limits

| Risk | Limit or mitigation |
|---|---|
| The wording lifts articles that do not belong | It was trialled on four examples and four named negatives, then the full dry run's titles were read before anything was written. That reading caught job adverts passing as hiring news. |
| The re-ask admits articles that do not belong | It runs dry first and prints every title it would admit. Only the SOC market has named negatives; on ctem and aisecurity the printed titles are the only check. |
| A market holds articles judged under two wordings | Accepted. A refusal asked under the new wording is identified by its `asked_at`, which the re-ask updates. |
| The model is down during the re-ask | No answer changes nothing. The run can be repeated. |
| Borderline opinion pieces from a vendor's blog pass | Three of the 13 the SOC re-ask admits score 0.51 to 0.63 and are opinion pieces. Accepted for now; they are on a tracked vendor's own site. |

## The change

### The question

- `vendor_questions` carries rules 1 to 6 and refers to `vendor.about`.
- `ask(title, summary, about, vendor=None)` takes the vendor as `{"name", "about"}` and sends it
  as `vendor` in the state. `about` is cut to 1,200 characters; a missing one is sent as "not on
  record". With no vendor it asks the general question, unchanged.
- `Door.admits(row, entered_by, vendor=None)` takes the vendor's brand id. `Door.vendor()` looks
  up the name (`bw_brands.display_name`, else `name`) and the description
  (`market_post_relevance.vendor_about`, the one the LinkedIn check reads), loaded once per scan
  by `vendor_profiles`.
- `market_corpus.attribute_vendors` and `attribute_owned_pages` pass the brand id.

### The re-ask

The scan will not ask a refused vendor page again: the page is already linked and tagged, and
the scan skips pages it has handled. `scripts/market_admission_backfill.py --reask-vendor` asks
them itself and runs alone.

- It selects the model's refusals on the three vendor routes.
- It finds the vendor the way the scan does: the page's host against the market's vendor
  domains, or the first vendor name found in the title and summary.
- **Yes:** it writes the market row the scan would have written, stamps the verdict, and deletes
  the refusal. **No:** it updates the refusal's score, model and `asked_at`. **No answer:** it
  changes nothing.
- Without `--apply` it asks and prints the titles it would admit, and writes nothing.
- `--uri` limits it to named articles.
- `--apply --backup <file>` writes one JSON line per row touched. `--undo-reask <file>` reverses
  the run from that file.

Events rejected on 14 Nov because their articles were refused stay rejected. A re-admitted
article is in the market's list from then on, and later runs can build events on it.

## How the wording was settled

The trial asks about eight refused articles on the SOC market: the four in the Problem table
must score 0.5 or more, and four must stay under it (Sekoia's "PlugX worm disinfection campaign
feedbacks", Prophet Security's "Email Phishing Investigation 101", "Elastic Stack 9.5.6
released", "CrowdStrike Brings Enterprise Browser Security to the Falcon Platform").

| Round | Change | Result |
|---|---|---|
| 1 | Draft: company news plus rebrand and certification; release of the in-market product | Examples 0.76 to 0.91. Elastic Stack release 0.70 and PlugX 0.66 wrongly passed. |
| 2 | "Release" became "new feature, capability or integration"; routine version notes and threat research named as not belonging | Elastic Stack 0.13. PlugX still 0.56. |
| 3 | Company news limited to the listed kinds; an account of the vendor's own work against a campaign named as not belonging | All eight on the right side: examples 0.76 to 0.90, negatives 0.11 to 0.40. |
| 4 | After the full dry run: "hiring" became "a reported hiring drive"; job adverts named as not belonging | Six job adverts no longer pass. Trial unchanged: examples 0.76 to 0.89, negatives 0.11 to 0.46. |

## Verification

- Unit tests: `pytest tests/test_market_admission.py tests/test_market_admission_reask.py
  tests/test_market_scope.py`.
- Trial: `scripts/market_admission_backfill.py --market 2 --reask-vendor --uri <uri> ...` with
  the eight articles.
- After the re-ask the four examples are in market 2 and the four negatives are not.
- The market's `bw_market_articles` row count is not below the count before the re-ask.
- Six data rules: `scripts/timeline_invariants.py --days 2` prints six `ok` lines.
- Connector: `scripts/mcp_connector_test.py --in-process` ends with 0 failed.
- Next morning: `/var/log/aunoo-connector-quality.log` ends the 04:30 run with "all checks
  passed".

## Reading the refusals

```sql
SELECT r.entered_by, round(r.score::numeric, 2), r.asked_at::date, a.title
  FROM bw_market_refusals r JOIN articles a ON a.uri = r.article_uri
 WHERE r.market_id = :market AND r.engine = 'jev_market_door'
   AND r.entered_by IN ('vendor_name', 'owned_page', 'owned_domain')
 ORDER BY r.score DESC;
```

## Rollback

- **Data first:** on each site that ran the re-ask,
  `scripts/market_admission_backfill.py --undo-reask <backup file>`. Then run
  `scripts/timeline_invariants.py --days 2`. If an event built since the re-ask cites a removed
  article, the rules name it; the script's existing evidence pass (`--apply --backup <file>`)
  deletes that evidence and rejects events left with none.
- **Code:** revert the commit on bugfixing and restart. On ctem and aisecurity, put back the
  `.bak-vendornews-20261115` copies and restart.

## Open items, not built

- **LinkedIn posts.** 899 are refused on the SOC market. Read them for certifications, rebrands
  and in-market releases before proposing any change to their question.
- **Split verdicts.** Of 303 stories judged more than once, 10 were admitted through one copy
  and refused through another (6 on ctem's global market, 4 on aisecurity). Cause unconfirmed.
  Trace step: for each pair, list the route and question each copy took. If a fix is needed it
  reads `articles.duplicate_of`, which the article pipeline already fills.
- **Social posts on ctem's global market.** 190 of 555 judged social posts scored 0.5 or more,
  36 of them between 0.5 and 0.6; the SOC market admitted none in that band. Trace step: compare
  that market's description with the others.

## State

See `docs/changes.md`, entry for 15 Nov 2026, for what has run on each site.
