## 2026-10-22 — AI in the SOC market: incumbents behind a reader switch on the map and Top 40 (start-ups keep their order), segment colours, real open-role counts, and recovery from an expired Bright Data key (bugfixing)

### Goal

Oliver asked to start tracking the large incumbents on aisocnews.com without letting them crowd out the start-ups. He also wanted the map to show which vendors are AI MDR and which are AI SOC, and he reported that open roles for the incumbents read close to zero. Later in the day "Most active vendors" emptied, because Bright Data's key had expired the day before.

### Feature: segment colours on the Maturity Map (`cc985a86`)

The map now colours each dot by the vendor's segment. Migration **`alembic/versions/mm_037_vendor_segment.py`** adds `segment` to `bw_market_vendor_controls`, where NULL means the market's default segment. Each market lists its segments in `bw_markets.config.map_segments` as `{key, label, colour}`, with the first one as the default. Market 2 uses AI SOC `#0d9488` and AI MDR `#7c3aed`. When an incumbent is placed on the map, **`app/services/market_horizon.py`** gives it the segment `incumbent` (`#64748b`). Nine vendors are AI MDR: TENEX.AI, Daylight, Tier4ai, HoundBytes, BEYON, Eventus, VigilBase, WiseBee and Camelot Secure.

### Feature: incumbents hidden by default, with a reader switch (`558cd91a`, `bccf51bc`)

`market_horizon.compute()` now builds the start-up-only map as before. When `config.map_place_incumbents` is true, it also stores a `with_incumbents` view, so incumbents are placed on the same scale as everyone else. `gather_inputs(..., keep_incumbents=True)` and `market_benchmark.metric_values(..., keep_incumbents=True)` keep incumbents in the inputs for that view only. We kept one formula for everyone. Oliver asked why CrowdStrike scores as less active than Exaforce, and he decided the result is fair.

The weekly Top 40 now freezes two charts. Migration **`mm_038_chart_variant.py`** adds `variant` (`default` or `incumbents`) to `bw_market_vendor_chart` and adds it to the unique key. In **`app/services/market_chart.py`**, `refresh` freezes both charts. The LinkedIn weekly post still uses the default chart.

**`app/services/market_report_html.py`** adds the switch to the map and the front-page Top 40 card. Its labels are "Start-ups only" and "Including incumbents (N)". The first version said "Hidden" and "Shown", which told a reader nothing, so we renamed them in `bb0d1334`. Swimlane and Sekoia were added as incumbents today, bringing the total to 19.

### Fix: the incumbents Top 40 shipped without incumbent labels (`0dbaf0e8`)

The first incumbents chart had three problems:
- Nothing marked a row as an incumbent.
- Palo Alto showed "raised Series C, Oct 2026", taken from Crunchbase's round type for a listed company.
- All 40 rows read "New", because only one week had been frozen.

Rows whose map segment is `incumbent` now start with "Large incumbent", and that covers 9 rows this week. Incumbents no longer show a funding line. On a chart's first frozen week, the movement column is blank, because `chart()` now returns `weeks_stored`.

### Fix: switching incumbents on reordered the start-ups (`923d3c1c`)

On the incumbents chart, 7AI fell from 1st to 8th and Exaforce rose to 1st, and few incumbents showed near the top. The map scores each input as a percentile rank among the rated vendors. The incumbents view added all 19 incumbents to that group, so every start-up was re-scored. Start-ups that lead on raw volume (posts, roles, mentions) dropped the most.

In **`app/services/market_horizon.py`**, the group every percentile is read against (`ruler_ids`) is now the rated start-ups only. A placed incumbent is scored against that group but never joins it. Each start-up keeps exactly the same score and order in both views, and the incumbents slot in between. The Innovating marker and the Hiring bar are also set by the start-ups only. The formula itself is unchanged. A dry run of the new code found 0 start-ups whose score differs between the two views. We stored map 131.

We rebuilt the stored incumbents chart for the week of 12 Oct with a one-off script (`rebuild_inc_week.py` in the session scratchpad). The start-ups come from map 113, the run that closed that week and that the default chart uses. The incumbents come from map 126, scored against map 113's start-ups with the same inputs and weights. The two runs are four days apart, because map 126 is the first run with incumbent readings. 7AI is now 1st in both charts. Eight incumbents are in the 40: Google SecOps is 10th, Palo Alto 20th, CrowdStrike 26th, Arctic Wolf 30th, Exabeam 32nd, Splunk 38th, Torq 39th and Fortinet 40th.

### Fix: the incumbents chart's rows had no stage, drivers or trend (`47c2807f`)

On the incumbents chart, start-up rows had no stage, band or "what moved it" line, and every row's trend covered one week. `chart()` in **`app/services/market_chart.py`** read each row from the incumbents view of its map run. Map 113 predates that view, so the start-ups found nothing. Each row now reads the run it was taken from, and falls back to the start-up map, whose scores are the same in both views. The new `_incumbent_trends()` draws start-ups' lines over the start-up chart's weeks, and incumbents' lines from the incumbents chart's own rows. The live page now reads "Trend, 7 wks" on both charts. "Last week" stays blank until the week of 19 Oct is frozen, because no earlier incumbents week exists.

### Fix: open roles for incumbents and for start-ups with their own careers pages (`bb0d1334`, `033b829d`)

Incumbents read close to zero open roles for two reasons:
- The job list filtered out incumbents.
- LinkedIn returns at most 20 jobs per company.

New **`app/collectors/careers_count.py`** reads one total from a careers site. It takes a `careers_count` identifier of the form `system:arg` and supports Workday, Greenhouse, SmartRecruiters, Oracle, Eightfold, Google, IBM, Rippling, Jobvite, Teamtailor RSS, WordPress, a regex page counter, Breezy, Comeet, BambooHR and JSON-list lengths. A failed read raises an error instead of storing zero, and an HTTP 429 gets one retry after 30 seconds.

`_read_careers_counts` in **`app/tasks/market_monitor.py`** runs inside the daily careers-board read and stores a `job_count` snapshot. In `market_benchmark._job_values`, the newest total from the last 14 days replaces the listing count. `market_lists.jobs(..., include_incumbents=)` stops filtering out incumbents. **`app/collectors/ats_collector.py`** gains Workday listings, paged SmartRecruiters and Workday detection.

Each count covers the same organisation as the vendor's headcount. Splunk uses Cisco's Workday searched for "Splunk", and Mandiant uses Google careers searched for "Mandiant". Market 2 now has 20 `ats_board` and 42 `careers_count` identifiers. 44 of 100 start-ups now show open roles, up from 25 of 119. On the incumbents, CrowdStrike reads 365 roles, which is 3.05 per 100 staff.

### Ops/config: vendor data fixes

