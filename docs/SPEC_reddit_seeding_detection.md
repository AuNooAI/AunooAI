# Spec: detecting seeded Reddit posts in market topics

Status: revision 3, 26 October 2026. Owner: Oliver Rochford.
Revision 2 applied the Elephant-Goldfish review in `docs/egm-review/reddit-seeding-detection/` and the
owner's decisions on it. Revision 3 widens the scope from one market topic to four watched themes,
collected from named subreddits, on two sites. Section 10 lists what changed in each revision.
Scope: the monolith (this repository, the per-customer AunooAI app), Reddit only.

## 1. What this is for

We want the market monitor to notice when a group of Reddit accounts posts in a coordinated way about a
market, and to stop those posts being counted as real buyer opinion.

**Seeding**, in this spec, means a coordination pattern: several accounts posting copied or synchronised
content about a market, from accounts created close together. The detector measures that pattern. It
never claims to know who wrote the posts or why, and nothing it shows says so.

On 26 October an analyst found such a group by hand (section 3.1). Two things had gone wrong:

1. Nothing in the system flagged the group.
2. The market front page's "being discussed" list had grouped the posts into a subject called "AI SOC
   Platform Adoption Challenges" (shown in the analyst's briefing as Theme 7) and treated them as real
   practitioner questions.

Revision 3 widens what the detector watches. A campaign that avoids our search keywords is never
collected, and so never judged. The detector therefore watches four **themes**: AI SOC, AI security
operations, AI security, and agentic security. Each theme has a list of subreddits and phrases (6.13),
and its posts are collected from those subreddits directly (6.14). Accounts flagged on one site are
shared with the other (6.15).

## 2. Goals and non-goals

Goals:

- Flag both known groups (section 3.1) on the bugfixing data, with no human step needed.
- Take the posts of high-confidence groups out of every market reader at once, including the one that
  produced Theme 7.
- Show admins the evidence for each group, so nobody rebuilds it by hand.
- List published market pieces that cited posts which were later excluded.
- Watch the four themes in their main subreddits, not only the posts our market keywords happen to
  find.
- Mark posts by accounts flagged on another site.

Non-goals for this release:

- Naming who is behind a group.
- Platforms other than Reddit. X has a follow graph and LinkedIn has employer data, so their signals
  differ.
- Changing `market_corpus.attribute_vendors()` or vendor counts (section 3.3).
- Reading comment threads. Xpoz, our paid social-data provider, returns no Reddit post history or
  comments, so whether the accounts reply to each other cannot be measured yet.
- An MCP tool. The MCP layer (`app/mcp_access/`) has no admin-only access, and the data is admin-only
  (section 6.11). The tool follows once admin scoping exists.
- saas, our separate SaaS product and repository. Its clustering pass needs its own Reddit-aware fix.
- Pooling posts from different sites into one detection run. Each site detects over its own posts.
  Only the list of flagged accounts is shared (6.15).
- Themes beyond the four named here. The design allows more, but each needs its own measurement.

## 3. Background

### 3.1 The known groups

All figures come from the bugfixing site (our development copy of the app, which holds real data),
market 2 ("AI in the SOC"), topic "Market Monitoring SOC Automation". That topic holds 487 Reddit posts
by 294 authors, collected since late July 2026.

**The Mate group.** The analyst's write-up named nine accounts, which wrote 14 posts in the topic
between 3 September and 21 October 2026. Under this spec's rules (section 6.4), six of the nine accounts
are linked:

- Five accounts posted in four subreddits within four hours on 21 October. Four of the five stored
  posts name Mate. The fifth, WinMammoth's, names Prophet and Torq in its stored text.
- Two of those posts copy earlier posts, with the vendor list edited:
  - Prestigious_Cat_6281 (21 Oct) copies Frostvazmqnky_Mp_417 (9 Oct), with Torq swapped for Mate.
  - Only-Brain-8961 (21 Oct) copies Willingt_Atronaut744 (7 Oct).
- Three of the linked accounts were created between 6 and 23 October 2025.

The other three accounts (OP-51, WatestacyrDisal881, MaufacturerOoypk5181) have no copy or burst link
to the rest, so the detector does not include them.

**The August group.** InfamousHistorian168, Maleficent_Wear422 and MaleficentCollege324 were created
between 9 and 20 July 2026. Between 25 and 31 August they reposted the same texts in r/ciso, r/opsec and
r/ComputerSecurity. No vendor is named. Nobody had flagged this group before the measurements in
section 4.

### 3.2 Why saas's account clustering misses it

saas has a clustering pass (`app/social/cohorts.py` in the saas repository). It links two accounts only
if they agree on three of four measures:

| Measure | Fires here? |
|---|---|
| Shared follows | Never. Reddit has no follow graph. |
| Topic similarity | Sometimes. |
| Creation dates within 7 days | Only inside a batch. |
| Near-identical posts | Only for the copied pairs, which span batches. |

No pair reaches three, so it finds nothing. It also scores accounts, while the stronger evidence here is
in the posts.

### 3.3 Why market vendor matching undercounts it

