# Stage 9: implementation readiness of SPEC_reddit_seeding_detection.md

Three reviewers ran in parallel on 26 Oct 2026 on the Detailed Implementation Plan (lines 293–383):

- the implementation-readiness reviewer and the codebase-details reviewer, both checked against
  `implementation-readiness-standard.md`;
- the style reviewer.

All three were general-purpose stand-ins, so the review was not fully isolated.

**Verdict:** not ready. Steps 1–3 are close. Steps 4, 5 and 8 contradict the code or leave out decisions
that cost money or affect correctness. The codebase-details reviewer checked every named file against the
repository: all of them exist, but several don't behave the way the plan assumes.

## Blockers

1. **Step 8 filters the wrong readers** (both readiness reviewers, and stage 8). `market_briefing.build_facts`
   cites only `review_verdict = 'signal'` rows and has no themes. `market_themes.cluster()` is called only by
   the on-demand route `GET …/themes` and stores nothing. "Theme 7" came from `market_topics.compute()`
   (stored in `bw_market_topics`, run daily by `_refresh_topics`). That code reads through
   `market_corpus.articles()`, which already drops `review_verdict = 'excluded'` rows. The fix is to write
   the exclusion on the post's market row.
2. **Step 5 switches on writes before Step 6's false-alarm sweep runs** (both readiness reviewers). This
   contradicts section 7.2. The `tick()` call should ship behind a flag that is off by default, or the sweep
   should move ahead of Step 5.
3. **"Once per market per day" has no way to work** (codebase details, readiness, style). `tick()` has no
   daily gate. Each periodic step uses a `SOURCE_*` constant with `_is_due` / `mc.open_run` / `close_run`
   (as `_profile_voices` does), or an age check (as `_refresh_topics` does). Markets with no groups leave no
   row, so an age check on `market_seeding_groups` would rerun every tick, Xpoz calls included. The work has
   to run in `asyncio.to_thread` on its own connection.
4. **Step 4 writes to columns that don't exist** (both readiness reviewers, and stage 6). There is no karma
   column. Today `_map_identity` puts `link_karma` into `posts_count`. "Not found" has nowhere to go:
   `metadata` JSONB and `identity_status` are the candidates. `_upsert` overwrites `summary`, `topics` and
   `sample_posts` on conflict, so this needs a narrower UPDATE. `_fetch_sync` returns `None` both for a
   malformed handle and for a missing user, and it raises `ProfileLookupUnavailable` on an outage or when
   quota runs out. An outage must count as "not looked up", not as A3. The method also needs a `db`
   argument.

## Majors

5. **The Alembic step fails as written** (codebase details). The repository has two heads
   (`ev_010_extraction_checkpoints`, `srcchk_002`). Market migrations are numbered by hand, so this one should
   be `mm_042` with `down_revision = 'mm_041'`, applied by name.
6. **`write=False` isn't read-only** (readiness). The sweep would still call Xpoz and upsert
   `social_accounts`. The sweep should run with `max_lookups=0`, or the spec should accept that spend.
7. **The sweep can't reach other sites** (all three). Each site has its own database and `.env`. The step
   needs to list the sites and say the script runs from each site's tree in turn.
8. **`load_posts` leaves its inputs undefined** (both readiness reviewers). It needs the topic from
   `market_topic_name()`, a parsed timestamp (`publication_date` is text in several formats), and the
   author normalised to `handle_canonical` for the `social_accounts` join. Upvotes exist only on rows from
   the Xpoz collector. *Elephant check: all 487 posts in this topic have `likes`, but the RSS collector
   stores none, so other markets may have no upvotes.*
9. **Tokenisation is undefined** (codebase details). Reuse `market_corpus._content_words` and
   `_CLUSTER_STOP`, or give the regex and stop list. The section 3 figures came from a script that isn't in
   the repository.
10. **The group-upsert rules contradict each other** (all three, and stages 6 and 7). This is superseded if
    groups are recomputed each run and only decisions are stored (stage 8).
11. **Step 7 is missing its plumbing** (codebase details, readiness).
    - The API calls belong in `ui/src/services/marketMonitorApi.ts` (imported as
      `@monolith/marketMonitorApi`).
    - The build step is `ui-next/deploy.sh`.
    - Admin gating should use `require_admin` from `app/security/session.py`; no route in
      `market_monitor_routes.py` checks for an admin today.
    - The MCP handler belongs in `brand_tools.py`, taking `market: str | None, market_id: int | None`, with a
      `ToolSpec` in `tools.py`.
    - The step gives no response schema.
12. **The test plan is thin and mostly runs live** (readiness). It lacks unit tests for short-name case
    rules, the `config.short_names` override, P4 "not measurable", missing dates, the lookup cap, the grade
    boundaries, the burst-window edges and P2 against P2+. It also needs fixtures for `upsert_group` and a
    mocked Xpoz client.
13. **Line 295 promises a check on every step**, but Steps 1, 6 and 9 have none. Step 1's "reproduces
    section 3" has no pass condition (style).
14. **`topic_phrase_counts` has no source** (style). P4 needs it, and no step builds it.

## Nits

- `app/database_models.py` has no models for any `bw_market_*` table, since market code uses raw SQL. Drop
  the models.
- Step 1 should come after Step 2 and import `market_seeding`, so the measurement and the shipped code
  can't drift apart.
- Build `vendor_terms()` from `market_corpus.vendor_name_terms()`.
- Xpoz Reddit calls go through `paid_call_guard` / `_charge`. Reddit isn't in `xpoz_budget.BUDGETED`, so
  calls are recorded but never capped.
- Smaller items: `dismiss_group` has no signature; the fixture location isn't given; the Step 9 help-text
  location isn't given; "section" is used inconsistently in cross-references; the full path for
  `Voices.tsx` is missing; the plan heading isn't numbered; the 5,000-post warning should be a named
  constant.