- **Sekoia (brand 96957):** we added it from a submission (request 54) and marked it an incumbent. Its Crunchbase link is now `organization/sekoia-2` (identifier 87643), which David Greenwood at Sekoia confirmed by email. Run 11340 read the right company, a Series B. We closed two earlier wrong links: `sekoia-io` is a dead page, and `sekoia` is a Danish care-software firm.
- **Trellix:** its LinkedIn link pointed at a different firm. It now points to `/company/trellixsecurity` (3,754 staff). We retired the wrong Crunchbase link, rejected its readings and deleted their snapshots.
- **Elastic:** its Crunchbase link pointed at a sales-as-a-service firm. It now points to `/organization/elasticsearch`, and we checked the read.
- **Other incumbents:** we checked the LinkedIn pages of the other 18, and all of them were correct.

### Incident: an expired Bright Data key emptied "Most active vendors"

On 21 Oct every Bright Data read failed with "HTTP 401 Token expired". The Activity Index only scores a vendor when its posts, jobs and mentions channels are all healthy. That left 116 vendors with failed post reads and 117 with failed job reads. By the morning of 22 Oct, only Sekoia, which we had read by hand, still had a score. The new key, the same one jabra uses, was already in `.env`, and every read on 22 Oct succeeded.

Queuing market-wide runs by hand did not help, because `entity_scheduler.claim_due` still makes a vendor in failure backoff wait until its `next_due_at`. Run 11393 sent nobody, and run 11394 sent 1 vendor. To recover, we:
1. Set `next_due_at = NOW()` on the 233 policies whose `last_error` was the 401.
2. Ran LinkedIn jobs for 118 vendors (run 11421).
3. Ran LinkedIn posts for 100 vendors (run 11423), which is the batch cap.
4. Queued the 16 vendors left over, Torq among them, one by one (runs 11436–11451).

All 16 succeeded. 118 of 119 vendors are now scored. Torq ranks 13th on 74, just outside the top 10 the report shows.

### Verification

- The live aisocnews.com "Including incumbents" Top 40 first showed 9 "Large incumbent" rows (Torq 34th), with no "raised Series C" line. After `923d3c1c` it shows 8, and Torq is 39th. 7AI is 1st on both charts, and both read "Trend, 7 wks".
- `bw_market_vendor_chart`, market 2, week of 12 Oct: 40 rows in the `incumbents` chart; the default chart is unchanged.
- The careers-count read on 22 Oct read 42 of 42 counts.
- `build_overview(conn, market 2)` at 18:28: 118 of 119 vendors scored.
- No automated tests were added for `careers_count.py` or the chart variant. Both were checked against the live database only.

### Propagation

All of this is a feature for bugfixing (aisocnews.com), so it stays on bugfixing. The commits are on `fix/ingest-pipeline-spec`, not pushed. We applied migrations mm_037 and mm_038 to the `test` database. bugfixing restarted at 17:01, after 18:00, and again after each of `923d3c1c` and `47c2807f`. We did not wait for ingest any of those times, at Oliver's request.

### Lessons

- An expired provider key can silently empty a public ranking. Nothing alerted us; Oliver noticed it on the page. An alert when most vendors drop out of the Activity Index would catch it sooner. This is not built yet.
- A run queued by hand still respects each vendor's retry delay. After a provider outage, reset `next_due_at` for the failed policies before queuing runs.
- Name a reader switch by what the reader will see, never by the switch's state.
- When a second view adds vendors, score them against the first view's group, never add them to it. Otherwise a reader who flips the switch sees every existing row move.

## 2026-10-20 — Jabra PoV: new site, evidence pack in Explore and over MCP, research rounds, scheduled collection

### Goal
Jabra (GN Group) asked for a proof of value. Their contact is Vlad Moza. The internal review is
on 21 Oct at 11:00 BST and the customer demo is on 28 Oct at 14:00 UK. The research
specification asks for a set of documents: an executive brief answering five questions, an AI
adoption baseline, a workflow and voice assessment, a 3 × 3 sector matrix, an update of Vlad's
16-driver planning slide, an evidence pack of 8–12 cards, a collection handover and three
worked cases. The design and the full build log are in **`docs/JABRA_POV_TENANT_SPEC.md`**.

### Feature: the jabra.aunoo.ai site
- **Site:** a new customer site on port 10029, copied from bugfixing, with
  `ENABLED_MODULES=jabra_pov,brand_watcher,market_monitor` and `AUNOO_UI_NEXT=1`.
- **Collection:** one topic, "Jabra — Workplace AI and Audio Demand", with keyword groups G1–G5 and tested RSS feeds.
- **No AI collection of its own.** G1 and G2 are off, as the user asked: the site imports
  wileytest's already-scored AI articles instead. Jev, our cheap yes/no classifier, judged
  51,843 of them and the import kept 830 (`scripts/jabra_import_ai.py`).
- **Market Monitor:** watches six audio vendors under a $20 monthly cap
  (`MARKET_MONTHLY_BUDGET_USD=20`).
- **Collection state at 15:00 CEST:** 1,363 approved articles, 11,314 rejected by the
  relevance check, and 592 never processed. The unprocessed rows are ones only the AI groups
  matched; they were skipped on purpose.

### Feature: the pack as an analysis module, an Explore tab and MCP tools (`315d94f7`)
- **Module:** **`app/core/modules.py`** registers `jabra_pov`. It is off on every site unless
  `ENABLED_MODULES` names it, so it stays on the site that asked for it.
- **Routes:** **`app/routes/jabra_pov_routes.py`** serves `/api/pov/pack`,
  `/api/pov/articles` and `/api/pov/export.html`, all behind the session check.
- **Pack data:** **`app/services/jabra_pov_pack.py`** builds the pack's data from
  `data/jabra_pov/*.json` and the site's own articles. It never adds adoption figures together.
- **HTML:** **`app/services/jabra_pov_html.py`** renders the pack, including a new appendix
  that gives every cited evidence record a link target.
- **Explore tab:** "PoV Research" (`ui-next/src/explore/tabs/pov/`), built the same way as the
  Swiss Election Watch tab and shown only where the module is on.
- **MCP tools:** **`app/mcp_access/jabra_pov_tools.py`** adds four, `get_pov_overview`,
  `get_pov_section`, `get_pov_evidence` and `list_pov_articles`, which refuse where the module
  is off.
- **Playbook:** **`app/mcp_access/recipes.py`** gains an optional `module` field, so the
  `pov_question` playbook is listed only on sites with the module.

### Feature: the research rounds and the evidence store
Each round used research agents writing staging files, followed by a check before merging.
`verify.py` re-fetched every source and matched the quoted fragments, or every figure for table
passages. A merge script then renumbered the records into `data/jabra_pov/`.
- **Rounds:**
  - **Sectors:** E13–E35; then China, the Middle East and Japan, E36–E59.
  - **Drivers:** E60–E110.
  - **Workflow and voice:** E111–E148.
