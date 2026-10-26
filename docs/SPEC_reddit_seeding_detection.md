# Spec: detecting seeded Reddit posts in market topics

Status: draft, 26 October 2026. Owner: Oliver Rochford.
Scope: the monolith (this repository), market topics only, Reddit only in the first release.

## 1. What this is for

We want the market monitor to notice when a group of Reddit accounts posts buyer-style questions
that push a vendor, and to stop those posts from being counted as real buyer opinion.

On 26 October an analyst found such a group by hand. Five accounts posted in four subreddits within
four hours on 21 October 2026, and every post named Mate Security. Two of the posts were copies of
earlier posts with the vendor list edited. Six of the accounts were created in two batches. Our own
AI in the SOC briefing had used these posts as evidence in its Theme 7, "AI SOC Platform Adoption
Challenges", as if they were real practitioner questions.

Two things went wrong, and this spec addresses both:

1. Nothing in the system flagged the group. The analyst found it by reading.
2. The briefing counted seeded posts as buyer signal.

## 2. What the existing code does, and why it misses this case

### 2.1 saas account clustering

saas has a clustering pass in `app/social/cohorts.py` (in the saas repository, not this one). It links
two accounts only if they agree on three of four measures:

| Measure | Threshold | Fires for this case? |
|---|---|---|
| Shared follows | Jaccard ≥ 0.25 | Never. Reddit has no follow graph. |
| Topic similarity | cosine ≥ 0.60 | Sometimes. |
| Account creation dates | within 7 days | Only inside each of the two batches. |
| Near-identical posts | word-set Jaccard ≥ 0.70 | Only for the copied pair, which spans the two batches. |

No pair of accounts reaches three measures, so the pass finds no group. It also judges accounts. In
this case the stronger evidence is in the posts: when they went up, which vendors they name, and
which wording they reuse.

### 2.2 Market vendor matching

`market_corpus.attribute_vendors()` links a post to a vendor when the post contains one of the
vendor's reviewed keywords (`bw_brands.brand_keywords`, `product_keywords`). For the vendors in this
case the keywords are full names: "Mate Security", "Dropzone AI", "Prophet Security". Reddit posts use
short names: "Mate", "Dropzone", "Prophet". As a result:

- The 14 posts by the nine accounts produced vendor links for only 6 posts.
- "Mate" alone was never matched, so Mate's share of the discussion was undercounted.

This spec does not change `attribute_vendors()`. Short names would change vendor counts on every
market page, which needs its own review. The detector uses its own short-name matching (section 4.2).

## 3. Measurements taken while writing this spec

All figures are from the bugfixing site, market 2 (AI in the SOC), topic "Market Monitoring SOC
Automation", which holds 487 Reddit posts collected since late July 2026 by 294 distinct authors.
The script is reproducible (section 9, step 1).

1. **Copy check with vendor names masked.** We replaced every vendor name (full and short) with the
   word VENDOR, then compared the word sets of every pair of posts by different authors with at least
   30 distinct words. Of about 103,000 pairs, 102,944 scored below 0.3. Only four pairs scored 0.6 or
   higher:

   | Score | Post A | Post B |
   |---|---|---|
   | 0.98 | Frostvazmqnky_Mp_417, 9 Oct | Prestigious_Cat_6281, 21 Oct ("did any of them learn your environment") |
   | 0.92 | Willingt_Atronaut744, 7 Oct | Only-Brain-8961, 21 Oct ("migrating off SOAR, what broke first") |
   | 0.79 | InfamousHistorian168, 25 Aug | Maleficent_Wear422, 31 Aug ("how to evaluate AI SOC solutions") |
   | 0.62 | InfamousHistorian168, 27 Aug | MaleficentCollege324, 31 Aug ("AI SOC vs rebranded SOAR") |

   The first two are the Mate case. The second copy was not in the analyst's write-up. The last two
   are a second group nobody had flagged: three accounts created between 9 and 20 July 2026,
   reposting the same text in r/ciso, r/opsec and r/ComputerSecurity, with no vendor named.

