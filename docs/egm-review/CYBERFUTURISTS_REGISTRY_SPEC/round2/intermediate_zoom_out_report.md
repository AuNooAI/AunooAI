# Stage 8: Intermediate Zoom Out Review (round 2)

**Target:** `docs/CYBERFUTURISTS_REGISTRY_SPEC.md`, full file (568 lines, unedited since stage 5)
**Reviewer:** `egm:egm-zoom-out`, against `zoom-out-standard.md`, with the stage 5, 6 and 7 reports
**Date:** 2026-11-03

**Verdict: revise, no blocker.** One list-only market on bugfixing, filled by a weekly sync from
the three markets, is the right direction, and nothing in stages 6 and 7 changes it. Taking all of
their findings would roughly double the spec without improving the design. What matters is the
short list below.

**Code claims the reviewer checked:** `X-Forwarded-For` first entry at
`market_monitor_routes.py:1749-1751`, and the same pattern at 1660, 1810 and 1880; the tick runs
only `enabled = TRUE` markets (`market_monitor.py:407`) and then poll, horizon, topic, chart and
foresight (410-448); per-vendor schedules use `bool_or(mb.collection_enabled)`
(`entity_scheduler.py:208-219`), so the second lock is real for vendor data only;
`market_add_vendor.add()` reuses by exact `display_name` (218), requires funding (196), fetches
the logo (206), seeds query terms (288), stops if already in the market (232);
`bw_market_vendor_controls` has `status`, `acquired_by`, `status_date` (`mm_016`);
`market_lists.investors()` builds investor lists at read time (1028-1127).

## 🟡 Major

1. **Lines 335-349, 514-532, goal 1: the list is drawn twice, and no one has decided who draws
   it (new).** The landing page reads `directory.json`, and the app also builds eight HTML views.
   That means two renderers and two link schemes for the same rows, and it causes the nginx
   confusion and most of the exposure risk. Decide in section 13: (a) the landing page draws
   every view from `directory.json` and `tags.json`, and phase 4 shrinks to two JSON endpoints
   and the form POST; or (b) the app draws the pages and the landing page links to them. Build one.
2. **Lines 252, 352, 520-531: exact public paths.** nginx proxies only named upstream paths, no
   `/api/` pass-through; a registry market returns 404 on every view except its own pages.
3. **Lines 253, 157-158: risk 2.** One guard: the tick skips `config.kind = "registry"` even if
   `enabled` is true.
4. **Lines 119-123, 319-331: a small registry add function.** Create or reuse the brand, add the
   market row with collection off, write identifiers and tags. Match an existing brand by domain,
   then LinkedIn; a name-only match goes to review. Leave `add()` and the Add button alone. The
   sync calls `find_mark` for logos.
5. **Lines 285-306, 415, 430-431: the investor model is heavier than goal 3 needs.** Two tables:
   `bw_investors` with `aliases text[]`, and `bw_investor_links`. Unknown names become private
   investors automatically; no `investor_alias` task. Reuse `_normalize_investor`.
6. **Lines 203-236, 399, 417-420: cut the tag editor, `tag_suggestion` and `suggested_tag`.**
   Seed the vocabulary from a file that is re-run.
7. **Lines 103-105, 364, 454: republishing LinkedIn descriptions.** Add a risk row and a decision
   (shorten, rewrite, or link out), and say whether `ctem` and `aisecurity` hold AuNoo's own data.
8. **Lines 209-211 vs 476: an area tag can be primary.** Allow it (`sub_category` empty) or let the
   keyword pass pick the primary for "Large incumbent" vendors.
9. **Lines 99, 253, 375, 509: counts disagree.** 302 less 15 overlaps is 287, not 289 or 290.
   Use one figure.

## 🟢 Nits

- Line 554: delete `--from-request`; the Add action calls the registry add function.
- Line 529: drop the `/reports/` row.
- Lines 437, 506: the cron command lacks `--market <id>`.
- Line 369: introduce `bw_market_vendor_controls` in 2.2; line 257: the weekly run copies `status`
  and `acquired_by` from the source market.
- Line 446: `registry_reader` reads a fixed column list, fails loudly on mismatch, and its
  credentials' location is named.
- Lines 386-401: a correction needs only company, website, email and note; the server stamps
  `consent_at` from a checkbox.
- Line 255: drop the confirmation email; show the sentence on the page. Fix the `X-Forwarded-For`
  bug in all four routes as a separate ticket, with `X-Real-IP`. It affects live aisocnews.com
  forms today.
- Line 246: replace "covers most vendors" with the fact: every market vendor gets its primary tag
  from the mapping; only the 38 old-site vendors depend on keywords.
- Line 189: name the region edge cases (UK to Europe; Turkey and the Middle East other than
  Israel to Other).
- Define "paid reads" in one line; add a five-step data-flow line after section 2.
- Line 122: full path `app/tasks/brand_watcher_monitor.py:764`.

## Earlier findings to drop

| Finding | Why drop |
|---|---|
| 7 D-B1 as a blocker for this spec, plus per-recipient and hourly limits | The bug exists today; it gets a one-line fix in a separate ticket. Dropping the confirmation email removes the amplification; nginx `limit_req` keys on the real address. |
| 7 D-M3 static export | A different architecture; major 1 gets most of the benefit. At most one line in "Options rejected". |
| 7 D-M6 "flag after N months" | `reviewed_at` is shown; copying status is enough. |
| 7 D-M7 unreviewed keyword tags | A stated, deliberate choice (lines 233-236). |
| 7 ST-M1 rejected options for 4.2, 4.3 | 4.2 gives its reason; international was Oliver's direction. |
| 7 ST-M2 risks as own section | Cosmetic. |
| 7 S-M3 a figure for "slower" | Cut the claim instead. |
| 7 structural and style nits | Polish only. |
| 6 #3 full region table | A code lookup; one line on edge cases. |
| 6 #5 keyword-match detail | Implementation; the phase 2 test covers it. |
| 6 #6 normalisation detail | Implementation; the principle is in major 4. |
| 6 #7 `tracked_at`, `origin` shapes | Settled while building, agreed with the landing-page builder. |
| 6 #8 unresolved investor names | Gone with major 5. |
| 6 #9 `meta`, parameter formats, error cases | Deferred to agreement with the landing-page builder (line 376). |
| 6 #10 admin bodies, merge conflict | Gone with major 6. |
| 6 nits 16-20, 22, 24 | Minor, or answerable from code (`segment` is on `bw_market_vendor_controls`, mm_037). |
| 5 #7 separate registry route | Decided by major 1. |
| 5 #13 investor clean-up appendix | Harmless as is. |

## Earlier findings to keep

- Stage 5: #1 logo route, #2 nginx, #3 registry add function, #4 cut tag editor, #5 auto-create
  investors, #6 no confirmation email, #8 consider extending `get_market_vendors`, #9 fill only
  empty fields, #10, #11, #12, #14.
- Stage 6: #1, #2 (via major 2), #4, #11 (nit), #12, #13, #14, #15, #23.
- Stage 7: D-M1, D-M2, D-M4, D-M5, D-N2, D-N3, S-M1, S-M2 (nit), S-M4 (reworded), ST-M3 (one
  line); D-B1 as a separate bug ticket.