- **Result:** 148 evidence records and 12 cards (the user approved the card set). All 9 matrix
  cells are assessed. Of the 16 drivers, 2 are challenged (D1, D6), 3 supported (D8, D10, D16)
  and 11 unresolved, each with what would settle it.
- **Brief:** answers Q1–Q5 in about 1,230 words.
- **What the checks caught and fixed before merging:**
  - quotes that were a summary tool's rewording;
  - a claim no agent had actually read (Deloitte and PwC in Dubai);
  - passages out of source order;
  - publication dates guessed from reporting cycles;
  - a figure attributed to the whole Emirates NBD group that belongs to its UAE bank;
  - prose stored in `contradicting_evidence` fields, which hold ids only.
- **Status field:** "workforce change" joins the voice section's three statuses, for headcount records.

### Ops/config: scheduled collection
Three jobs are in root's crontab; the old crontab is backed up at `/var/tmp/root_crontab.bak-20261020`.
- **Daily 05:30 — `scripts/jabra_daily.sh`:** moves the wileytest import checkpoint back 3 days,
  imports, then labels the collection by workstream.
- **Monday 06:00 — `scripts/jabra_doc_watch.py`:** loads new primary documents and emails a list.
  - Sources: SEC EDGAR for Microsoft, Alphabet, Zoom, Logitech and HP; GN's reports; Yealink on
    cninfo; Fed statements; NOAA; EIA.
  - The ECB deposit rate comes from the ECB data API and is reported but not loaded.
  - We seeded it with the 116 documents listed today, so it does not backfill.
- **Monday 07:30 — `scripts/jabra_weekly_pack.sh`:** runs the Forecast Tracker with the
  challenge probes, re-renders the pack, and emails it (`scripts/jabra_email_pack.py`).

### Feature: client documentation of the site setup, and a keyword fix (`12a3faa1`)
- **Setup document:** `/var/tmp/jabra_setup_doc.py` reads the site's database and the PoV
  store and writes `data/jabra_pov/out/jabra_site_setup.html` in the jabra tree, for Jabra's
  own records. It has 11 sections: site and access, the research topic, keyword groups, feeds,
  the imported AI news, workstream labels, vendor monitoring, primary documents, the tracker's
  hypotheses, the source register and the schedule.
- **Scrubbed for the client:** the first draft named another customer's site, internal tools
  and file paths. The generator now rewrites six source descriptions (S01, S09, S21, S27, S28,
  S29), drops S30, and strips `scripts/` and `Files:` mentions. A text check of the output
  finds none of those names.
- **Emails:** we sent the user a plain-paragraph summary of the work, then the setup document
  as an attachment through Resend (`/var/tmp/jabra_send_summary.py`,
  `/var/tmp/jabra_send_setup.py`). The second send of the setup email carries the keyword fix.
- **Keyword fix:** at the user's request, keyword 40 in G4 changed from "Yealink OfficeZen" to
  "Yealink ZenOffice32". Yealink sells no product called OfficeZen. Vlad's slide text in
  `drivers.json` still says "OfficeZen", because that is what the slide says. The spec records
  the change, committed on the Jabra branch as `12a3faa1`.

### Incident: the restart script restarted the wrong site
`~/bin/restart_tenant_services.sh` ignores its arguments. Run as `--check jabra.aunoo.ai`, it
restarted skunkworkx.aunoo.ai. It then stopped at staging.aunoo.ai, a unit that no longer
exists. Skunkworkx was back up at 11:43 CEST, and nothing else was touched. The safe check is
`scripts/restart_when_quiet.sh --check <site>`.

### Incident: evidence links went nowhere, and a shifted id
- **Dead links:** the HTML pack linked every evidence id, but only the 12 cards had link
  targets. Links from the brief, matrix and drivers to E13–E148 led nowhere. The new appendix
  ("Supporting evidence register") fixed it.
- **Shifted id:** dropping a duplicate record shifted the devices records down by one, so the
  brief cited E149, which did not exist. The checking script caught it before the pack went out.

### Incident: the user's email address in one request header
One research agent put the user's email address in the User-Agent header of one SEC full-text
search request. It went to sec.gov only, and the agent switched to a generic contact string
afterwards. The scheduled jobs use the site's `noreply@aunoo.ai` address.

### Verification
- `scripts/jabra_pov_validate.py`: 0 problems, 148 records, 12 cards, 9 of 9 cells, 11 of 16 drivers unresolved.
- `pytest tests/test_mcp_*.py` in a worktree of the branch: 70 passed.
- The live MCP suite (`/var/tmp/jabra_mcp_test.py`) passed 36 of 36 against
  https://jabra.aunoo.ai/mcp with a one-day key, which we then revoked.
- The rendered pack has 148 evidence links and 148 targets.
- Test runs of the jobs:
  - **Daily job:** judged about 300 articles and kept 1, in 11 seconds.
  - **Document load:** loaded Logitech's Q1 FY27 exhibit 99 as approved.
  - **Tracker:** assessed 1,335 articles.
- The weekly pack email was only dry-run tested; the first real send is 26 Oct.

### Propagation
- **Commits:** `315d94f7`, `f847fbc3` and `12a3faa1` on branch `feature/jabra-pov`, built from `25e222ba`.
  The branch is not pushed and not merged.
- **Not on this branch:** this entry and `docs/JABRA_POV_TENANT_SPEC.md` live in the
  bugfixing working tree on `fix/ingest-pipeline-spec`. The spec is also committed on the
  Jabra branch.
- **jabra.aunoo.ai:** runs all of it.
- **Other sites:** none, because the module is off unless enabled.
- **Uncommittable state, in jabra only:**
  - jabra's `.env`;
  - the site's database rows (topic, groups, feeds, Market Monitor config, imported articles);
  - root's crontab lines;
  - the setup document and the two email scripts, which live in `/var/tmp`;
  - the Explore bundle `explore-S-4c48kj.js`, built in `/home/orochford/scratch-jabra-ui`.
- **Rebuilding the site:** a rebuild from the branch would need this state recreated by hand
  from the spec's build log.

### Lessons
- ALWAYS re-check an agent's quoted passages against the source page before merging. Agents
  paraphrase through fetch summaries, guess dates and occasionally cite text they did not read.
- NEVER use `~/bin/restart_tenant_services.sh` for a check; it ignores arguments.
- After dropping a record from a staging file, re-read the merged ids before writing prose that cites them.

## 2026-10-17 (late evening, fourteenth review) — Wiley Q4 bundle: no silent collapse at render time; the audit export reconciles to the published counts

