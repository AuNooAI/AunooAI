# Spec: three fixes from the news and social processing review

_15 Nov 2026. Status: proposed, nothing built. Revised the same day after a five-stage review;
the reports are in `docs/egm-review/08e_NEWS_PROCESSING_REVIEW_FIXES_SPEC/`. Site: bugfixing
(database `test`), checkout `98b646da` on branch `fix/ingest-pipeline-spec`._

## Problem

On 15 Nov we compared how the site processes news and social posts with two published papers
and the open-source libraries for the same steps. We then checked each idea from that
comparison against the earlier ingest specs and against live data. Two are defects we measured
in production data and one is a defect found by reading the code. The rest are ruled out (see
"Checked and not in this spec").

1. **The headline translation step rewrites English headlines.** It replaced
   "Nvidia, KAIST tackle Korean AI's data shortage" with "Samsung, SKT unveil 5G-ready
   chipsets". It changed 26 approved English headlines in the 14 days to 15 Nov.
2. **Keyword search is case-sensitive.** A search for "sekoia" finds 17 of the 317 articles
   that contain the word.
3. **The relevance floor can fall to zero when its database read fails.** We found no case of
   this in the service log.

## Terms

- **Relevance floor.** The lowest relevance score an article may have and still be accepted
  into a topic. The site-wide value on bugfixing is 0.4 (table `keyword_monitor_settings`). A
  **keyword group** (a set of search terms that feeds one topic, table `keyword_groups`) or an
  RSS feed can set its own.
- **Approved.** An article with `ingest_status = 'approved'`: it passed the relevance floor and
  the AI analysis step, and readers can see it.
- **Function words.** Short common words such as "the", "is", "der", "les". The translation
  code keeps one list for English (`_ENGLISH_STOPWORDS`) and one for German, French, Spanish,
  Italian, Dutch and Portuguese (`_FOREIGN_STOPWORDS`) in `app/utils/title_translation.py`.
- **The loose rule.** `looks_english()` (`title_translation.py:126`). A Latin-script headline
  counts as English only if it has no accented letter and at least one English function word.
- **The strict rule.** `looks_english_text()` (`:143`), already used for post bodies and
  summaries. A Latin-script text counts as foreign only when it has more foreign function words
  than English ones, or the two counts tie and it has an accented letter. Both rules send any
  text that is more than 15% non-Latin script to the model.
- **Translation model.** `nova-lite`, set by `TRANSLATION_MODEL` in the same file.
- **Auspex.** The site's research assistant. It answers a question by searching stored
  articles (`app/services/auspex_tools.py`).
- **The facade.** `app/database_query_facade.py`, the class most database reads go through.

## Goals

1. An English headline is stored as it arrived.
2. A keyword search finds an article whatever the capitalisation of the word in it.
3. A failed read of the relevance floor never lets an article in at a floor of zero.

## Non-goals

- Better translations. A headline that still reaches the model can still be mistranslated.
- Faster keyword search. See "Open items".
- Feeds and groups that are configured with a floor of zero. That is a setting, and it stays.
- The ideas under "Checked and not in this spec".

## Fix 1: stop the translation step rewriting English headlines

### Fix 1: problem

When a headline does not look English, we send it to the translation model and store what
comes back as the title. The original moves to `original_title`. In the 14 days to 15 Nov the
model changed 28 approved headlines whose original was plain ASCII. Two were real translations
(one Italian, one Norwegian). The other 26 were English already:

| What arrived | What we stored | What went wrong |
|---|---|---|
| Nvidia, KAIST tackle Korean AI's data shortage (koreaherald.com) | Samsung, SKT unveil 5G-ready chipsets | invented story |
| Nvidia CEO Jensen Huang steps down following scandal, AI stocks fall (jpost.com) | Intel CEO Pat Gelsinger to step down, AI stocks tumble | invented story |
| Macron wants AI ban wherever it threatens children (three outlets) | Macron veut interdire l'IA partout où elle menace les enfants | English turned into French |
| Hamile explosion: Gov't revises curfew hours (citinewsroom.com) | Pregnant explosion: Government revises curfew hours | a place name treated as a word |
| Israeli forces shoot dead 14-year-old in West Bank: Palestinian officials (thehindu.com) | Israel shoots dead 14-year-old Palestinian in West Bank, officials say | attribution changed |