2. **Burst check.** With short names included, 105 of the 487 posts name at least one vendor. We
   looked for any vendor named by three or more different authors in two or more subreddits within six
   hours. Over the whole period this happened only on 21 October, and only for posts in the Mate
   group. The burst check produced no false alarms in about 90 days.

3. **Account creation dates.** The monolith already stores Reddit account creation dates from Xpoz in
   `social_accounts.account_created_at` (315 Reddit accounts). All nine accounts in the Mate group are
   stored. Eight have a creation date. WatestacyrDisal881 has none, because the account no longer
   exists. The three accounts in the August group are stored with dates.

4. **Vendor marketing copy.** Mate Security has no stored website pages (`bw_entity_mentions` channel
   `owned_web`), but it has 106 of its own social posts (`owned_social`). "Context graph" appears in 12
   of them, and in the 2 October Reddit post that pitches a context graph.

What these numbers do not show: two known groups is a small sample, and both came from one market. The
thresholds below are set so both groups are flagged. Section 7 says how we check that they do not
also flag ordinary discussion.

## 4. Design

### 4.1 Overview

The detector runs per market, over the market topic's Reddit posts from the last 90 days. It has two
stages.

- **Stage 1** works on stored posts only. It costs no API calls and no model calls. It joins posts into
  candidate groups and measures post-level signals.
- **Stage 2** runs only on groups that stage 1 produced. It adds account-level signals, mostly from
  stored data, with a capped number of Xpoz lookups for accounts we have not seen before.

A rule then combines the signals into one of three grades: probable, possible, or none. Groups graded
none are not stored.

Every signal is a plain measurement computed in code. No language model decides whether a post is
seeded. This follows the rule that we do not use AI to check AI.

### 4.2 Vendor names for the detector

For each vendor in the market (`bw_market_brands`, role not `excluded`) the detector uses:

- the vendor's reviewed keywords, matched case-insensitively, as `attribute_vendors()` does; and
- a short name made by removing generic words ("Security", "AI", "Labs", "Inc", "Cyber", "SOC",
  "Systems", "Software", "Technologies") from each keyword. "Mate Security" gives "Mate";
  "Dropzone AI" gives "Dropzone". Short names must be at least three characters, and they match
  case-sensitively, so "mate" in "automated" or "my mate" does not count.

A vendor's `bw_brands.config` can override this. `config.short_names` (a list) replaces the generated
short names. `config.short_names = []` turns them off for that vendor.

The detector uses these names only for its own checks. They are not written to `bw_article_categories`.

### 4.3 Stage 1: forming groups

The detector builds a graph whose nodes are posts. It adds an edge between two posts in three cases:

1. **Copy edge.** The posts are by different authors, both have at least 30 distinct words after
   masking, they are no more than 90 days apart, and their masked word-set Jaccard is at least 0.60.
   Masking replaces every vendor name from 4.2 with the word VENDOR, so swapping one vendor for
   another does not hide a copy.
2. **Burst edge.** The posts are by different authors, they name at least one vendor in common, and
   they were posted no more than six hours apart. Burst edges are only kept inside a burst: a set of
   posts naming the same vendor within six hours from at least three different authors in at least
   two subreddits.
3. **Same-author edge.** The posts are by the same author. This brings an account's other posts in
   the topic into its group, which is how the 14 posts behind the nine accounts are found.

A group is a connected set of posts with at least three different authors. Same-author edges alone
cannot form a group, because a group needs a copy or burst edge to start from: the detector only adds
same-author edges to posts that already have a copy or burst edge.

### 4.4 Stage 1: post signals

For each group the detector records:

| Signal | Definition | Kind |
|---|---|---|
| **P1 Burst** | The group contains a burst (4.3, case 2). | Primary |
| **P2 Copy** | The group contains at least one copy edge. **P2+ Repeated copy**: two or more copy edges involving at least three accounts. | Primary |
| **P3 Anchor vendor** | One vendor is named in at least 80% of the group's posts that name any vendor, and in at least three posts. | Primary |
| **P4 Vendor copy** | A post shares a rare phrase with the anchor vendor's own content (owned_social and owned_web). A rare phrase is a run of two to four words, not all stop words, that appears in the vendor's own content and in fewer than 1% of the topic's posts. Needs P3. | Primary |
| **P5 Low engagement** | The median upvotes of the group's posts are below the median for their subreddits in the topic. | Supporting only |