The fourteenth review found the audit export counted 75 confirming links where the deck counted 62.
The difference came from a second hidden collapse: the deck's event loader (`_events_by_topic`,
`wiley_delivery_service.py`) ran `_collapse_near_dupes` over the included rows and dropped the
lower-confidence row of each pair, links and all, with no record. It dropped 16 rows. Eight were
real duplicates the merge step had missed; eight were distinct events fused on three ordinary
shared words ("open source research", "quantum error correction"), including IBM's and Diraq's
DARPA Stage C and Tencent's and IonQ's error-correction results.

- **`_events_by_topic`** counts every included row; it no longer collapses anything.
- **`near_duplicate_pairs`, `record_duplicate_decision`, `audit_duplicate_decisions`**
  (`wiley_event_extraction.py`): the collapse rule only proposes pairs. A pair is merged
  (`merged_into`, links inherited as candidates for the link judge) or recorded as distinct, with
  reason, decider and time in the payload's `duplicate_review`. The build stops while any pair is
  undecided.
- **`audit_link_registry`** and a registry step in the link judge: an active link to a name that is
  not one of the topic's deck scenarios is rejected with that reason, and the build stops if one
  remains (row 2580 carried a link named after the topic itself).
- **wileytest records**: 7 pairs merged and 9 recorded as distinct, each with a reason
  (`duplicate_decisions.csv`); survivors re-judged; the enabling-milestone policy applied to the
  two IBM rows now counted (Error Correction confirms rejected). Counts moved: Hybrid Models 9→10
  (AIPOCH's workbench counted again), Logical Qubit Transition 4→7 (IBM Research's execution
  model, IBM's DARPA Stage C, planqc and LOGIQC's competition selection), Credibility Crisis 12→11
  (the link judge rejected MI5's alert on re-reading: covert state funding of research is a
  peer-review integrity matter, not an AI-operations gap). Explorer 222→231 events.
- **Audit export v2** (`r19_export.py`): one line per link on every row, with event date and
  basis, row inclusion, canonical row, registered scenario, `count_in_report` computed with the
  deck's own loader and per-scenario split, and an exclusion reason for every link not counted.
  `reconciliation.txt` checks the export's counted links against the published HTML scenario by
  scenario: 29 of 29 match, 65 confirming and 7 countering. Neutral ratings are not evidence and
  are outside the merged-link invariant by design.

Verification: `tests/test_wiley_event_links.py` 11 passed; merged-link, duplicate and registry
audits empty; build 20:44 approved_with_warnings with 0 errors, narrative review clear; every
changed sentence read against the 20:25 deck.

## 2026-10-17 (evening, thirteenth review) — Wiley Q4 bundle: mixed evidence reads as mixed; enabling milestones are not outcomes; audit export

The thirteenth review read the merge-repair bundle. Counts and arrays agreed everywhere; the
interpretation did not.

- **`_calibration_read`** (`forecast_pptx_export.py`): confirming and countering events that net
  to zero read "Mixed evidence — N confirming and M countering; not enough to resolve the
  forecast" (category `contested`), whatever the consensus basis. Before, a high-consensus 1/1
  scenario read "the evidence isn't showing up" and sat on the headline gap list.
- **Rate check** (`wiley_narrative_review.py`): "faster than anticipated" and "ahead of schedule"
  are timing claims the counts cannot support; the exemption for them is gone.
- **wileytest records**: thirteen links rejected by hand with a recorded reason, applying the
  fourth review's rule (an enabling milestone is not the outcome a scenario claims) to both
  directions: five counters to NISQ Limitations Sustain Classical Infrastructure (2718, 2720,
  2724, 2726, 2727, 2729, 2730 across runs) and four confirms to Error Correction Unlocks
  Practical Applications (2724, 2727, 2733, 2764). Both scenarios are back to too early. The
  federal STEM announcement is described as the record has it (STEM education, 8 October), and
  "materialising faster than anticipated" is gone.
- **Audit export** (`link_audit_export.csv` / `.json`, session scratchpad, emailed): one line per
  scenario link on every Q4 row, 250 lines (179 active, 67 rejected, 4 hand-locked, 0 removed
  without record, 0 undecided), with before-repair standing and rationale, origin, disposition,
  reason, decider, time and judge identity. Restored-only versus combined statuses in
  `status_table.json`.

Verification: tests 10 passed; merged-link audit 0 gaps; build 20:24 approved_with_warnings, 0
errors, narrative review clear; HTML 62 confirming and 7 countering links, every array equal to
its count; every changed sentence read against the 12:16 deck. Emailed 20:25 (Resend
01a14b1c-e60d-7d5b-a7df-ed387e3286c4). The build overwrote the local copy of the 16:55 deck
because it reused the round-17 file names; round scripts must never write over a sent file.

## 2026-10-17 (late afternoon) — Wiley Q4 bundle: links lost in the duplicate merge, put back with provenance; a build fails on a silent loss

### Goal
A question from the user ("did we find zero counter-evidence?") led to the finding that the
duplicate-merge step of 16 Oct had dropped scenario links: it carried wording, dates and
sources to the kept row and not the merged rows' ratings, and the link judge then rebuilt the
survivors' links from nothing. The audit of all 321 rows for the quarter found 74 lost links
(65 confirming, 9 countering) on 35 surviving rows. The deck's counts matched its lists all
week because both read the same thinned record.

### Link provenance (`wiley_event_extraction.py`)
Every entry in `scenario_relevance` is now one of: an active link (`judged`, `decided_by`,
`decided_at`, `rationale`), a candidate (`candidate`, `inherited_from`, `inherited_at`), a
rejected link (`rejected`, `rejected_by`, `rejected_at`, `rejected_reason`, kept as the record),
or a hand-set link (`locked`). `_normalize_scenario_relevance` and therefore every count ignore
candidates and rejections. `inherit_links` runs in the merge: the merged rows' active links go
onto the survivor as candidates (a link the survivor already holds records the twin in
`also_from`; a rejected link is not re-litigated). `links_to_decide` gives the link judge, per
row, this run's proposals, the row's candidates and the links a previous run kept; the judge
prompt (1.1.0) carries each link's `source` and returns a decision with a direction for every
link. `resolve_links` writes the keep or the rejection with the judge's reason, leaves a
candidate undecided when the judge gave no verdict, records a candidate on a hand-locked
scenario as rejected by the lock, and allows one active link per scenario (the lower-probability
one of two kept directions is recorded as superseded). `judge_event_links_for_bundle(row_ids=…)`
re-judges chosen rows only.