This query returns all 28:

```sql
SELECT original_title, title, news_source, first_seen_at::date
FROM articles
WHERE first_seen_at > now() - interval '14 days' AND ingest_status = 'approved'
  AND original_title IS NOT NULL AND original_title !~ '[^\x01-\x7F]'
  AND lower(original_title) <> lower(title)
ORDER BY first_seen_at;
```

Across all time and every status, 1,798 stored rows have a plain-ASCII original and a different
title. 114 of them are approved.

### Fix 1: cause

`english_title()` (`title_translation.py:285`) decides with the loose rule. Headlines often
have no function word at all, for example "Penguin Solutions Introduces High-Bandwidth SMART
Modular MRDIMMs". On 17,366 news headlines from the 14 days to 15 Nov the loose rule sent 1,826
to the model (10.5%).

The prompt tells the model to return an English headline unchanged. It did not for the 26
above. The code checks the answer only for length, script, and whether it equals the input
(`translate_title`, `:196-224`, and `:294`).

`english_title()` has two callers: `english_fields()` (`:344`), which runs when a collected
article is first stored, and the analysis step (`app/analyzers/article_analyzer.py:423`). Two
scripts apply the loose rule on their own and call the model with their own prompt:
`scripts/backfill_english_titles.py:88` and `scripts/backfill_english_text.py:133`.

### Fix 1: change

1. In `english_title()`, replace `looks_english(title)` with `looks_english_text(title)`. On
   the same 17,366 headlines the strict rule sends 32 to the model, and none of the 26.
2. Make the same one-word change at `scripts/backfill_english_titles.py:88` and
   `scripts/backfill_english_text.py:133`. Without it, one re-run of the first script sends the
   repaired rows back to the model: it selects rows with no `original_title` whose title fails
   the loose rule.
3. Update the module docstring (`title_translation.py:11-22`), which describes the loose rule.

`looks_english()` stays. `app/services/market_assessment.py:1270` uses it to compare the
languages of two headlines, which is a different job.

There is no prompt change and no new check on the model's answer.

### Fix 1: what we give up

- **A foreign headline with no accent and no listed function word is no longer translated.**
  Two of the 28 are in this group:
  - "APT Turla, hacker russi violano email governo Romania su Nato e Ue"
  - "Microsoft-aksjen stiger etter at Ignite-konferansen setter AI-vekst i fokus"

  Such an article shows its original headline over an English summary, because the analysis
  prompt answers in English. This is the case to watch on a site that collects German or
  Scandinavian news. Japanese, Chinese, Cyrillic and accented headlines are sent as before.
- **A headline that still reaches the model can still be mistranslated.** This fix removes the
  English headlines from the model's input. It does not check the answer.

### Fix 1: repair of stored rows

The repair makes stored rows match the strict rule. It reverts a row to its original headline
when the strict rule says the original was English. That includes rows like the two foreign
examples above: their correct translations are reverted too. By the 2-in-28 rate, that is on
the order of 100 of the 1,798 rows. We accept this for stored rows as we do for new ones, and
the backup file restores any row.

New script `scripts/restore_rewritten_english_titles.py`, modelled on
`scripts/backfill_english_titles.py` (same database access, run from the site's tree as the
service user, `--dry-run` as an explicit flag, `--limit N`).

- **Selects** rows of any `ingest_status` where `original_title IS NOT NULL`,
  `original_summary IS NULL`, and `looks_english_text(original_title)` is true. The test runs
  in Python, so the script first selects, then updates. The `original_summary` condition leaves
  out social posts whose title was built from a translated body.
- **Writes a backup first**: one JSON line per selected row with `uri`, `title` and
  `original_title`, to the path given by a required `--backup` argument. It refuses to run if
  the file exists.
- **Updates** each row with `SET title = original_title, original_title = NULL WHERE uri = :u
  AND original_title = :o`, so a row changed since the select is skipped.
- **`--undo <backup file>`** sets `title` and `original_title` back from the file.
- **`--dry-run`** prints the row count and 50 random pairs. It is information for the operator,
  not a pass or fail.

What the repair leaves alone:

- **The analysis cache** holds rewritten titles (`article_analyzer.py:437`). It expires after
  24 hours (`app/analyzers/cache.py:15`), so the repair runs at least 24 hours after the code
  change is live and needs no purge.