`market_corpus.attribute_vendors()` links a post to a vendor through the vendor's reviewed keywords
(`bw_brands.brand_keywords`, `product_keywords`). For these vendors the keywords are full names ("Mate
Security", "Dropzone AI"), but Reddit posts use short names ("Mate", "Dropzone"). Only 6 of the 14 posts
got a vendor link, and "Mate" alone never matched. This spec leaves `attribute_vendors()` alone,
because short names would change vendor counts on every market page. The detector does its own
short-name matching (section 6.3).

### 3.4 Why the market topic's Reddit coverage is too narrow

The topic's Reddit posts come from keyword searches. 568 of the 593 Reddit posts on bugfixing came
through Xpoz keyword searches made by the topic's keyword groups (`keyword_groups` 17 and 440). So the
detector sees only posts that contain one of the topic's keywords. The topic's most frequent subreddits
are job boards: r/jobboardsearch has 37 posts, r/securitycareeradvice 18 and r/secopsdaily 16. The
subreddits where the Mate group posted barely show up: r/asknetsec has 9 posts, r/cybersecurity 9,
r/information_security 5 and r/infosec 5.

### 3.5 Where Theme 7 came from

The subject "AI SOC Platform Adoption Challenges" is stored in `bw_market_topics`. It was written by
`app/services/market_topics.py`, which runs daily from `market_monitor.tick()` through `_refresh_topics`.
That code passes the market's recent headlines to a cheap model, which groups them into subjects.

`market_topics.compute()` reads posts through `market_corpus.articles()`. That function leaves out any
post whose market row has `bw_market_articles.review_verdict = 'excluded'`, and the term scan never
resets that field. About 20 other readers also go through `articles()` or honour the field: the report
page, metrics, publishing, the horizon chart, findings, the market routes and the MCP brand tools.

Twelve of the 13 Mate posts in `bw_market_articles` have no review verdict. The briefing's facts builder
(`market_briefing.build_facts`) reads only rows with `review_verdict = 'signal'`, so it did not cite
them.

## 4. Measurements

All of these come from the bugfixing data in section 3.1. Step 2 of the implementation plan turns the
throwaway scripts into a permanent one.

1. **Copy check.** We compared every pair of posts by different authors. Each post's words came from
   `market_corpus._content_words(title, summary, vendor_words)`, the function the market clustering
   already uses: lowercase, URLs removed, words of four or more characters, a stop list, vendor-name words
   removed. Removing vendor names exposes a vendor swap just as masking would.

   Of 102,949 pairs where both posts have at least 15 content words, only four score above 0.31:

   | Jaccard | Earlier post (author, date) | Later post (author, date) |
   |---|---|---|
   | 0.97 | Frostvazmqnky_Mp_417, 9 Oct | Prestigious_Cat_6281, 21 Oct |
   | 0.94 | Willingt_Atronaut744, 7 Oct | Only-Brain-8961, 21 Oct |
   | 0.74 | InfamousHistorian168, 25 Aug | Maleficent_Wear422, 31 Aug |
   | 0.64 | InfamousHistorian168, 27 Aug | MaleficentCollege324, 31 Aug |

   The next highest pair scores 0.31. A threshold of 0.50 sits in that gap. The median post has 68
   content words, and the shortest tenth have 23 or fewer.

2. **Burst check.** With short names included, 105 of the 487 posts name at least one vendor. The test:
   any vendor named by three or more authors in two or more subreddits within one six-hour window. It
   fired only on 21 October, and only for posts in the Mate group, which means no false alarms in about
   90 days.

3. **Account creation dates.** Only 68 of the 294 authors (23%) have a creation date stored in
   `social_accounts.account_created_at`, which comes from Xpoz. The accounts in both known groups are
   stored, except WatestacyrDisal881, whose Reddit account no longer exists.

4. **How often the account signals fire by chance.** We drew 20,000 random groups of authors (from the 68
   with dates) for each group size and applied each rule:

   | Rule | 3 accounts | 4 | 5 | 6 | 7 | 8 |
   |---|---|---|---|---|---|---|
   | Under 12 months old at first post, for at least half the group | 40% | 57% | 36% | n/m | n/m | n/m |
   | At least 3 accounts, and at least half the dated accounts, created within 21 days | 0.7% | 2.6% | 5.8% | 9.8% | 2.4% | 4.1% |

   (n/m: not measured.) 43% of these authors were under 12 months old at their first post, so "young
   account" is too common to count as evidence. The 21-day creation-wave rule catches both known groups.
   A 14-day window would miss the Mate group, whose October 2025 accounts span 17 days.

5. **Default-pattern handles.** 30 of the 68 dated authors (44%) have Reddit's suggested
   Word_Word_1234 pattern.

6. **Vendor marketing copy.** Mate has no stored web pages but 106 of its own social posts, and "context
   graph" appears in 12 of them. In the topic, the phrase appears in one post out of 487.

7. **The AI Security site.** We ran the same rules over the 723 Reddit posts in the AI Security site's
   market topic (since late July 2026). With the common-word filter in 6.3 they produce no groups.
   Without it, short-name collisions produce three burst groups and no copies.

8. **The full rule.** Run over the topic's last 90 days, the rules in 6.4 to 6.7 produce exactly two
   groups, and both are the known ones (Mate: 6 authors, 7 seed posts; August: 3 authors, 4 seed posts).
   Both grade probable. No other group forms, so there is nothing graded possible.

9. **Subreddit volume and Reddit's rate limit.** We fetched r/cybersecurity's free RSS feed for new
   posts: 100 posts covering about four days, so roughly 25 new posts a day. The next two requests,
   five seconds apart, were refused with HTTP 429 (too many requests). Every site on this host shares
   one address, and `HostGuard` pauses reddit.com for all of them after a 429. So the free feeds cannot
   carry daily collection from 16 subreddits on two sites, and collection goes through Xpoz (6.14).

These numbers cover two known groups in one market, and the chance rates rest on only 68 dated authors.
Section 8 explains how the thresholds are checked against every market before anything is excluded.

## 5. Alternatives considered

| Alternative | Why we did not choose it |
|---|---|
| Make saas's account clustering Reddit-aware, or port it to the monolith | It judges accounts, and three of its four measures do not work on Reddit (3.2). The posts carry the evidence, and the posts live in the monolith. |
| Burst alert only, with no groups | It would miss the August group, which has no vendor and no burst. It would also say nothing about copies or accounts. |
| Score accounts only | Account-age signals fire by chance for about half of random groups (4.4). Accounts only become evidence when post evidence already links them. |
| Ask an analyst to confirm every group | The owner's rule is to keep human review to a last resort. A measured automatic rule (6.7) reaches the needed confidence for the two known groups. The human step that remains is an optional undo (6.10). |
| Run only when an analyst asks | Nobody knew to ask about these groups. A daily run costs a few seconds per market and a capped number of lookups. |
| Embedding similarity (`articles.embedding` cosine) instead of word overlap | Word overlap separates the known copies cleanly (4.1) and is easy to explain on the panel. Embeddings would also catch paraphrased copies. The sweep (step 6) records the embedding cosine for every copy-candidate pair, so the two can be compared before release 2. |
| MinHash or locality-sensitive hashing from the start | About 103,000 pairs takes seconds. It is needed only past about 5,000 posts per window (6.12). |
| A model judges whether posts look seeded | We do not use a language model to check model or content quality where a measurement will do. Every signal here is arithmetic over stored data, so it can be checked and repeated. |

## 6. Design

### 6.1 Overview

Once a day per market, the detector:

1. loads the market topic's Reddit posts from the last 90 days;
2. links them into groups using copies, bursts and shared authors (6.4);
3. measures post signals (6.5) and account signals (6.6), looking up missing creation dates within a cap;
4. grades each group probable, possible or none (6.7);
5. excludes the posts of probable groups from every market reader (6.8), and restores posts that no
   longer qualify;
6. stores the run's groups for the admin panel (6.9).

Groups are recomputed from scratch on every run. Only two things persist between runs: each post's
exclusion state on its market row, and admins' dismissals.

### 6.2 Inputs

A run covers one **scope**: one market plus the themes mapped to it (6.13).

- **Topics:** `market_corpus.market_topic_name(market)`, plus each mapped theme's topic.
- **Posts:** `articles` rows where `topic` is one of those names and `social_meta->>'platform' =
  'reddit'`. A post does not need a market row to be detected. It does need one to be excluded (6.8).
  Theme posts that mention the market's vendors or phrases get a market row through the normal term scan
  (`market_corpus.scan`), which matches every article on the site whatever its topic. Rows that `article_visibility.decision_sql` hides
  (rejected ingests) are left out. Rows already excluded *for another reason* (`review_verdict =
  'excluded'` and `review_kind <> 'seeding'`) are left out too. Rows excluded for seeding stay in, so a
  later run can confirm or restore them.
- **Fields:** author is `social_meta->>'author'`, normalised the way
  `social_profile_service.norm_handle('reddit', …)` does, so it joins to
  `social_accounts.handle_canonical`. Subreddit is `social_meta->>'subreddit'`, lowercased. Upvotes are
  `social_meta->>'likes'`, and may be missing. Text is the title plus the summary. The summary is
  Reddit's post body, cut at 1,000 characters by the collector.
- **Time:** `social_meta->>'created_at'` when present, otherwise `publication_date`. Both are parsed to
  UTC with `daily_briefing_ranking.parse_publication_time()`, which handles the ISO shapes stored in that
  column. A post whose
  time cannot be parsed takes part in copy edges but not in bursts.
- **Window:** posts published within the last 90 days.

### 6.3 Vendor names

The detector starts from `market_corpus.vendor_name_terms(conn, market_id)`. That gives each vendor's
reviewed terms, the display-name fallback, `news_keyword_excludes` and `name_context`. To these it adds
short names:

- For each term, remove these generic words: Security, AI, Labs, Inc, Cyber, SOC, Systems, Software,
  Technologies, and a trailing ".ai" or ".io". If something changed and the rest is at least three
  characters, the rest is a short name. "Mate Security" gives "Mate", "Dropzone AI" gives "Dropzone", and
  "Prophet AI SOC Analyst" gives "Prophet Analyst". A term with nothing to remove gives no short name.
- A short name is dropped if its lowercase form appears, as a lowercase word, in 0.5% or more of the
  topic's posts in the window. Case-sensitive matching does not stop collisions with words that are
  capitalised in titles. On the AI Security site, "Prompt" (from SentinelOne's keyword "Prompt
  Security") and "Token" (from "Token Security") produced three false burst groups with 20 authors,
  and this filter removed all three. On bugfixing it drops "Elastic", "Detections", "Method",
  "Variance" and "Specialist", and leaves both known groups unchanged.
- A short name matches case-sensitively, on word boundaries (`(?<![\w-])Mate(?![\w-])`). So "automated",
  "my mate", "Mated" and "Mateo" do not match.
- `bw_brands.config.short_names` (a list) replaces the generated short names, and `[]` turns them off.
  The vendor's `news_keyword_excludes` apply to short-name matches as they do to full names.

The detector uses vendor names in two ways. For the copy check, all lowercase words of every vendor
term and short name go into `vendor_words`, which `_content_words()` removes. For bursts and the anchor
vendor, a post *names* a vendor if any term matches (case-insensitively) or any short name matches
(case-sensitively). None of this is written to `bw_article_categories`.

### 6.4 Forming groups

Posts are nodes. Edges are added in two passes.

**Pass 1: seed edges.**

- **Copy edge.** The two posts are by different authors, each has at least 15 content words (4.1), and
  their Jaccard similarity is at least 0.50.
- **Burst edge.** A burst is a set of posts that all name the same vendor and fall within six hours of
  the earliest of them, with at least three different authors and at least two different subreddits.
  Every post in a burst gets an edge to every other post in it. Bursts for the same vendor that share a
  post merge into one.

A post with at least one seed edge is a **seed post**. Seed posts by the same author are also linked to
each other. This matters when one account's two posts are each copied by a different account, as
InfamousHistorian168's were (3.1): without the link, each copy pair has only two authors.

Seed posts and these links are joined into connected components. A component with at least three
different authors is a **group**. Smaller components are dropped.

**Pass 2: context posts.** Each group also gets every other post its authors wrote in the window. These
**context posts** appear on the panel as evidence. They do not count towards any signal, they are not
excluded, and they add no further authors.

Run over the topic's last 90 days, these rules produce exactly two groups, which are the two known
ones. The Mate group has six authors and 7 seed posts, and the August group has three authors and 4 seed
posts (4.7).

### 6.5 Post signals

These are measured on the seed posts only.

| Signal | Definition | Counts towards the grade? |
|---|---|---|
| **P1 Burst** | The group contains a burst (6.4). | Yes |
| **P2 Copy** | The group has at least one copy edge. | Yes |
| **P2+ Repeated copy** | At least two copy edges, involving at least three accounts. It replaces P2 and counts as two. | Yes |
| **P3 Anchor outside the burst** | At least one vendor is named in at least 80% of the group's vendor-naming seed posts and in at least three of them, *and* in at least one seed post that is not part of a burst. Without the second condition, P3 would only restate P1. | Yes |
| **P4 Vendor copy** | Needs P3. A seed post shares a rare phrase with the anchor vendor's own content (`bw_entity_mentions` channels `owned_social` or `owned_web`). A rare phrase is two to four consecutive content words that appear in the vendor's own content and in fewer than 1% of the topic's posts in the window. If the vendor has no own content, P4 is "not measurable" and counts as false. | Yes |
| **Vendor swap** | In a copy pair, the earlier post names a vendor that the later post drops, and the later post names a vendor that the earlier one does not. The panel shows it as "Torq → Mate". | No, evidence only. It names which vendor a copy was edited towards. |
| **P5 Low engagement** | The median upvotes of the seed posts are below the median of the topic's posts in the same subreddits. Missing upvotes are ignored, and P5 is "not measurable" if fewer than half the seed posts have them. | No, evidence only |

### 6.6 Account signals

For each group author the detector reads `social_accounts` (platform `reddit`, by `handle_canonical`).
If the author has no row, or a row with no creation date that has not been looked up in the last 30 days,
the detector asks Xpoz for the account record (implementation step 4).

- Lookups go through the existing paid-call path in `social_profile_service.py` (`paid_call_guard` and
  `_charge`), so the shared ledger records them.
- Each run makes at most 25 lookups per market. A Reddit lookup costs 2 credits, so that is at most 50
  credits per market per day. Reddit has no daily budget cap in `xpoz_budget.BUDGETED` today.
- Groups are served in order of how many post signals they have.
- Authors left over are "not looked up" and are tried again on the next run.
- If Xpoz is down or out of quota (`ProfileLookupUnavailable`), the author is "not looked up", never "not
  found".

| Signal | Definition | Counts towards the grade? |
|---|---|---|
| **A1 Creation wave** | Among the group's authors with a creation date, at least three, and at least half of them, were created within one 21-day span. | Yes |
| **A2 Young accounts** | At least half the dated authors were under 12 months old at their first seed post. | No, evidence only (4.4) |
| **A3 Missing account** | Xpoz answered that the account does not exist. | No, evidence only |
| **A4 Default or garbled handle** | Reddit's suggested pattern, or a run of five or more letters with no vowel. | No, evidence only |

Authors with no creation date are left out of A1's count and denominator. If fewer than three authors in a
group have dates, A1 is "not measurable" and counts as false. A group whose A1 later becomes measurable is
regraded on that run.

### 6.7 Grading

- **Probable:** A1, plus at least two post points. Each of P1, P2, P3 and P4 is one point, and P2+ is two.
- **Possible:** A1 plus one post point, or at least two post points without A1.
- **None:** anything else.

So every probable group needs both post evidence and an account signal, and no single signal can make a
group probable. Under these rules, P2+ alone grades a group possible, never probable.

Against the known groups:

| Group | Post points | A1 | Grade |
|---|---|---|---|
| Mate | P1 (1), P2+ (2), P3 (1, with Dropzone and Prophet as anchor, see below) = 4 | Yes: three accounts created 6–23 Oct 2025, three of six dated | Probable |
| August | P2+ (2) | Yes: three accounts created 9–20 Jul 2026, three of three | Probable |

P4 is not counted for the Mate group. No seed post's text has been checked against the anchor vendors'
own posts yet: the only post containing "context graph" (2 October) is not a seed post.

The anchor vendor is not the vendor a campaign favours. In the Mate group, Dropzone and Prophet are each
named in 5 of the 6 vendor-naming seed posts, and Mate in 4. A vendor that a seeded post lists as a
comparison is named as often as the vendor it promotes. The vendor-swap evidence is what points to Mate:
Prestigious_Cat_6281's copy replaced Torq with Mate. So the panel never labels one vendor as the
beneficiary (6.11).

### 6.8 What a grade does

**Probable groups.** The detector writes to each seed post's market row in `bw_market_articles`. A seed
post with no market row is only reported on the panel, because no market reader shows it:

- `review_verdict = 'excluded'`
- `review_kind = 'seeding'`
- `review_reason`: one sentence naming the group's signals
- `review_check.seeding = {group_key, grade, run_at, prior_verdict, prior_kind, prior_reason}`

Before the first write it saves the row's previous verdict, kind and reason in `review_check.seeding`, so
they can be put back. Through `market_corpus.articles()` and the other readers in 3.5, this takes the
posts out of topics, themes, reports, metrics, findings and the briefing in one step.

**Possible groups.** No change to any row. They appear on the panel only.

**Restoring.** On each run, a post that is excluded for seeding, is still inside the 90-day window, and is
no longer a seed post of a probable group gets its prior verdict, kind and reason back, and loses
`review_check.seeding`. A post that has aged out of the window stays excluded: the evidence does not get
weaker with time.

**Later posts by flagged accounts.** An author is *flagged* in a market when any of their posts there is
excluded for seeding. Each run sets `review_check.seeding_author = {group_key, flagged_at}` on that
author's other posts in the market, including new ones. That mark is shown on the panel and in the post
lists, but it does not exclude the post. A later post is excluded only if it becomes a seed post of a
probable group itself.

### 6.9 What is stored

One Alembic migration, `mm_042`, adds two tables.

`market_seeding_runs` holds one row per completed run per market:

- `id`, `market_id`, `run_at`
- `window_days`
- `posts_scanned`
- `groups` (JSONB, every probable and possible group: `group_key`, grade, seed and context post URIs,
  authors, subreddits, vendor counts, vendor swaps, each signal with its value and evidence)
- `excluded_count`, `restored_count`
- `lookups_made`, `lookups_left`
- `error` (nullable)

The panel reads the latest row. `group_key` is the SHA-1 of the sorted seed post URIs. It labels a group
within a run and links its posts to the run, nothing more.

`market_seeding_dismissals` holds admin undo decisions:

- `id`, `market_id`, `group_key`
- `post_uris` (text[]), `authors` (text[])
- `dismissed_by`, `dismissed_at`, `reason` (required, at most 1,000 characters)

No other schema changes are needed. Exclusions live in existing `bw_market_articles` columns.
"Not found" from Xpoz goes into the existing `social_accounts.metadata` JSONB as `xpoz_not_found_at`.

### 6.10 Dismissing a group: the one human step

Under the owner's rule, human review is a last resort, used only where the data's reliability needs
it. The detector runs and excludes posts with nobody involved.

It still needs one human step, as an optional undo. An exclusion makes a claim about a named vendor and
removes posts from customer-facing pages, and the rule rests on two known examples. An admin can
therefore dismiss a group from the panel, with a reason. Dismissing it:

- restores its seed posts' prior verdicts at once;
- stops later runs excluding those posts again, as long as the recomputed group's seed posts are mostly
  covered by the dismissal (at least half of them in `post_uris`) and it adds no author outside
  `authors`. A group that gains a new author is graded again, and the panel notes the earlier dismissal.

Nothing waits for a human. If nobody ever opens the panel, the detector still works.

### 6.11 Where it shows up

- **Admin panel.** A "Suspected seeding" section in the Market Monitor's Voices view
  (`ui-next/src/explore/mm/views/Voices.tsx`), shown only to admins. Each group shows:
  - its grade and date range;
  - its authors with creation dates;
  - its subreddits;
  - every vendor named in its seed posts, with counts, plus any vendor swap ("Torq → Mate"). The panel
    does not label any vendor as the beneficiary;
  - a table of signals with their evidence (copy pairs with scores, burst times, the creation wave);
  - its seed posts and context posts, with links;
  - the published pieces that cited its posts (below);
  - a Dismiss button.

  The panel says that it measures coordination patterns, not authorship or intent.
- **Published pieces that cited excluded posts.** For each probable group, the panel lists the stored
  briefings (`bw_market_briefings`), front-page subject runs (`bw_market_topics`) and weekly posts
  (`bw_market_weekly_posts`) whose stored content contains a seed post's URI. Someone can then annotate or
  withdraw them. Release 1 lists them, and does not change them.
- **Briefings.** The briefing's facts gain one line: the number of posts excluded as suspected seeding in
  the briefing's period. The line has no link and no vendor name, because subscribers read briefings and
  the panel is admin-only.

### 6.12 When it runs

The detector is a market monitor source, `SOURCE_SEEDING = "seeding_detection"`, with a daily cadence.
`_poll_market` calls it after `_match_corpus`, gated by `_is_due(conn, market_id, SOURCE_SEEDING, now)`
and wrapped in `mc.open_run` / `close_run`, so source health sees failures. The work runs in
`asyncio.to_thread` on its own database connection, the way `_refresh_topics` does, so it never blocks
the event loop. An environment flag, `SEEDING_WRITE` (off by default), decides whether it changes market
rows. With the flag off it stores the run and changes nothing else.

One run over 487 posts compares about 106,000 pairs of word sets, which takes seconds. Above 5,000 posts
in the window (`SEEDING_MAX_POSTS`), the run skips the copy check, logs a warning, and records the skip in
the run row. A blocking index (MinHash) is a release 2 item.

### 6.13 Themes

A theme is a named set of subreddits and phrases on one site, mapped to that site's market. There are
four themes, on two sites.

| Site | Theme | Mapped market |
|---|---|---|
| bugfixing | AI SOC | 2, AI in the SOC |
| bugfixing | AI security operations | 2, AI in the SOC |
| aisecurity (aisecwire.com) | AI security | 1, AI Security |
| aisecurity | Agentic security | 1, AI Security |

**Security subreddits** (all four themes): r/AskNetsec, r/cybersecurity, r/Information_Security,
r/Infosec, r/netsec, r/ciso, r/sysadmin, r/SecOpsDaily, r/blueteamsec, r/dfir, r/opsec,
r/ComputerSecurity, r/cybersecurity_help.

**AI subreddits** (AI security and agentic security only): r/AI_Agents, r/mcp, r/LocalLLaMA.

**Phrases.** These are matched case-insensitively on word boundaries against the title and body:

- AI SOC: "AI SOC", "agentic SOC", "autonomous SOC", "AI SOC analyst", "SOC automation", "AI triage",
  "alert triage", "SOAR".
- AI security operations: "AI security operations", "AI for security operations", "AI SecOps",
  "agentic security operations", "AI detection engineering", "AI threat hunting".
- AI security: "AI security", "LLM security", "prompt injection", "AI red team", "AI firewall",
  "AI guardrails", "model security", "shadow AI", "AI governance", "AI-SPM".
- Agentic security: "agentic security", "agent security", "AI agent security", "MCP security",
  "MCP server", "tool poisoning", "agent identity", "non-human identity".

A post belongs to a theme if it is in one of the theme's subreddits and either contains one of the
theme's phrases or names a vendor of the mapped market (6.3). In the AI subreddits, an AI security or
agentic security post also needs a security word ("security", "attack", "vulnerability", "exploit",
"injection", "breach", "malicious"), because nearly every post there is about AI agents.

Each theme is stored as a keyword group (`keyword_groups`), with:

- `topic` = "Reddit Watch: <theme>";
- `providers` = `["xpoz"]` and `social_platforms` = `["reddit"]`;
- the phrases as its keywords;
- the subreddit list in a new `subreddits` column (JSONB);
- a new `theme_market_id` column naming the mapped market.

This reuses the existing collection, deduplication, ingest and relevance path.

### 6.14 Collecting Reddit by theme

The free RSS feeds are ruled out by the rate limit (4.9). Xpoz offers two routes:

- **A:** `reddit.search_posts(query=<phrase>, subreddit=<name>, start_date, end_date)`, one search per
  phrase per subreddit.
- **B:** `reddit.get_subreddit_with_posts(<name>)`, one call per subreddit, which returns its recent
  posts. The phrase and vendor filter then runs locally.

Route A costs phrases × subreddits searches. For the AI security theme that is 10 phrases × 16
subreddits = 160 searches, or 320 credits a day at 2 credits each. Route B costs 16 calls a day per
site if each call returns at least a day of posts. Before building, implementation step 11 measures
both routes on three subreddits for one day: how many posts each returns, how many pass the theme
filter, and what each costs. Route B is the default if it returns at least 24 hours of posts for
r/cybersecurity. Otherwise route A is used for the subreddits where B falls short.

**Measured 27 Oct 2026 (step 11, 28 credits): route B.** One `get_subreddit_with_posts` call costs
2 credits and returns the subreddit's latest 100 posts. For r/cybersecurity, the busiest, those 100
covered 22–26 Oct, four days. After the theme filter, 4 of 100 were kept in r/cybersecurity, 26 in
r/AskNetsec and 5 in r/AI_Agents. Route A searches returned 0–6 posts per call, at 2–4 credits each. So
every subreddit uses route B: 26 credits a day on bugfixing (13 subreddits) and 32 on the AI security site
(16). Xpoz's newest r/cybersecurity post was about 14 hours old.

Either way:

- **Budget.** Theme collection is charged to its own daily allowance per site, `reddit_theme` in
  `xpoz_budget` (`XPOZ_REDDIT_DAILY_CREDITS`, default 100). It is a separate key, not "reddit" in
  `BUDGETED`: that would have made every Reddit keyword search and account lookup refusable, and the
  default of 0 for budgeted platforms would have stopped them on every site. Theme collection stops for
  the day when the allowance is spent, and records the stop as a partial run.
- **Kept posts.** Only posts that pass the theme filter in 6.13 are kept. Posts that fail it are
  counted in the run diagnostics and discarded.
- **Upvotes.** Xpoz returns `score`, which the existing `_map_reddit` writes to `social_meta.likes`, so
  P5 has data for theme posts.
- **Overlap with the market topic.** A post already stored under the market topic is not stored again,
  because the existing deduplication on URL handles it. The detector reads both topics, so it sees the
  post once.

### 6.15 Sharing flagged accounts across sites

Each site has its own database, so an account flagged on bugfixing is unknown to the AI security site.
The two themes overlap, and a campaign can post into both.

A shared SQLite file, `/home/orochford/tenants/_shared/seeding_accounts.sqlite`, holds one row per
flagged account per site:

- `platform`, `handle_canonical`, `site`
- `market_id`, `group_key`, `grade`
- `flagged_at`, `cleared_at`

It follows the shared collector ledger (`app/services/shared_ledger.py`) for location, locking and
permissions. The directory must be mode 0777 with no sticky bit, because monolith sites run as
`orochford` and saas as `root`.

- When a site excludes a group (6.8), it writes the group's authors with grade probable.
- When a group is dismissed or its posts are restored, the site sets `cleared_at`.
- On each run, a site reads rows from other sites where `cleared_at` is empty. It then sets
  `review_check.seeding_author_elsewhere = {site, group_key, flagged_at}` on posts by those accounts.
- This mark is evidence on the panel. It does not count towards the grade and never excludes a post,
  because the other site's group is not in this site's data to check.

Only handles, sites and group keys are shared, never post text, so no customer's content crosses into
another customer's site.

## 7. Risks

| Risk | Mitigation |
|---|---|
| Thresholds fitted to two groups in one market flag ordinary discussion elsewhere | The cross-site sweep (step 6) runs before `SEEDING_WRITE` is turned on anywhere, with a fixed pass rule (section 8). |
| A wrong exclusion makes a reputational claim against a named vendor | Probable needs post evidence and A1. The panel and evidence are admin-only. Briefings carry only a count. An admin can undo a group in one action. |
| Two users share the same news link and produce near-identical text | Copy edges need 15 content words, and link posts with short bodies fall under that. The sweep lists every copy pair so this case can be measured. |
| Short-name collisions (a sentence starting "Mate, …", common-word names) | Case-sensitive matching on word boundaries, `news_keyword_excludes`, and the per-vendor `short_names` override. The sweep prints every short name with its match count. |
| Paraphrased copies get past word overlap | The sweep records embedding cosine for comparison. Embeddings are a release 2 candidate (section 5). |
| The 1,000-character body hides differences or phrases past that point | Accepted for release 1. The copies found so far differ in their first 1,000 characters. |
| Xpoz spend grows with markets | At most 25 lookups (50 credits) per market per day, logged in the shared ledger. Accounts found are stored, so a second lookup is rare. |
| Scale: all-pairs comparison | Bounded by `SEEDING_MAX_POSTS`, then skipped with a warning (6.12). Theme collection keeps only filtered posts. At about 25 new posts a day in the busiest subreddit, the filtered volume should stay well under the bound. The run row records the count. |
| Theme collection costs more than expected | A daily credit cap per site (6.14). Step 11 measures the cost before any theme collects. |
| Theme phrases pull in noise ("SOAR" in r/sysadmin, "MCP server" in r/LocalLLaMA) | The sweep (step 6) and the first week of theme runs report filter pass rates per phrase and per subreddit. Phrases that mostly pass off-topic posts are removed. |
| The shared account file links two customers' data | Only handles, site names and group keys are shared, never post text. A flag from another site is evidence only. |
| A popular subreddit bans or restricts posts | The collector records zero posts for that subreddit, and source health shows it. |
| Restoring a post overwrites a verdict a reviewer set after the exclusion | Restore only touches rows whose `review_kind` is still `seeding`. |

## 8. How we will know it works

1. **Recall.** Both known groups grade probable in unit tests built from their stored posts and account
   dates.
2. **False-alarm sweep (step 6).** The detector runs read-only with no lookups on every customer site
   with Reddit posts in a market topic, last 90 days. The person running the implementation (the
   implementing agent) sorts each probable and possible group into "copy or burst evidence is real",
   "organic", or "can't tell", using the measured signals, and writes the table to the sweep report.
   - If more than one probable group in five is organic, the agent tightens thresholds in this order:
     the copy Jaccard (0.50 to 0.60), then the A1 share (half to two thirds), then the burst window (6
     to 3 hours). After each change the sweep re-runs.
   - "Can't tell" groups count as organic for this rule.
   - `SEEDING_WRITE` is turned on only when the rule passes.
3. **Theme 7 check.** With writes on, on bugfixing market 2, the next `market_topics` run no longer
   includes the Mate or August seed posts in any subject, and `bw_market_articles` shows them as
   `excluded` / `seeding` with their prior verdicts saved.
4. **Undo check.** Dismissing a group restores every seed post's prior verdict, and the next run does not
   exclude them again.

## 9. Open questions

1. Should a new probable group send an email? Who to, and how often?
2. Should short-name matching later extend `attribute_vendors()`, so Mate's Reddit mentions count in
   vendor coverage?
3. Is 90 days the right window? A campaign whose copies are further apart would be missed.
4. Should the August group's pattern (copies with no vendor) be reported differently, since nobody is
   named as gaining from it?
5. Should r/netsecstudents and r/AutoGPT join the security list? The Mate group posted in both, but
   they are not in the agreed list.
6. Should a flag from another site count towards the grade once the sweep shows how often flagged
   accounts reappear across sites?

## 10. Changes

### Build changes (27 Oct 2026)

Found while building, and applied in the code:

- **Hidden posts are evidence (6.2).** Posts that readers already leave out (hidden by the relevance
  decision, or excluded from the market for another reason) are loaded, marked `hidden`, and take part
  in detection. They can't be excluded again. On bugfixing market 2 the relevance decision hides 291 of
  502 Reddit posts, and one August copy is excluded as off-topic; leaving them out lost the August group.
- **Short names need three posts to count as common words (6.3).** In a small topic one stray lowercase
  "mate" is already over 0.5%. On the measured topics this changes nothing.
- **P4 uses runs of three or four words, and needs two shared phrases in one post (6.5).** With two-word
  runs, P4 fired on the Mate group from everyday phrases ("don't want", "walking into") matched against
  Dropzone's 300 own posts. With the change, P4 is off for both known groups, as 6.7 expected. Across the
  topic, 9 of 96 vendor-naming posts still share a rare three-word run with that vendor's own content,
  mostly real quotes of vendor text.
- **Migrations are `mm_043` and `mm_044`.** `mm_042` was already taken (`market_log_networks`).
  `market_seeding_runs` also has `wrote` and `diagnostics` columns.
- **Xpoz answers a missing account with an empty record (6.6).** WatestacyrDisal881 came back as a
  `RedditUser` with every field empty, not an error. `fetch_identity` treats a record with no id and no
  username as "not found".
- **The theme allowance is its own key (6.14).** See 6.14.
- **The panel hides itself for non-admins.** The route answers 403 to anyone who is not an admin, and the
  panel then renders nothing, so it needs no separate role check.

### Revision 3

- The detector covers four themes (AI SOC, AI security operations, AI security, agentic security) on
  two sites, each with named subreddits and phrases (6.13).
- Themes are collected from their subreddits through Xpoz, with the route chosen by measurement and a
  daily credit cap. The free RSS feeds were ruled out by Reddit's rate limit (4.9, 6.14).
- A run covers a market plus its mapped themes (6.2). Posts without a market row are reported but not
  excluded (6.8).
- Flagged accounts are shared between sites through a shared SQLite file, as evidence only (6.15).
- Short vendor names that are common words in the topic are dropped (6.3, 4.7).

### Revision 2

From the review and the owner's decisions:

- The exclusion now lives on the post's market row, which every reader honours. The per-reader filters
  are gone.
- Groups are recomputed each run, and only dismissals persist. The fingerprint and overlap matching are
  gone.
- Grading requires A1. P1 and P3 no longer double-count. A2, A3, A4 and P5 are evidence only. A1 scales
  with group size.
- The copy check reuses `_content_words()`, with a measured threshold of 0.50.
- Vendor names build on `vendor_name_terms()`.
- Seed posts by one author are linked, which the August group needs.
- The panel shows vendor counts and vendor swaps, never a single beneficiary. A simulation showed that
  the most-named vendor in the Mate group is Dropzone or Prophet, not Mate.
- Flagged authors' later posts are marked, not excluded.
- The panel is admin-only. The MCP tool is deferred.
- Dismissal is the only human step, and it is an optional undo (owner's rule, amended 26 Oct 2026).
- The schedule uses the market monitor's source pattern, with writes behind a flag until the sweep passes.
- Added an Alternatives section, measured base rates, and the correct source of Theme 7.

## 11. Detailed Implementation Plan

All paths are in this repository. Each step ends with a check.

### Step 1: pure detection module

Add `app/services/market_seeding.py`. It contains functions over plain data, with no database access:

- **Vendors:** `short_names(term)`, `vendor_matchers(vendor_terms)` (built from `vendor_name_terms()`
  output, 6.3), `vendors_named(text, matchers)`, `vendor_words(vendor_terms)`.
- **Groups:** `copy_edges(posts)`, using `market_corpus._content_words()`; `bursts(posts)`;
  `build_groups(posts, copy_pairs, burst_sets)`, which returns groups with seed and context posts (6.4).
- **Signals:** `post_signals(group, topic_phrase_counts, vendor_phrases, subreddit_medians)` (6.5);
  `account_signals(group, accounts)` (6.6); `grade(post_signals, account_signals)` (6.7).
- **Phrases:** `phrase_counts(posts)`, the two-to-four-word phrase document counts over the window, which
  P4 needs.

Posts, groups and signals are dataclasses defined in the module. Each threshold is a module-level
constant with a comment giving the measurement in section 4:

- `COPY_MIN_WORDS = 15`
- `COPY_JACCARD = 0.50`
- `BURST_HOURS = 6`, `BURST_MIN_AUTHORS = 3`, `BURST_MIN_SUBS = 2`
- `ANCHOR_SHARE = 0.8`
- `PHRASE_RARE = 0.01`
- `WAVE_DAYS = 21`, `WAVE_MIN = 3`, `WAVE_SHARE = 0.5`
- `GROUP_MIN_AUTHORS = 3`

Check: `tests/test_market_seeding.py`, with fixtures in `tests/fixtures/market_seeding/` (JSON copies of
the known groups' posts and account dates, plus 20 unrelated posts from the topic). It must show:

- Both known groups grade probable, and the unrelated posts form no group.
- Short names: "Mate" matches; "automated", "my mate" and "Mateo" don't; `short_names: []` turns them off.
- P3 is false when the anchor appears only inside a burst.
- Seed posts by one author join two copy pairs into one group (the August fixture).
- The vendor swap for the Mate fixture is Torq → Mate.
- P4 is "not measurable" with no own content.
- A1 ignores undated authors and is "not measurable" below three dated authors.
- Every grade boundary in 6.7 holds.
- The burst window is anchored at the earliest post: posts at 0h, 5h and 7h form no burst of three.

### Step 2: measurement script

Add `scripts/seeding_measure.py`, which imports step 1's module. It takes `--market-id` and `--days`, and
prints the copy-score histogram, the top 20 pairs, every burst, each short name with its match count,
and the chance rates of A1 and A2 over random author groups (as in 4.4). It writes nothing.

Check: on bugfixing market 2 it prints the four pairs and the 21 October bursts from section 4.

### Step 3: migration

Add `alembic/versions/mm_042_market_seeding.py` (`revision = 'mm_042'`, `down_revision = 'mm_041'`),
creating the two tables in 6.9 with an index on `(market_id, run_at DESC)` and on
`(market_id, group_key)`. Follow the other `mm_*` files: raw SQL, applied by name
(`alembic upgrade mm_042`), because the repository has more than one head. Add no ORM models: the
market code uses raw SQL.

Check: it applies and downgrades cleanly on bugfixing.

### Step 4: identity-only Xpoz lookup

Add `SocialProfileService.fetch_identity(db, platform, handle)`, which is synchronous like `_fetch_sync`.
It calls `get_user` with `_USER_FIELDS['reddit']` through the same guard and `_charge` path, with no
posts and no model call. Then:

- **Found:** a narrow `UPDATE` (or `INSERT` for a new handle) of `handle`, `handle_canonical`,
  `account_created_at` and `metadata.xpoz_identity_at`. It does not touch `summary`, `topics`,
  `sample_posts` or `brand_context`, which `_upsert` would overwrite.
- **`get_user` returns no user** for a well-formed handle: set `metadata.xpoz_not_found_at`.
- **`ProfileLookupUnavailable`:** raise it to the caller, which marks the author "not looked up".

Check: unit tests with a mocked Xpoz client cover all three cases, and an existing summary survives a
lookup. One live call on bugfixing for WatestacyrDisal881 records which answer Xpoz actually gives for a
deleted account. The result is written into section 6.6.

### Step 5: the run, with writes off

Add `app/services/market_seeding_store.py`:

- `load_posts`, `load_accounts`, `load_vendor_content`, `subreddit_medians` (6.2, 6.5);
- `apply_exclusions(conn, market_id, groups, run_at)` and `restore_posts(...)` (6.8);
- `mark_flagged_authors(...)` (6.8);
- `published_citations(conn, market_id, uris)` (6.11);
- `dismiss_group(conn, market_id, group_key, user, reason)` (6.10);
- `run_seeding_detection(conn, market_id, *, write, max_lookups)`, which stores the run row whatever
  happens, and changes market rows only when `write` is true.

`run_seeding_detection` commits its own transaction.

In `app/tasks/market_monitor.py`, add `SOURCE_SEEDING` and its daily cadence, and call the run from
`_poll_market` after `_match_corpus`, as in 6.12. Pass
`write=os.getenv('SEEDING_WRITE') == '1'` and `max_lookups=25`.

Check: with the flag off, one tick on bugfixing stores a run row listing both known groups as probable
and changes no `bw_market_articles` row. A second tick the same day does not run, because of `_is_due`.

### Step 6: false-alarm sweep

Add `scripts/seeding_sweep.py`. It runs `run_seeding_detection(write=False, max_lookups=0)` without
storing a run, for every market in the current site's database. It writes
`docs/egm-review/reddit-seeding-detection/sweep_<site>.md` with each group's grade, authors, signals,
first seed post (300 characters), and the embedding cosine of each copy pair.

Run it from each customer site's tree in turn, using that site's `.venv` and `.env`. The site list is
the tenant directories under `/home/orochford/tenants/` that have a market with Reddit posts. Then apply
section 8, item 2, and record the outcome in this spec.

Check: a sweep report exists for every listed site, and the pass rule is met before step 7.

### Step 7: turn writes on

Set `SEEDING_WRITE=1` on bugfixing first, then on the other sites that passed the sweep.

Check: section 8, item 3.

### Step 8: API and admin panel

- **Routes,** in `app/routes/market_monitor_routes.py`, both behind `require_admin` from
  `app/security/session.py`:
  - `GET /api/market-monitor/markets/{market_id}/seeding` returns the latest run row, plus each group's
    published citations and any dismissal.
  - `POST /api/market-monitor/markets/{market_id}/seeding/{group_key}/dismiss`, with body `{reason}`.
- **Client:** add `getSeeding()` and `dismissSeedingGroup()` with their types to
  `ui/src/services/marketMonitorApi.ts`.
- **Panel:** add a `SeedingPanel` component under `ui-next/src/explore/mm/views/voices/`, and render it in
  `Voices.tsx` only when the session is an admin, using the role check the app's other admin-only UI uses.
- **Build:** run `ui-next/deploy.sh`.

Check: on bugfixing, an admin sees both groups with their evidence and a non-admin gets 403 from the
route. Section 8, item 4 passes.

### Step 9: briefing line

In `market_briefing.build_facts`, add `seeding_excluded`: the count of the market's rows with
`review_kind = 'seeding'` whose post date falls in the briefing's period. Render it in `_render_facts`
as one sentence. If the count is zero, render nothing.

Check: a briefing generated for bugfixing market 2 over October states the count.

### Step 10: documentation (see also steps 11–14)

Add an entry to `docs/changes.md`. The panel's help text, inside `SeedingPanel`, says what each signal
measures and that the panel shows coordination patterns, not who wrote the posts.

Check: the entry exists, and the help text names every signal in 6.5 and 6.6.

### Steps 11–14: widen to themes

These steps can start once step 5 is in place. Theme posts take part in detection only after step 13,
and the sweep in step 6 is re-run once they are flowing, before `SEEDING_WRITE` is turned on for theme
posts.

#### Step 11: measure the collection route

Add `scripts/reddit_theme_route_probe.py`. For r/cybersecurity, r/AskNetsec and r/AI_Agents, it runs
route A (with three phrases) and route B (6.14) once each, through the existing Xpoz guard. It prints:

- posts returned and the time span they cover;
- posts that pass the theme filter;
- credits charged.

The probe costs at most 30 credits. Record the result in section 6.14 and choose the route.

Check: the result and the chosen route are written into 6.14.

#### Step 12: theme storage and the theme filter

- **Migration `mm_043`:** add `subreddits JSONB` and `theme_market_id INTEGER` to `keyword_groups`.
- **Theme groups:** add `scripts/seed_reddit_themes.py`, which inserts the four keyword groups in 6.13 on
  the site it runs from (two per site). Their `is_active` starts false.
- **Filter:** add `theme_filter(post, theme, vendor_matchers)` to `app/services/market_seeding.py`,
  implementing the membership rule in 6.13. Unit tests cover the phrase match, the vendor match, and the
  extra security word in AI subreddits.

Check: the migration applies on both sites, and each site has its two theme groups.

#### Step 13: theme collection

- **Collector:** in `app/collectors/xpoz_collector.py`, when the keyword group has `subreddits`, collect
  Reddit with the route chosen in step 11, keep only posts that pass `theme_filter`, and record discarded
  counts in the run diagnostics.
- **Budget:** add Reddit to `xpoz_budget.BUDGETED`, with `XPOZ_REDDIT_DAILY_CREDITS`.
- **Detection scope:** extend `load_posts` (step 5) to read the mapped themes' topics.
- **Rollout:** turn on the theme groups on bugfixing, then on aisecurity after one day of runs.

Check: after one day, each theme topic holds posts from its subreddits, the credits charged are within
the cap, and the next seeding run's `posts_scanned` includes them.

#### Step 14: shared flagged-account list

Add `app/services/seeding_shared.py`. It follows `shared_ledger.py` for the path
(`AUNOO_SHARED_SEEDING_PATH`, default `/home/orochford/tenants/_shared/seeding_accounts.sqlite`), the
directory mode and locking. It provides:

- `flag_accounts(site, market_id, group_key, grade, handles)`;
- `clear_accounts(site, group_key)`;
- `flagged_elsewhere(site, handles)`.

Call the first two from `apply_exclusions`, `restore_posts` and `dismiss_group`. Call the third from
`run_seeding_detection` to set `review_check.seeding_author_elsewhere` (6.15).

Check: a group excluded on bugfixing marks posts by its authors on aisecurity on that site's next run,
and dismissing it on bugfixing clears the mark.