If the anchor vendor has no stored own content, P4 is recorded as "not measurable", not as false.

### 4.5 Stage 2: account signals

For each distinct author in a group, the detector reads `social_accounts` (platform `reddit`). For
authors not stored there, it calls Xpoz for the account record only (a new identity-only method,
section 9 step 4). That call returns the creation date and karma with no post history and no model
call. Each run makes at most 25 such calls per market. Authors left over are marked "not looked up".

| Signal | Definition | Kind |
|---|---|---|
| **A1 Creation wave** | At least three of the group's accounts were created within 21 days of each other, or two were created on the same day. | Primary |
| **A2 Young accounts** | At least half the group's accounts were less than 12 months old at their first post in the group. | Primary |
| **A3 Missing account** | Xpoz reports an account as not found, or a stored account has no creation date and a fresh lookup fails. | Supporting only |
| **A4 Default or garbled handle** | Reddit's suggested pattern (Word_Word_1234, Word-Word-1234) or a handle with a letter run that has no vowel for five or more characters. | Supporting only |

A4 is supporting only. Many genuine Reddit users keep the suggested name, and most authors in this
topic have one.

### 4.6 The grading rule

No single signal can flag a group.

- **Probable**: at least two primary post signals (P2+ counts as two), and at least one primary account
  signal.
- **Possible**: one primary post signal and one primary account signal; or two primary post signals
  and no account signal.
- **None**: anything else. These groups are not stored.

Against the two known groups:

| Group | Post signals | Account signals | Grade |
|---|---|---|---|
| Mate, Sept to Oct 2026 | P1, P2+, P3, P4 | A1 (two batches), A2 | Probable |
| Unnamed, Aug 2026 | P2+ | A1 (created 9 to 20 July), A2 | Probable |

The output always describes structure. It never says who wrote the posts or why, and the page text
says so.

### 4.7 What is stored

Two new tables, created with an Alembic migration:

`market_seeding_groups`, one row per group per run:
`id`, `market_id`, `run_at`, `grade` (probable or possible), `signals` (JSONB: each signal with its
value and the evidence behind it, for example the copy pairs and their scores), `anchor_brand_id`
(nullable), `first_post_at`, `last_post_at`, `post_count`, `author_count`, `fingerprint` (text, see
below), `status` (open, dismissed), `dismissed_by`, `dismissed_at`, `dismiss_reason`.

`market_seeding_group_posts`: `group_id`, `article_uri`, `author`, `subreddit`, `role` (copy, burst,
same_author).

A group's `fingerprint` is the sorted list of its post URIs, hashed. If a later run finds the same
posts plus new ones, it updates the existing row instead of adding a new one: the detector matches an
open group that shares at least half its posts with the new group. A dismissed group stays dismissed
unless it gains a new account.

### 4.8 Where it shows up

1. **Market page.** A "Suspected seeding" panel lists open groups for the market: grade, date range,
   accounts, subreddits, anchor vendor, and a table of signals with their evidence, in the layout of
   the analyst's write-up. An admin can dismiss a group with a reason.
2. **MCP.** A new tool `get_seeding_groups(market, status="open")` returns the same data, so analysts
   can reach it from Claude.
3. **Briefings and themes.** `market_themes.cluster()` and the market briefing leave out posts that
   belong to a probable group, and the briefing states how many posts it left out and links to the
   panel. Posts in a possible group are kept, and the briefing marks them.

The first release has no push alert. Section 8 lists this as an open question.

### 4.9 When it runs