- **Embeddings, duplicate links and pages already published** are not refreshed.

The code change does not wait for the repair. It ships first.

### Fix 1: tests

Add to `tests/test_ingest_translation_and_collectors.py`, which already tests
`looks_english_text`. The fake model records each call and returns a fixed English answer.

- **Not sent.** For each of these, `english_title()` returns the headline unchanged with no
  original, and the fake records zero calls:
  - the five "What arrived" headlines in the table above
  - "Penguin Solutions Introduces High-Bandwidth SMART Modular MRDIMMs"
- **Sent.** For each of these the fake records one call and its answer is stored:
  - "Macron veut interdire l'IA partout où elle menace les enfants"
  - "Die Regierung plant neue Regeln und der Bundestag stimmt zu"
  - "トヨタ、全固体電池を発表"
- **Known misses.** The Italian and Norwegian headlines above record zero calls. The test
  states that this is the accepted cost, so a later change to the word lists shows up.

A fake that raises would not work: `translate_title()` catches every exception and returns
nothing, which looks the same as never calling the model.

## Fix 2: make keyword search ignore case

### Fix 2: problem

`search_articles()` in the facade matches the keyword with SQL `LIKE`, which is case-sensitive
in PostgreSQL (`app/database_query_facade.py:5874-5879`, and `:5868` for tags). Auspex
lowercases every search term, acronyms included, before it calls the function
(`app/services/auspex_tools.py:914-934`, call at `:987-988`). Its keyword search therefore
misses any article that capitalises the word:

| Term | Rows matched in `title` or `summary` with `LIKE` | With `ILIKE` |
|---|---|---|
| sekoia | 17 | 317 |
| ransomware | 494 | 567 |

Counts are over all 626,143 stored rows on 15 Nov. Auspex runs this keyword search to reach
articles the vector index does not hold (`auspex_tools.py:942-952`), so for those articles it
is the only retrieval path. The article search box and other callers use the same function: 37
call sites in all, 6 of them in tests.

### Fix 2: change

In `search_articles()`, change `.like(` to `.ilike(` at line 5868 (tags) and lines 5874-5879
(title, summary, category, future signal, sentiment, tags). The facade has 63 `.like(` calls in
total and already has six `.ilike(` calls; the other `.like(` calls are out of scope.

What changes for callers:

- A lowercase term now matches capitalised text. This is the fix.
- An uppercase acronym typed in the search box now also matches lowercase substrings: "US"
  matches "business". Auspex is unaffected by this, because it already sends lowercase terms
  and already matches substrings.
- `%` and `_` typed by a user stay wildcards, as today.

Speed: neither operator can use an index, so each search reads every row either way. The
six-column condition took between 0.9 and 1.9 seconds per run for `LIKE` and the same range for
`ILIKE`, on the live server on 15 Nov; the runs vary too much to separate the two.

### Fix 2: alternatives

- **Stop lowercasing in Auspex.** It would fix one caller and leave the search box
  case-sensitive, and a question typed in lowercase would still miss.
- **PostgreSQL full-text search.** It matches whole words and ranks results, which changes what
  every caller gets back. That is a feature with its own spec, not this fix.

### Fix 2: tests

Add to `tests/test_query_facade.py`, next to the keyword test at lines 183-185. That file runs
against a real PostgreSQL schema and skips without one. On SQLite `LIKE` already ignores ASCII
case, so these tests would prove nothing there.

- A row titled "Sekoia raises funding" is returned for keyword "sekoia", "SEKOIA" and "Sekoia".
- A row tagged "Ransomware" is returned for tag "ransomware".

## Fix 3: keep the relevance floor when its database read fails

### Fix 3: problem

`get_relevance_threshold()` (`app/services/automated_ingest_service.py:2037-2060`) reads the
topic's group floor and then the site-wide floor inside one `try`.

- **If either read raises**, it logs a warning and returns `0.0` (`:2057-2060`). Every article
  that gets a score is then accepted.
- **If the settings row is missing**, `get_min_relevance_threshold()`
  (`database_query_facade.py:1109-1117`) returns `None`, the function returns `None`, and
  nothing is logged. The column itself is `NOT NULL DEFAULT 0.0`
  (`app/database_models.py:544`), so `None` means the row with `id = 1` is absent.