### Build gate (`audit_merged_links`, `wiley_bundle_supervisor.py`)
After the events stage, every active link on a merged-away row must be on its final survivor as
an active link with the same scenario and direction, or as a rejection with a reason. Otherwise
the build raises `BundleRequiresReviewError` with one finding per gap ("link never carried to
the survivor", "undecided candidate on the survivor", "direction changed on the survivor with no
recorded decision", "survivor row missing" when ratings would be lost). A locked re-export is
gated the same way.

### Review checks (`wiley_narrative_review.py`)
An actor with two events in one sentence ("Anthropic's Claude filing a false tip … in parallel
with Anthropic's OpenEvidence partnership") had the label near one mention held against the
other event. A label now counts only around the mention whose stretch of text up to the next mention
carries the event's own subject words. The event-count check reads "zero counters" and "no
counter-evidence". A repetition check flags a two-word phrase repeated within four words (a
repair twice produced "previously requiring tasks previously requiring"). `review_and_repair`
takes an `accepted` snapshot of the last sent bundle's text: a judge-only error on a segment
identical to it is advisory, because the judge is not deterministic and its fresh errors on
reviewed text sent the repair agent over sentences it then garbled. The What's Changed list
ranks events the letter names first and shows them in the letter's order.

### Repair on wileytest (data)
Links backed up to the session scratchpad (`links_backup_before_repair.json`). Inheritance
applied to 41 survivors (54 candidates), link judge run on those rows (111 s; per topic it
rejected 0, 13, 21, 13, 2 and 6 links with reasons), audit after: zero gaps. Of the nine
counter ratings on merged rows: four stand on their survivors (OpenAI's 722 papers against Open
Infrastructure Transformation; the dropped NIH veto order against Political Centralization,
twice; the train-American-scientists initiative against Collapse), four were rejected by the
judge with a reason (Meta's weights, the AstraZeneca–Summit deal, AbbVie's Juvmo approval, the
veto withdrawal against Collapse), one was superseded by the judge's confirming reading of the
same event (Biocon's Perjeta settlement). Ten scenarios changed count or status; see
`count_changes.json`, with each link marked restored or fresh. Three status changes rest mainly
on fresh ratings the judge made when it re-read those rows: NISQ Limitations and Proprietary
Inertia to crowd_wrong, Error Correction Unlocks Practical Applications to holding.

### Verification
`tests/test_wiley_event_links.py`: 10 tests on the pure functions (inheritance with a conflict
and a twin, decisions for proposals, candidates and previous links, keep/reject/unresolved,
superseded directions, lock rejection, no re-litigation of a rejection, repeated runs stable,
audit naming each gap kind, counts ignoring rejections and candidates); green on the bugfixing
venv against the wileytest tree and against bugfixing. Live audit on wileytest: 74 gaps before,
0 after. The first build after the repair stopped at the gate on two undecided candidates
(correct behaviour; resolved, then clean). Final build 16:54: reviewer approved_with_warnings with zero errors, narrative review clear with no repairs in its last pass, 26 slides differ from the 12:16 deck in text (counts, statuses, evidence lists, repaired sentences, the What's Changed order), HTML 66 confirming and 11 countering records with no gaps.

### Propagation
Code on bugfixing (canonical), wileytest and wiley by patch script; commit the commit titled "Wiley bundle: links lost in the duplicate merge, put back with provenance". Data repair on
wileytest only. Restart queued after the commit.

### Lessons
- NEVER let a step that rewrites a row drop fields it does not understand. The merge wrote
  wording and left the links behind; nothing downstream could tell.
- A count that matches its list proves nothing about what the list lost upstream. Audit the
  rows that leave the deck, not only the rows on it.
- "Zero counter-evidence" is a finding to check, not a result to report. The pipeline still
  does not search for evidence against a scenario; this repair restores what was found.

## 2026-10-17 (afternoon) — Wiley Q4 bundle: a fully locked bundle is a plain re-export

Once every bundle narrative key and every topic's narrative keys are locked, a build no longer
asks the planner or runs a writer: `_bundle_fully_locked` in `wiley_bundle_supervisor.py` sets an
empty plan, the humanizer and the narrative review have nothing to do, and the reviewed text goes
to the reviewer and the render. A build-only run on wileytest went from ten to twenty minutes to
95 seconds, with the deck text-identical to the sent one. The trade: a locked bundle does not
notice evidence edits on its own, so the runbook rule after a record change stays unlock, rerun
the review, lock.

## 2026-10-17 (early afternoon, twelfth review) — Wiley Q4 bundle: matrix cells on their rows; a parent lock covers its children everywhere

The twelfth review found the middle-row cells of the HTML matrix had no grid placement, so the low
cells sat beside the MIDDLE label. Fixed in the CSS (`#cell-mid-*` on row 3, `#cell-lo-*` on row 4)
and the build script now reads the grid rules back from the generated file.

The rebuild for that fix exposed a worse thing. The planner chose to regenerate the executive
letter on a plain rebuild, the lock on `exec_summary` was not honoured because the exec stage
looked only for `exec_summary.<field>`, and the in-pipeline narrative review then repaired the
fresh letter twice and rewrote six tension displays and a body. `_is_locked` and
`_exec_summary_locks` in `wiley_bundle_supervisor.py` now treat a locked parent as covering its
children at every lock check (overview, letter, expert commentary, the exec stage's restore). The
reviewed letter, lede, displays and body were restored by hand from the 10:51 files, and the sent
deck is text-identical to that one.

## 2026-10-17 (midday, eleventh review) — Wiley Q4 bundle: the HTML exports every judged record, three consensus bands, date bases on every row

The eleventh review read the HTML and the docx against the deck. The prose matched across the three
files; the HTML did not match its own totals. Four scenario ledgers listed six evidence rows
against declared totals of ten, ten, nine and eight (thirteen confirming records missing), the
calibration matrix read every basis under 60% as low consensus and so put a 58% scenario in the
outlier row, two records had no date basis, and inferred dates were shown bare.

- `forecast_bundle_html.py`: every confirming and countering record is exported (the `[:6]` cap is
  gone), so a drawer's "Confirming (10)" lists ten and the print ledgers expand the full lists. The
  matrix has three rows as the methodology defines them: high consensus at 60% or more, a middle
  band from 41% to 59% ("below the high-consensus threshold", leaning or undecided), low at 40% or
  less; only the low row carries the outlier reading, and an unknown basis goes to the middle row.
  Event lists label dates "reported" (article basis), "inferred", or "date basis unknown".
- `_sync_events_into_payload` and `_fmt_event_line`: "What's Changed" rows and evidence-slide lines
  say "inferred YYYY-MM-DD" for inferred dates, as the notes already did.
- The humanizer rewrote a locked, reviewed letter on a plain rebuild (an Oxford comma in the
  reviewer's sentence). `humanize_bundle_payload` matched locked paths exactly, so a lock on
  `exec_summary` did not cover `exec_summary.letter`; it now covers children and list items. The
  in-pipeline narrative review runs whenever the humanizer changed a field, not only after a writer
  stage (`wiley_bundle_supervisor.py`).
- wileytest records: 2248 (Sun Pharma) and 2250 (AI2 OlmoCore 3) had no date basis; the articles
  do not date the actions, so both are "reported" on the article date.

## 2026-10-17 (morning, tenth review) — Wiley Q4 bundle: where a development takes place, and whether it was announced before the window

One finding on slide 3. The letter's international sentence listed "WashU Medicine researchers'
prize-winning tool" under "non-U.S. research infrastructure". Washington University School of
Medicine is in St. Louis, and the university announced the award on 14 September 2026, a week
before the forecast; the 1 October article the extractor dated it by was later coverage. The
window judge could not see that, because the article never says when the award was made.

- `geography_findings` (`wiley_narrative_review.py`): a sentence framed as international ("Internationally",
  "non-U.S.", "outside the United States", "overseas", "in Europe") is read development by
  development. Each named event (actor words plus one of its own subject words in the sentence,
  so "IonQ's Cambridge centre" is one IonQ row, not all of them) goes to the new
  `wiley_geography_agent`, which says where the development takes place: `us`, `non_us`, `mixed`
  or `unknown`. The place is the development's, not the head office's, so IonQ's Cambridge centre
  and Google's access for 200 European researchers pass and the WashU prize is an error. Verdicts
  are cached per event for the run. "geography" is a preflight-owned category.
- `judge_event_precedence_for_bundle` (`wiley_event_extraction.py`, after the window judge): for
  each deck event, a Bright Data web search on the actor and the subject's distinctive words, then
  the new `wiley_precedence_judge_agent` reads the results and says whether the same action was
  announced before the window, citing the result and its date. A verdict is verified only when
  the cited result is one of the results the code sent, carries a date before the window that the
  code can read in its own title, snippet or URL, and names the actor, two subject words and the
  action word; the rest are unverified. The judge applies nothing on its own: both lists go into
  the synthesis payload under `precedence_review` for an analyst, and `WILEY_PRECEDENCE_APPLY=1`
  moves the verified rows to historical, dated by the announcement, out of the deck, with the
  "What's Changed" list re-synced. The
  search budget is the host's shared Bright Data allowance, so a run checks at most
  `WILEY_PRECEDENCE_SEARCHES` events (default 60): the ones the narrative names first, then the
  ones on an evidence slide, then the rest by confidence. `WILEY_SKIP_PRECEDENCE=1` skips the
  stage. The first dry run (17 Oct 2026, 60 events, 18 minutes, 20 searches without results) called two rows verified and both were precursors, not the action (CERN's 130 clusters in April for an October expansion to 139; an order being drafted on 20 September for its abandonment on the 23rd), and nine unverified, two of which were worth a hand edit: the 20,000-device Coathanger compromise cited in a 7 October Dutch warning was disclosed in 2024, so the record now says the warning is the development and the compromise its context, and CERN's expansion is "reported 15 October" because the article does not date it. So the judge applies nothing on its own: its proposals are stored in the synthesis payload under `precedence_review`, the verified tier also requires the action word, and `WILEY_PRECEDENCE_APPLY=1` is the only way it moves a row.
- `_sync_events_into_payload`: a "What's Changed" row whose date is the article's says "reported
  2026-10-02", as the evidence notes do; the HTML's ledger and event-explorer lists carry the same
  label (`forecast_bundle_html.py`).
- Prompts: judge 1.5.0 (geography), repair 1.5.0 (a U.S. development leaves the international
  list), exec summary 3.5.0 and cross-topic 1.4.0 (the place is the development's).
- wileytest records: 2608 (WashU prize) dated 2026-09-14, historical, out of the deck, hand note.
  Letter sentence replaced by hand with the reviewer's wording; the narrative review then ran
  clean over the whole bundle.

## 2026-10-16 (night, ninth review) — Wiley Q4 bundle: counts from the judged list, date provenance in the records

Two findings, both in the evidence records. A topic synthesis said "9 confirming events" for a
scenario whose evidence slide listed eight: the count had gone stale when a row left the ledger
and no deterministic check counted events per scenario. And the record for NSF's $1.4 billion
said "withheld on 2 October" when the report describes an amount accumulated over the preceding
year; the date-type check had let it through because a same-day event's subject words matched
the sentence.

- `_event_count_findings` (`wiley_narrative_review.py`): "N confirming/countering events" in a
  sentence that names a scenario (full name or its first two or three words; the looser
  two-word match read "partnership … biosimilar" as a scenario name) must equal that scenario's
  ledger count; a sentence naming none passes when any scenario has the count.
- `_date_basis_findings` narrows same-day events by actor first (initials count, matched in
  the date's own clause), then by subject words. Day-first dates ("2 October") were invisible
  to every date check, because the shared `_DATE_WORDS` pattern is month-first only; the
  review module now reads them too, in the date check, the date-type check and the figure
  stripping.
- `_historical_findings`: a sentence that restates a row the window audit holds as
  historical (three shared distinctive words, the actor named, no context marker) is a
  `window` error; the ledger now carries each topic's historical rows.
- Evidence-slide notes carry each row's date type ("reported", "dated", "inferred") and stage
  beside its source.
- Window judge 1.0.3: a season is its last month; a precursor's date (a tip, the cuts an
  initiative responds to, an amount accumulated over a year) is not the event's date. Its
  second pass on the Q4 set still over-reached on two rows and was not applied; the NIH record
  was dated by hand from the ACLU article (summer terminations, before the window) and left as
  context, and the $810 million rescission package was recorded from the White House PDF of
  25 September as a proposal across 11 accounts with $27.7 million for AHRQ research, judged
  confirming with a rationale that keeps it distinct from GAO's 7 October finding.

## 2026-10-16 (late night) — Wiley Q4 bundle after the eighth review

The eighth review read a deck whose overview, themes, decision framework and letter had been
regenerated one minute before it was sent. The round-seven review had run and passed; then a
rebuild for a one-line body edit let the planner rerun the cross-topic and letter stages, and
nothing reviewed what they wrote. The findings were the writers' usual classes on fresh text:
a causal link from pharmaceutical patent pressure to a publisher's portfolio review, rates and
capacity ("incidents are outpacing validation partnerships: ten events versus five") read off
scenario counts, a February 2025 contract cancellation dated 25 September 2026, article dates
written as occurrence dates, and theme bodies of five sentences shrunk and cut on the slide.

**The pipeline reviews what it writes** (`wiley_bundle_supervisor.py`). A new stage after the
bundle payload is saved runs `review_and_repair` whenever any writer stage ran in that build,
before the reviewer and the render, and reloads the repaired text. `WILEY_SKIP_NARRATIVE_REVIEW=1`
turns it off for a run. The hand-run scripts lock the bundle and topic narrative keys after
the review, so a planner regeneration restores the reviewed text.

**Window membership** (`judge_event_window_for_bundle`, `wiley_window_judge_agent` 1.0.1). The
extractor dates an event by its article; an in-window article that revisits an earlier action
became a new event. The judge reads each included event with its source article's title, date
and summary and classifies it in-window, historical (with the occurrence date the text gives)
or unknown. A statement made in the window (disclosed, apologised, reported) is in the window
whatever it describes. A historical row with an occurrence that ends before the window is dated
by it, marked `historical` and taken out of the deck; one without such a date stays as a report
(`date_basis` article). Year-only dates ("in 2026") place nothing before the window. It runs after
the link judge in `run_event_extraction`. On the Q4 2026 set it found the NCES row (set by hand
to 11 February 2025 from the AP report), the OpenAI scrape of UN data (April to June) and the
second-term climate cuts; five of its first verdicts over-reached and were reverted by hand.

**Three more checks** (`wiley_narrative_review.py`): `_rate_findings` (outpacing, faster than,
keeping pace, scale gap, can no longer absorb, is accelerating; passes when the sentence says the
counts do not measure it), `_bridge_findings` (two topics' terms in one sentence with a causal
connector, not marked separate; topic terms are the words unique to one topic's name, scenarios
and actors), `_length_findings` (theme body three sentences or 380 characters, overview seven or
1,000, framework body five or 720). The themes, overview and framework slides show whole
sentences and carry the full text in the notes, the themes with each named topic's judged events
and sources.

Prompts: judge 1.4.0, repair 1.4.0, cross-topic 1.3.0, letter 3.4.0, window judge 1.0.1.

## 2026-10-16 (late) — Wiley Q4 bundle after the seventh review

The seventh review was a targeted handoff: a wrong company on the expert view, breaches
placed at review platforms the ledger has no incident at, a causal link the events do not
state, an equity investment filed under licensing, a count of nine filings that included a
lawsuit, a swapped comparison baseline, and tension bodies cut mid-clause with an ellipsis
on the synthesis slides. Each is now a check in code, mirrored in the judge, repair and
writer prompts, and the slide shows a complete sentence. Commit below, same hunks on
wileytest and wiley.

**Who did it, where, and what kind** (`wiley_narrative_review.py`). Five deterministic
checks were added to the preflight. Actor attribution: a clause that shares three
distinctive words with a ledger event, one of them rare, and names another actor but not the
event's, is an identity error ("OpenAI models submitting false tips to police" for
Anthropic's Claude). Actor names include initials (NSF, GAO) and three-letter acronyms;
words shared by three or more actors (Quantum) name none; the check runs per clause so a
list of nine filings beside Samsung's deal does not become Samsung's. Transfer: a security
word and a peer-review or editorial-platform phrase in one sentence, with no ledger event at
such a platform and no analogy or hypothesis marker before the security word. Causal: "is
forcing", "accelerating demand for", "is prompting" between developments, unhedged. Deal
type: a transaction label (licensing, investment, acquisition, approval, settlement…) that
introduces a named event within 120 characters, or follows it within 40, must cover the
event's own kind; a colon list stays one clause. Comparison baseline: "once reserved for X"
keeps the event's X by head noun. The type-count check now allows adjectives between the
number and the type ("nine generic/biosimilar submissions") and compound types ("submissions
and approvals"); the Too-early progress check matches a scenario by its first two
distinctive words ("private research capital" for Private Capital Drives AI Innovation
Leadership) and counts "emergence" as a progress word. Judge errors in these categories on
a sentence the preflight passed are advisory.

**Display sentences** (`wiley_bundle_supervisor.py`, `forecast_pptx_export.py`,
`wiley_display_agent.md`). A tension body longer than the synthesis panel shows is
rendered as `display`: one complete sentence of at most 170 characters that the briefing
writer supplies, or that the new display agent writes from the body. `display_ok` checks it
in code (length, no ellipsis, a full stop, every figure and capitalised word from the
body; month names allowed). `finish_displays` then runs the preflight and the judge on the
displays, the judge seeing each display's body and flagging only what the display adds (a
changed actor or object, a gloss); a failing display is rewritten with the finding as
feedback, up to three passes, then dropped, and the slide falls back to the clause cut.
Sonnet 4.5 copied the body's first sentence until the agent was given a word budget (22)
and told not to copy. A repaired body drops its display; `review_and_repair` calls
`finish_displays` at the end. On the Q4 2026 bundle 17 of 18 displays passed; one was set
by hand after the judge rejected it on a scenario claim the sentence does not make. The
full body stays in the notes.

**Cross-topic writer sees the ledger.** `_cross_topic_payload` carried a headline, a
Strengthening/Stable/Cooling distribution and one theme label per topic, and no events;
that is where the review-platform breaches and the "emerging" reputation economy came from.
It now carries each topic's status sentence, scenarios with their judged events, the
reconciled events and the briefing lede, with the organisation and metric definitions.

Prompts: judge 1.3.0, repair 1.3.0, briefing 1.4.0 (`display`), cross-topic 1.2.0, recs
1.3.0, expert view 1.3.0, display agent 1.0.0.

## 2026-10-16 (night) — Wiley Q4 bundle after the sixth review

The sixth review confirmed the count, metric and transaction-state fixes and left findings
about meaning that survives a correct count. Commit below, same hunks on wileytest and wiley.

**Date type and statement dates.** The preflight now reads each date in a sentence against
the ledger: a date every matching event holds as an article date ("reported") cannot be
written as when the development happened, and a date whose event is a statement (apologised,
disclosed, warned) belongs to the statement, not to what it describes ("agents accessed
Medicare on 29 September" for an apology of that date about June). Ledger events carry
`date_basis`; the judge, repair and writer prompts carry the same rule.

**Event type and stage.** "Ten completed agreements" for a ledger of releases, platform
access and launches is an error: a count described by one type must match the actions of
that scenario's events. "Agreed to integrate" stays an agreement; "will host by summer 2027"
stays future.

**Hypothesis as fact.** An overview, theme, decision-framework or expert-view sentence that
describes a scenario with no judged events as emerging, accelerating or routing around
gatekeepers is an error unless it marks itself as a watch item or a hypothesis. The judge
also checks platform-breach claims against named incidents and recommendations against the
named tool's documented scope (a generation-time watermark on all published material).

**The expert view is reviewed.** Slide 4 was written from forecast-time sample headlines
and was never a review segment; it still said the administration was "asserting veto
authority". It is now written from the period's events (`named_events` per topic, with
state and date type) and reviewed with everything else.

**Synthesis slide layout.** Section positions come from the estimated height of the text
above them (about 60 characters per line at 9.5pt), bodies are cut at a sentence boundary
at 180 characters (120 if three still do not fit), and the full text sits in the notes.

## 2026-10-16 (evening) — Wiley Q4 bundle after the fifth review

The fifth outside review of the Q4 2026 deck found six P1 defects. Four of them had one
cause: the writers and the narrative judge saw each topic's events as one pool, so a
synthesis could credit a scenario with events its evidence slide never shows, count
statuses that matched no slide, and quote an event count as "10 points". Commit 6a8d85fb,
applied as the same hunks to wileytest and wiley (their writer prompts stay on Sonnet 4.5).

**Each scenario carries its own events.** `_topic_data_payload` lists, per scenario, the
events judged to bear on it with their direction, and a written-out tally
(`status_sentence`: "Of 5 scenarios: 2 holding, 3 too early."). The writers are told that
only a scenario's own `events` confirm or counter it. The narrative judge's ledger has the
same per-scenario lists, and a sentence crediting a scenario with any other event is
`absent`.

**Editor regeneration passed the writers no events.** `regenerate_single_stage` called
`_topic_data_payload(a)` without `named_events`, so every scenario read Too early to a
writer regenerated from the editor, and the round-seven ledes carried tallies from nowhere.
It now loads the same events the pipeline writers get.

**Article titles out of the writers' input, again.** The emerging-theme `sample_articles`
were forecast-time headlines; "Vought will reportedly be given veto power over all NIH
grants" (21 Sep) became a recommendation's present tense three weeks after the plan was
dropped. Themes are label and size only now.

**Four more deterministic checks in the narrative preflight.** Status counts in prose
("one holding, four too early") against the ledger tally; "no events" / "left no mark"
claims against the named scenario's counts (direction-aware: "no countering events" is only
wrong when there are some); "N points" against the article-share deltas and nothing else;
and every key signal must name an event from its scenario (or the topic) or start with
"Watch:". Judge `metric` findings block again, since the points check now owns the case
that made them advisory.

**Judge and repair prompts.** Event identity, "coverage is not behaviour" (an article-share
delta never shows investors pricing or analysts re-rating), "an enabling step is not the
outcome" (a review launched, a bond put on a 2028 ballot, an award), and a repair rule for
key signals.

**Hand-set links survive.** A scenario link with `"locked": true` is kept by the link judge.
The NIH abandonment event had lost its counter-link in the merge.

**Deck.** The briefing synthesis slide fits whole sentences at 9.5pt (tensions up to 300
characters, lede and view up to 1,050 together) and puts the full text in the notes instead
of shrinking to 8.5pt (and does not split a sentence at "U.S."). The Key Insights evidence count shows from one scenario, not two. The
methodology slide states the status thresholds (basis ≥60% high, ≤40% low) and the two
cutoffs (article-share assessment date; event window to export).

**Rows corrected by hand on wileytest** (`edited_by` says why): Informa / Taylor & Francis is
one record, 6 Oct, "announced plans to separate and launched an options review", outcome due
March 2027 (three duplicates merged, one of which said "separated to become independent");
the 23 Sep abandonment of the NIH veto order counters Political Centralization; planqc's
award is the Made in Europe Award 2026 of 16 Sep, out of window and unlinked (the article
summary had read "home and small business use" into a headline pun).

**Run scripts from the tenant tree.** Deck overlays live in `data/wiley_horizons` relative to
the working directory. A pipeline script started in the bugfixing tree against the wileytest
database used bugfixing's overlays, where Open Science has no display name, so that topic
dropped out of the narrative review and the regenerations.

## 2026-10-16 (late) — Wiley Q4 bundle after the round-four review

The fourth independent review found the narrative still out of step with the ledger in three
ways: a synthesis naming "supporting articles" the evidence slides never show, sweeping status
claims ("all five scenarios too early") that two ledgers contradicted, and event-to-scenario
links that accepted adjacent evidence (a novel-drug deal under a biosimilar scenario, an
error-correction milestone as a practical application). Commits f2166eda through 79eaf5b3,
live on bugfixing, wileytest and wiley.

**Writers and judge read events only.** The per-scenario `top_supports` / `top_contras` article
titles are no longer in the writers' input and the narrative judge's ledger, so a lede cannot
name "two supporting articles" that differ from its slide's two events.

**Wider review coverage.** The executive decision framework and every scenario's key signals and
strategic imperative (the text on the strategic-domain and scenario slides) are now review
segments, written back to `forecast_scenario_verdicts.synthesis` on repair.

**Two more deterministic checks.** A sweep over a topic's scenarios ("all five", "none of the")
must match every scenario's ledger status, or it is an error the judge cannot miss. A judge
error about a sentence that restates a ledger event almost word for word ("2,800 viruses" vs
"over 2,800 viruses") is wording, demoted in both the narrative review and the bundle reviewer.

**Links: Jev proposes, the judge decides.** Jev answers relevance only at 0.6; a second judge
(gpt-5.4, `wiley_link_judge_agent`) keeps or drops each proposed link with a one-line rationale
stored on the link, applying the rules about adjacent sectors, enabling milestones, single
instances and public funding. On Q4 it dropped 214 of Jev's proposals and kept 69. A first
attempt with those rules inside Jev's question left Quantum Advantage with no links at all;
that nuance belongs with the judge that reads the whole claim.

**Letter gate, again.** Titles carrying a banned word are quoted in three forms: the full title,
the shortest prefix that holds the word ("Credibility Crisis"), and any Title Case run of three
or more words (last quarter's tail risk, restated by the installment letter), case-insensitive.
The humanizer, the grounding check and the golden gate rewrite the letter after its gate; the
pipeline now re-quotes after them and keeps the gated letter if a rewrite reintroduces a word.

**Bundle reviewer sees the judged events.** Its per-topic data was built without events, so
every scenario read "Too early" and the reviewer called every correct lede an error.

**The loader that fed the writers (e882cc4d).** The pipeline's own event loader trimmed every
event to actor, action, subject and date, dropping the judged scenario links, so the writers
and the bundle reviewer saw every scenario as "Too early" while the exports, which use the
full rows, showed "Holding". That is why the writers kept producing "all five scenarios too
early" and the narrative review spent its repair rounds undoing it. The loader now returns the
full collapsed rows and the agents receive a trimmed copy with the links.

**Letter regeneration from the editor (28aa8d10, 7fb455e6).** The single-stage path had no
length or severity gate, and the humanizer and grounding check shortened a 420-word letter to
387 after the gate; both paths now gate, retry and keep the gated letter when a rewrite
breaks it. Grammar-only and self-approving reviewer findings are advisory.

**Extractor.** A retrospective account of earlier developments is `article`-dated, not
`stated`; the deck says "reported on" for those rows. A date later than the article is an
effective date (a licence "from April 2027"), so the article date stands in. The key-insights slide counts scenarios
without judged events, the same count the evidence slides show. Topic dividers label the
tracker date "Article-share assessment" next to the evidence window.