Once a day per market, as a step in the market monitor's `tick()` after collection and vendor
attribution. One run over 487 posts compares about 118,000 pairs of word sets, which takes a few
seconds in Python. If a topic grows past 5,000 Reddit posts in 90 days, the copy check will need a
blocking index (MinHash) instead of comparing every pair. The first release logs a warning at that size.

## 5. Goals and non-goals

Goals:
- Flag both known groups as probable on the bugfixing data.
- Keep probable groups out of the evidence that briefings and themes cite.
- Give analysts the evidence table, so they do not rebuild it by hand.

Non-goals for the first release:
- Naming who is behind a group.
- Platforms other than Reddit. The design should not prevent X or LinkedIn later, but they have
  different signals (X has a follow graph; LinkedIn has employer data).
- Changing `attribute_vendors()` or vendor counts.
- Reading comment threads under posts. Xpoz does not return Reddit post history or comments
  (`social_profile_service.py`), so whether accounts reply to each other is not measurable yet.
- saas. The saas clustering pass would need its own fix (a Reddit-aware rule), which this spec does not
  cover.

## 6. Risks

- **Two examples.** Thresholds fitted to two groups may flag ordinary discussion elsewhere. Section 7's
  sweep across every site is the check.
- **Short-name collisions.** A case-sensitive short name can still collide, for example a sentence that
  begins "Mate, ..." or a vendor called "Nua". The per-vendor override (4.2) is the fix, and the sweep
  will show which names collide.
- **Legitimate reposts.** A user who posts the same question in two subreddits is one author, so it is
  not a copy edge. Two colleagues sharing a template would be. P2 alone cannot reach probable unless the
  copying repeats across three accounts and the accounts look new.
- **Reddit removes posts.** A group whose posts Reddit has removed keeps its stored text, because we
  store posts when we collect them. That is the behaviour we want.
- **The 1,000-character body.** We store `summary`, not the full body, so a copy that differs only after
  the first 1,000 characters looks identical, and phrases past that point are not seen by P4.

## 7. How we will know it works

1. **Recall on known groups.** Both groups in section 4.6 are graded probable. This is a unit test
   built from stored post fixtures.
2. **False-alarm sweep.** Run stage 1 and stage 2 in read-only mode over every market topic with Reddit
   posts on every site, last 90 days. Read every group it grades. Each group is put in one of three
   buckets: looks seeded, looks organic, can't tell. If more than one in three probable groups looks
   organic, the thresholds are tightened before the detector writes anything.
3. **Briefing check.** Re-run the 26 October AI in the SOC briefing with the filter on and confirm that
   Theme 7 no longer cites the Mate posts, and that the briefing states how many posts were left out.

## 8. Open questions

1. Should a new probable group send an email? Who to, and how often?
2. Should the short-name matching in 4.2 later replace or extend `attribute_vendors()`, so Mate's
   Reddit mentions count in vendor coverage?
3. Should probable groups be visible to market subscribers on public market pages, or only to admins?
   Naming a vendor as the beneficiary of suspected seeding is a reputational claim.
4. The 90-day window would miss a campaign whose copies are further apart. Is 90 days enough?

## 9. Reproducing section 3

The measurement in section 3 was done with a throwaway script that does what step 1 describes, over
an export of the topic's Reddit posts (`articles` where `social_meta->>'platform' = 'reddit'` and
`topic = 'Market Monitoring SOC Automation'`, text = title plus summary) and the market's vendors
(`bw_market_brands` joined to `bw_brands`, market 2). Step 1 of the implementation plan makes it a permanent script.

## Detailed Implementation Plan

All paths are in this repository unless stated. Each step ends with something we can check.

### Step 1: measurement script

Add `scripts/seeding_measure.py`. It takes `--market-id` and `--days`, reads the topic's Reddit posts
and the market's vendors, and prints the copy-score histogram, the top copy pairs, every burst, and the
short names it generated. It writes nothing. It reproduces section 3 on bugfixing market 2.

### Step 2: pure detection module

Add `app/services/market_seeding.py` with functions that take plain data and touch no database:

- `vendor_terms(vendors) -> list[VendorTerms]`: full names and short names per vendor (4.2).
- `vendors_named(text, terms) -> set[int]`: brand ids named in a post.
- `mask_vendors(text, terms) -> str`.
- `copy_edges(posts) -> list[(uri_a, uri_b, score)]` (4.3 case 1).
- `bursts(posts) -> list[Burst]` (4.3 case 2).
- `build_groups(posts, copy_edges, bursts) -> list[Group]` (4.3).
- `post_signals(group, posts, vendor_content, topic_phrase_counts) -> dict` (4.4).
- `account_signals(group, accounts) -> dict` (4.5).
- `grade(post_signals, account_signals) -> "probable" | "possible" | None` (4.6).

All thresholds are module-level constants with a comment giving the measurement behind each.

Check: `tests/test_market_seeding.py` with fixtures copied from the stored posts of both known groups
(text, author, subreddit, timestamp) and their account creation dates. Both grade probable. A fixture of
ten unrelated posts from the same topic grades nothing.

### Step 3: database layer

Add the two tables in 4.7 with `alembic revision -m "market seeding groups"`. Add models to
`app/database_models.py`. Add read and write functions to `app/services/market_seeding_store.py`:
`load_posts(conn, market_id, days)`, `load_vendor_content(conn, brand_id)` (owned_social and owned_web
text via `bw_entity_mentions`), `load_accounts(conn, handles)`, `upsert_group(conn, market_id, group)`
(fingerprint matching as in 4.7), `list_groups(conn, market_id, status)`, `dismiss_group(...)`.

Check: migration applies on bugfixing; `upsert_group` run twice on the same group leaves one row.

### Step 4: identity-only Xpoz lookup

Add `SocialProfileService.fetch_identity(platform, handle)` to `app/services/social_profile_service.py`.
It calls `get_user` with the Reddit field set already defined in `_USER_FIELDS`, fetches no posts, makes
no model call, and upserts `handle`, `account_created_at` and karma into `social_accounts` without
overwriting an existing summary. A "not found" answer is recorded so A3 can use it.

Check: calling it for WatestacyrDisal881 records not found; calling it for a stored account changes
only the fields it fetched.

### Step 5: the run

Add `run_seeding_detection(conn, market_id, *, days=90, max_lookups=25, write=True)` to
`market_seeding_store.py`. With `write=False` it returns the groups without storing them; the sweep in
section 7 uses this. Call it from `app/tasks/market_monitor.py` `tick()` once per market per day, after
vendor attribution, inside its own try block so a failure does not stop the rest of the tick.

Check: one run on bugfixing market 2 stores both known groups as probable and nothing else; a second run
the same day adds no rows.

### Step 6: false-alarm sweep

Add `scripts/seeding_sweep.py`, which runs step 5 with `write=False` for every market on every site
that has Reddit posts, and writes a Markdown table of groups (grade, accounts, signals, first post text)
to a file. Read every row, sort it into the buckets in section 7, and adjust thresholds if needed before
step 7.

### Step 7: API, panel and MCP

- Route `GET /api/market-monitor/markets/{market_id}/seeding-groups` and
  `POST /api/market-monitor/markets/{market_id}/seeding-groups/{group_id}/dismiss` in
  `app/routes/market_monitor_routes.py`, admin-only for dismiss.
- The "Suspected seeding" panel in the Market Monitor UI (`ui-next/src/explore/mm/`), as a section of
  the Voices view (`views/Voices.tsx`), which already lists the social accounts behind a market's posts.
- MCP tool `get_seeding_groups` in `app/mcp_access/tools.py`.

Check: the panel on bugfixing shows both groups with their evidence; dismissing one hides it and records
who and why.

### Step 8: briefing filter

In `app/services/market_themes.py` `cluster()` and in `app/services/market_briefing.py`, drop posts in
open probable groups before clustering or citing, and mark posts in possible groups. Add a line to the
briefing giving the number of posts left out, with a link to the panel.

Check: section 7 item 3.

### Step 9: documentation

Add an entry to `docs/changes.md` and a short note on the market page's help text explaining what the
panel measures and what it cannot show.