The manual rescore route has the same fault in its own copy of the logic:
`app/routes/keyword_monitor.py:2795-2801` reads both floors and then tests
`score >= (group_thr or 0.0)`.

We searched the bugfixing service journal for "Could not get relevance threshold" over the 30
days it keeps and found nothing. The 1,390 stored rows with a recorded floor of zero come from
RSS feeds whose own setting is "0 = skip filtering" (`app/tasks/rss_feed_monitor.py:274`,
`:926-933`). Those feeds pass their floor in directly and never call this function.

### Fix 3: change

1. In `get_relevance_threshold()`, keep the single `try`. Return `RELEVANCE_FLOOR` (0.4,
   `app/services/article_visibility.py:50`) in the `except` branch and when the site-wide read
   returns `None`. Test with `is None`, so a configured floor of 0 is still returned as 0. Log
   at error level in both cases, with the existing message text plus the value used.
2. In `app/routes/keyword_monitor.py:2795-2801`, replace the two reads and `(group_thr or 0.0)`
   with one call to `AutomatedIngestService(db).get_relevance_threshold(request.topic)`.

The consequence to accept: while the database read is failing, every topic is held to 0.4,
including a group configured lower. A group set at 0.25 rejects some articles it would have
accepted, for as long as the fault lasts. That is the safer of the two errors.

`get_auto_ingest_settings()` also falls back to `"min_relevance_threshold": 0.0`
(`automated_ingest_service.py:2082`, `:2103`). No code reads that key to accept or reject an
article, so it is left as it is.

A site whose settings row holds 0.0, which is the column default, keeps a floor of zero. This
fix does not change configured values.

### Fix 3: alternatives

- **`max(threshold, RELEVANCE_FLOOR)`**, as `market_post_relevance.py:370` does. It would
  override a group deliberately set at 0.25.
- **Fail the run.** It would stop ingest for a transient database error that a fixed floor
  handles.

### Fix 3: tests

New file `tests/test_relevance_threshold_fallback.py`. Build the service with
`AutomatedIngestService.__new__` and set `db` to a stub whose `facade` has the two lookup
methods. Do not use `tests/_cdq_ingest_fakes.py`: it replaces `get_relevance_threshold` with a
lambda (`:120`).

- The group lookup raises: returns 0.4.
- Both lookups return `None`: returns 0.4.
- The group lookup returns 0.25: returns 0.25.
- The group lookup returns `None` and the site lookup returns 0.0: returns 0.0.

## Files changed

| File | Change |
|---|---|
| `app/utils/title_translation.py` | Fix 1: one call in `english_title()`, docstring |
| `scripts/backfill_english_titles.py`, `scripts/backfill_english_text.py` | Fix 1: one call each |
| `scripts/restore_rewritten_english_titles.py` | Fix 1: new |
| `app/database_query_facade.py` | Fix 2: seven `.like(` calls in `search_articles()` |
| `app/services/automated_ingest_service.py` | Fix 3: `get_relevance_threshold()` |
| `app/routes/keyword_monitor.py` | Fix 3: the rescore route |
| `tests/test_ingest_translation_and_collectors.py`, `tests/test_query_facade.py` | new cases |
| `tests/test_relevance_threshold_fallback.py` | new |

No migration.

## Rollout

1. Build the three fixes and their tests on bugfixing. Run
   `.venv/bin/python -m pytest tests/test_ingest_translation_and_collectors.py
   tests/test_query_facade.py tests/test_relevance_threshold_fallback.py`.
2. Restart with `bash scripts/restart_when_quiet.sh --max 30 bugfixing`. The restart comes
   before the repair because the old code would send the repaired rows to the model again.
3. At least 24 hours later, dry-run the repair and read its count and sample. Then run it with
   `--backup data/backups/restored_titles_bugfixing_<yyyy-mm-dd>.jsonl`.
4. A week after step 2, re-run the query under "Fix 1: problem". It should return only real
   translations.
5. Other running sites that have `app/utils/title_translation.py`, one at a time: ctem,
   aisecurity, dalet, jabra, wbm, then wileytest last because it is a paying customer's site.
   Fix 2 and Fix 3 are copied with it. On each site, **dry-run the repair before copying the code**.
   Its sample shows the translations the strict rule would not have made on that site. If many
   are real translations, add that language's function words to `_FOREIGN_STOPWORDS` first.

**Rollback.** All three fixes are code only: revert the commit and restart. The repair is
undone with `--undo` and its backup file.

## Checked and not in this spec

| Idea from the review | Why it is out |
|---|---|
| Rescale the embedding score so unrelated articles score near 0 instead of 0.5 | Replayed on stored scores for the week to 15 Nov. It would skip about 31,000 of 52,000 calls to the model that judges borderline articles. Those calls cost $8.28 that week, so the saving is about $5 a week. It would also reject 173 articles that model accepted on ordinary topics, and 268 of 303 on market topics. |
| Compare article bodies to find copies with different headlines | Measured on 8,629 visible articles with page text from the week to 15 Nov. At most 40 more would be labelled copies (0.5%), and most matches in the sample were shared site boilerplate. The existing headline comparison already links 272 such pairs. A version using embeddings was measured and rejected on 12 Oct. |
| Replace the language heuristic with a library | Tested with `lingua` on the same 20,000 items. It labelled English headlines as Tagalog, Latin and Welsh, for example "Nvidia's $7.5 Billion China Chip Scandal Leads to This Shanghai-Listed AI Company" as Tagalog. |
| Turn on the step that re-orders search results by a second model | Already on for bugfixing (`RERANK_ENABLED=true` in `.env`). The code default is off, which matters only for a new site. |
| Analyse the full page instead of the feed summary | Built and switched off pending a 300-article replay ([08_INGEST_FIX_SPEC.md](08_INGEST_FIX_SPEC.md), work package WP6a). Still open there. |
| JSON output from the analysis model | The fixed labelled-text format is deliberate and enforced on the server (same spec, WP6c and WP6d). |
| The quality step that always approves | Handled in the same spec, WP7: it no longer writes a made-up score. Removing the step is an open decision there. |
| Link reposts and quote-posts | Decided on 1 Oct: two accounts posting the same thing are two voices ([INGEST_DUPLICATES_AND_PRESS_RELEASES_SPEC.md](../INGEST_DUPLICATES_AND_PRESS_RELEASES_SPEC.md)). |
| Group articles into stories when they are collected; detect coordinated posting | Two new features, not fixes. Coordinated posting has a spec ([SPEC_reddit_seeding_detection.md](../SPEC_reddit_seeding_detection.md)). |

## Open items, not in this spec

These came up while measuring. None is needed for the three fixes. Oliver Rochford, who owns
the product, decides each.

- **Keyword search is slow.** Each search reads the whole table twice (a count, then a page) at
  about 1 to 2 seconds a read, and Auspex sends up to six terms per question. PostgreSQL's
  trigram extension (`pg_trgm`, available on the server, not installed in `test`) would let
  these searches use an index. It needs a migration and its own spec.
- **A nightly check for rewritten headlines.** Step 4 of the rollout is a query someone has to
  remember. The 04:30 job `scripts/connector_quality_check.sh` could run it and alert.
- **The relevance test set is too small to read.** `eval/relevance_regression/` has 14
  examples, 6 of them relevant, so one changed answer moves the share of relevant articles kept
  by 17 points. Its second weekly run scores the pipeline against `nova-lite` with no human
  labels; it failed on 26 Oct and 9 Nov. A larger set needs about 100 articles labelled by a
  person. The site holds 12 such labels.
- **A second relevance score is computed and not used.** The small decision model Jev scored
  169,341 articles in the week to 15 Nov, at $15.59. Its score is stored and takes no part in
  accepting or rejecting an article.
- **The Techmeme feed has filtering off** and files into "AI and Machine Learning". Seven
  approved rows with a score of 0 came through it, among them PayPal and Shopify earnings. This
  is the configured zero floor that Fix 3 leaves alone.

## Sources for the review

- Hagar et al., "LLM-Assisted News Discovery in High-Volume Information Streams", 2025,
  <https://arxiv.org/abs/2509.25491>.
- Neupane et al., "Advanced News Aggregation and Content Generation Using LLMs and NLP
  Algorithms", EJASET 3(2), 2025, <https://zenodo.org/records/15126979>. Several of its
  reference DOIs are placeholders, so we treated it as a description of one design, not as
  evidence.
