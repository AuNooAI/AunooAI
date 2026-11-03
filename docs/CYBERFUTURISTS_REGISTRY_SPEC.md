# Cyberfuturists vendor and investor registry

- **Date:** 2026-11-03. This version follows the second Goldfish review
  (`docs/egm-review/CYBERFUTURISTS_REGISTRY_SPEC/round2/`), mainly its stage 8 recommendations.
- **Status:** Built on 2026-11-03 as its own site, `cyberfuturists.aunoo.ai` (registry market 1),
  not yet public. Section 15 lists where the build differs from this document, including that it
  is not on bugfixing as 4.1 proposed.
- **Decision owner:** Oliver Rochford.
- **Scope:** The backend and data behind the new cyberfuturists.com landing page: an international
  master list of cybersecurity vendors, tagged by what they do, and the investors that back them.
  The landing page is being built separately. It draws every page from the JSON this document
  defines (decision 4.2).

## Terms

- **bugfixing** is AuNoo's own working site (`bugfixing.aunoo.ai`, app port 10004, database
  `test`). It already publishes aisocnews.com under the Cyberfuturists name.
- **A tenant** is one site with its own app and database. Besides bugfixing, two matter here, both
  AuNoo's own: `ctem.aunoo.ai` (database `ctem`, the CTEM Europe market) and `aisecurity.aunoo.ai`
  (database `aisecurity`, published as aisecwire.com).
- **The Market Monitor** is the part of the app that keeps a list of vendors for a market. For
  most markets it also collects data about each vendor and publishes analysis pages.
- **The market tick** is the Market Monitor's 10-minute background job that does that collection.
- **Paid reads** are the Bright Data calls the market tick makes to fetch a vendor's LinkedIn
  profile, LinkedIn posts and Crunchbase record. Each costs money per call.
- **A tag** is a label from a fixed list that says what a vendor does or what kind of company it
  is. Tags are grouped into facets (decision 4.5).
- **The analyst** is whoever maintains the registry on AuNoo's side; today that is Oliver.
- **MCP** (Model Context Protocol) is the interface Claude and other assistants use to query the
  site.

## Problem and goals

cyberfuturists.com used to list European security vendors and investors. The old site was a
one-off Lovable (AI-generated React) app on Supabase, and nobody kept its data up to date.

AuNoo already tracks 261 vendors in depth on three markets: aisocnews.com (AI in the SOC),
aisecwire.com (AI security) and CTEM Europe (exposure management, which includes international
vendors despite its name). Each lives in its own database with its own categories, and none is a
list of the whole field.

The registry is that list. It records who each vendor is, what it does, where it is based and who
backs it, and tags it so readers can filter across categories. It does not collect news, social
posts, headcount or funding. Vendors on the three markets are copied in weekly, which fixes the old
site's problem: the list keeps itself current from data AuNoo already maintains.

### Goals

1. A public, filterable list of cybersecurity vendors worldwide, with a page for each.
2. One tag list that classifies every vendor, whatever market it came from.
3. A public list of the investors behind those vendors.
4. A login-free way for a vendor to ask to be listed or corrected, with a person approving each
   request.
5. The old site's data and the three markets' vendors carried over, and new vendors on those
   markets picked up within a week.
6. JSON the landing page draws its pages from.
7. No paid reads and no AI calls.

### Non-goals

- Collecting data about listed vendors. A vendor that needs in-depth tracking is added to a
  collecting market the normal way.
- Facts that go stale within months, such as headcount and funding totals.
- HTML pages served by the app (decision 4.2).
- Vendor or investor logins, file uploads, investor contact management.

## 1. What the old site was

The zip (`cyberfuturists-main.zip`) is a Lovable-generated React site on Supabase (hosted Postgres
with built-in logins). The backup (`db_cluster-09-07-2026@03-47-07.backup.gz`) is its Postgres
cluster as a plain-text `pg_dumpall`, so its tables can be read without restoring it. Measured on
2026-11-03:

| Old table | Rows | What it held |
|---|---|---|
| `investors` | 75 | VC firm name, type, website. The contacts and comments fields were never filled in. |
| `vendordata` | 38 | A Bright Data LinkedIn scrape of European security vendors (Acronis to WithSecure): HQ, size, founded, website, Crunchbase link, LinkedIn "specialties", description, last funding round, named investors. |
| `vendors` | 2 | Self-submitted listings: a test row, and Hornetsecurity, submitted on 2026-03-23. |
| `profiles` / `auth.users` | 6 / 7 | Vendor accounts: Fennsec, Picus, Auguria, Hornetsecurity and two test accounts. One login has no profile. |
| `blog_posts`, `research_reports` | 3, 1 | Links to three LinkedIn articles; the Security Pipeline report PDF. |
| Five analyst and upload tables | 2 rows in total | Test rows only. |

The registry takes the 38 vendor records, the 75 investor names, the Hornetsecurity submission and
the form's 16 categories (as tags). The report PDF, blog links and site images go to the
landing-page builder.

## 2. What exists

### 2.1 Vendor sources

Counted on 2026-11-03.

| Source | Vendors | How it categorises them | HQ countries |
|---|---|---|---|
| Old cyberfuturists.com scrape | 38 | Not at all; only LinkedIn "specialties" free text | European |
| aisocnews.com: bugfixing, market 2 "AI in the SOC" | 121 | 113 are "AI Security / SOC Automation"; `bw_market_vendor_controls.segment` marks 9 as `ai_mdr` | 82 in the United States |
| aisecwire.com: aisecurity, market 1 "AI Security" | 53 | Five sub-categories | Mixed |
| CTEM Europe: ctem, market 1 | 90 | Eight sub-categories | The baseline says European for all 90; the LinkedIn profile disagrees for 8, 6 of them outside Europe (US, Canada, Singapore, Vietnam) |

These add up to 302. Matched by website domain, 12 old-site vendors are also on CTEM Europe and 3
aisecwire.com vendors are also on aisocnews.com, leaving **287 distinct vendors**. Leaving out
Ericsson Enterprise (4.4) gives **286**, the figure the import is checked against. Binalyze and
Sekoia from the old site already exist as brands on bugfixing.

Nearly every vendor on the three markets has a collected description in `bw_entity_profiles`
(120 of 121, 53 of 53, 89 of 90). These are LinkedIn "About" texts fetched through Bright Data;
decision 4.7 covers how they are used.

aisocnews.com's "AI Security" category means AI used for security operations. aisecwire.com's means
security for AI systems. The tag mapping in 10.2 keeps them apart.

### 2.2 What the registry reuses on bugfixing

- **Market:** a `bw_markets` row is a named list of vendors with scope text
  (`inclusion_criteria`, `exclusion_criteria`) and a `config` JSON. The market tick only processes
  markets with `enabled = TRUE` (`app/tasks/market_monitor.py:407`).
- **Vendor:** a `bw_brands` row joined to the market by `bw_market_brands` (role, category,
  sub-category, `collection_enabled`, and a `baseline` JSON). Its website, LinkedIn page and
  Crunchbase URL are rows in `bw_vendor_identifiers`. Logos are stored as data URIs in
  `bw_brands.logo_data`; no route serves them as files today.
- **Vendor status:** `bw_market_vendor_controls` holds one row per vendor per market with
  `status` (`active`, `acquired`, `closed` or `incumbent`), `acquired_by`, `status_date` and
  `segment`.
- **Per-vendor collection:** the scheduler gives a brand collection schedules only if some market
  row for it has `collection_enabled = TRUE` (`app/services/entity_scheduler.py:208-219`).
- **Brand Watcher:** runs alert checks over every brand with `bw_brands.enabled = TRUE`
  (`app/tasks/brand_watcher_monitor.py:764`).
- **Investors:** `investors()` in `app/services/market_lists.py` builds investor lists from each
  vendor's latest Crunchbase funding snapshot (`bw_vendor_snapshots`), grouping names with
  `_normalize_investor` (case, whitespace and trailing punctuation only; its docstring asks for a
  reviewed alias list rather than fuzzy matching).
- **Forms:** `POST /api/market-monitor/markets/{id}/vendor-request` stores a row in
  `market_vendor_requests` and emails `MARKET_TRIAL_NOTIFY_EMAIL`. aisocnews.com's "missing
  vendor" form uses it, sending company, website, email and note (model `VendorRequest`,
  `app/routes/market_monitor_routes.py:1696`).
- **Review queue:** the Market Monitor tab's Review segment lists `bw_review_tasks` rows.
- **List responses:** `market_lists.envelope()` gives every Market Monitor list one shape:
  `{"data": [...], "meta": {...}}`.

No tag table exists on any of the three databases.

### 2.3 How the pieces connect

1. `scripts/registry_sync.py` reads the three markets (and, once, the old site's dump).
2. It writes registry vendors, tags and investor links into a list-only market on bugfixing.
3. The app serves that market as `directory.json`, `tags.json` and `investors.json`, plus logos.
4. nginx on cyberfuturists.com passes exactly those paths, and the form POST, to the app.
5. The landing page draws the list, vendor, tag and investor pages from the JSON.

## 3. What has to be built

| # | Work | Section |
|---|---|---|
| 1 | One migration: tag, investor and request tables | 6 |
| 2 | A registry add function | 6.3 |
| 3 | The tag list and the mapping from each source's categories | 4.5, 10.2 |
| 4 | `registry_sync.py`: the first import and the weekly copy | 10 |
| 5 | Three JSON endpoints and a logo route | 7 |
| 6 | Registry fields on the vendor-request form | 8 |
| 7 | Review actions and listing edits | 9 |
| 8 | The nginx site for cyberfuturists.com | 11 |
| 9 | Tag and country filters on `get_market_vendors`, and `list_investors` | 12 |

## 4. Proposed decisions

Each decision is a proposal until Oliver confirms it. Open questions are in section 14.

### 4.1 A list-only market on bugfixing

Build it as a market called "Cybersecurity Vendor Registry" on bugfixing, with `enabled = FALSE`
and `config.kind = "registry"`.

- The 121 aisocnews.com vendors are already brands on bugfixing and join the registry as they
  are. Vendors from the other two databases become new registry-only brands on bugfixing.
- The market tick skips any market with `config.kind = "registry"`, even if someone sets
  `enabled = TRUE`. Registry vendors also get `collection_enabled = FALSE`, so their brands get no
  collection schedules from the registry.
- The app answers a registry market only on its registry endpoints (section 7). Its report pages,
  feeds and other views return 404.
- `POST /markets/{id}/vendors`, the Market Monitor tab's Add button, refuses a registry market,
  because it creates brands with collection switched on. Vendors join the registry through the
  sync, the form and the review queue.

**Options rejected:**

- **Standalone tables.** The registry would need its own request table, review queue and list
  plumbing, and could not reuse aisocnews.com's 121 brands.
- **A collecting market.** Every vendor would cost three paid reads, then weekly reads.
- **Querying the three databases on each request.** One copy refreshed weekly is simpler to cache
  and does not tie page loads to two other sites' uptime.

### 4.2 The landing page draws the pages

The app serves JSON only. The landing page draws the list, a page per vendor, per tag and per
investor, and the submission form.

- It avoids two renderers and two link schemes for the same rows.
- nginx exposes four exact paths instead of a report route that also serves other markets.

**Option rejected: app-rendered HTML pages** (as aisocnews.com does). They would give search
engines ready-made pages without depending on the landing page's build. If the landing page cannot
produce crawlable pages, this becomes the fallback (Q1).

### 4.3 No vendor logins

The old site had four real vendor accounts and one real submission. Vendors use one login-free
form (section 8) to ask to be listed or corrected. A person approves each request. A later
"update your listing" link could be a stateless signed link like `_market_report_token()`.

### 4.4 Scope: international

A vendor belongs if it sells a cybersecurity product or service, wherever it is based.

- **Country:** from the LinkedIn profile (`bw_entity_profiles.hq_country`) where there is one,
  otherwise the market baseline. Names are normalised to one spelling per country ("The
  Netherlands" and "Netherlands" become "Netherlands"). The analyst can override it.
- **Region**, for filtering, is worked out from the country: Europe (including the UK,
  Switzerland, Ukraine and the Balkans), North America, Israel, Asia-Pacific, and Other (including
  Türkiye, the rest of the Middle East, Latin America and Africa). The lookup lives next to the
  country list in code.
- A subsidiary is not listed separately; the parent is.
- Large groups with a security unit, such as Thales and Rohde & Schwarz, are listed under the
  unit's name.
- Ericsson Enterprise from the old scrape sells networking, not security, and is left out.
- Darktrace and Qualys, and products they own, are never listed (standing rule for all markets).
- Whether companies based in Russia or Belarus are listed is Q3.

The rule goes into `bw_markets.inclusion_criteria` and `exclusion_criteria`.

### 4.5 Tags

Every vendor carries tags from a fixed list kept in `data/registry_tags.yaml`. A script loads the
file into the database and is re-run when the file changes; there is no tag editor. Tags fall into
three facets.

**Capability** (what the vendor does) has two levels, an area and a capability within it. A vendor
has one to five capability tags. One is its primary tag, which fills
`bw_market_brands.category` (the area) and `sub_category` (the capability), so existing Market
Monitor code keeps working. An area tag on its own can be primary, for a vendor that covers a
whole area; `sub_category` is then empty.

| Area | Capabilities |
|---|---|
| Security Operations | SOC Automation, SIEM and Log Management, Extended Detection and Response, Managed Detection and Response, Digital Forensics and Incident Response, Threat Hunting, Threat Intelligence |
| Exposure Management | Attack Surface Management, Cyber Asset Attack Surface Management, Vulnerability Management, Penetration Testing and PTaaS (penetration testing as a service), Adversarial Exposure Validation, Security Ratings and Third-Party Risk, Digital Risk Protection |
| AI Security | AI Runtime Protection, AI Gateway, AI Red Teaming and Testing, Agent Governance, Agent Identity |
| Infrastructure Protection | Endpoint Security, Network Security, Cloud Security, Email Security, Mobile Security, IoT and OT Security, Zero Trust and SASE |
| Application and Data Security | Application Security, DevSecOps, Data Security, Backup and Recovery |
| Identity | Identity and Access Management |
| Governance, Risk and Compliance | Compliance and Risk Management |
| Services | Managed Security Services, Consulting, Training and Cyber Ranges |

**Offering** (how it is sold): Software, Managed Service, Professional Services, Training, Open
Source. Zero or more per vendor.

**Company type** (scale relative to its security business): Specialist, Incumbent (a large vendor
for whom security is one line among many), Group Unit (a security unit listed under its own name
inside a larger group). Exactly one per vendor; Specialist by default.

Every tag records its source: `source_map` (from the vendor's category on its source market),
`keyword` (matched in its description), `vendor` (chosen on the form) or `analyst`. Keyword tags
are published without review; the analyst removes wrong ones.

**Options rejected:**

- **Free-form tags.** "EASM", "ASM" and "attack surface" would become three tags.
- **One category per vendor.** Acronis would be only backup, Binalyze only forensics.
- **AI tagging.** Not needed for the primary tag: all 261 market vendors get it from the mapping
  in 10.2. Only the 25 old-site vendors that are on no market depend on keywords for it.

### 4.6 Investors

Investors are kept small: a name, type, website, a list of other spellings, and links to vendors.
The weekly sync copies investor names from each market vendor's latest Crunchbase snapshot. A name
it has not seen becomes a new private investor automatically, so nothing waits in a queue. The
analyst publishes investors and merges duplicates when needed.

### 4.7 Descriptions

Descriptions copied from LinkedIn are LinkedIn "About" text fetched through Bright Data.
Republishing them word for word may breach LinkedIn's terms and the vendors' copyright. Proposal:

- Show at most the first two sentences (under 300 characters), with "From the company's LinkedIn
  page" and a link.
- Replace it with the vendor's own text when a vendor submits one through the form.

Whether that is acceptable, or descriptions should be left out until vendors supply them, is Q2.

## 5. Risks

| # | Risk | Mitigation |
|---|---|---|
| 1 | Other markets exposed on the new domain | nginx passes four exact paths for the registry market id only. The app answers a registry market only on its registry endpoints. |
| 2 | Collection or AI calls started by mistake | The tick skips `kind = "registry"` whatever `enabled` says, and registry vendors have `collection_enabled = FALSE`. A test covers both. |
| 3 | A registry vendor attached to the wrong brand and published | Brands are matched by domain, then LinkedIn URL. A name-only match goes to review instead of attaching (10.1). |
| 4 | Private fields leaking | JSON is built from an allow-list (section 7), and `get_market_vendors` returns the same allow-list for a registry market. A test checks both. |
| 5 | Scraped text republished | Decision 4.7. |
| 6 | The sync's read access to other sites | A read-only role, `registry_reader`, with `SELECT` on seven named tables (10.1). Its passwords live in bugfixing's `.env`. The sync reads a fixed column list and stops with an error if a column is missing. |
| 7 | Stale entries | The sync copies `status` and `acquired_by` from the source market. Old-site and form-submitted vendors show when they were last reviewed. |
| 8 | Size | About 300 rows; `directory.json` returns them in one response of a few hundred kilobytes, with logos fetched separately. |

The public form keeps the existing per-IP limit. That limit currently reads the client IP from a
header the client controls; fixing it (read `X-Real-IP`) is a separate change that also covers
aisocnews.com's forms.

## 6. Data model

One Alembic migration, `mm_045_registry`, with `down_revision = 'mm_044'`. The `test` database
has several current revisions, so apply it by name: `alembic upgrade mm_045_registry`.

### 6.1 Tags

| Table | Column | Type and rule |
|---|---|---|
| `bw_tags` | `id` | serial primary key |
| | `facet` | text, one of `capability`, `offering`, `company_type` |
| | `slug`, `label` | text, not null; unique `(facet, slug)` |
| | `parent_id` | integer, references `bw_tags(id)`; set for capabilities, null for areas and other facets |
| | `match_terms` | text array, default empty |
| | `sort_order` | integer |
| `bw_brand_tags` | `brand_id` | references `bw_brands(id)` on delete cascade |
| | `tag_id` | references `bw_tags(id)` on delete cascade |
| | `source` | text, one of `source_map`, `keyword`, `vendor`, `analyst` |
| | `is_primary` | boolean, default false; at most one true per brand (partial unique index) |
| | `created_at` | timestamp, default now |
| | | primary key `(brand_id, tag_id)` |

Tags hang off the brand, not the market, because a vendor's capabilities do not change with the
market it appears in.

### 6.2 Investors

| Table | Column | Type and rule |
|---|---|---|
| `bw_investors` | `id` | serial primary key |
| | `slug` | text, unique |
| | `display_name` | text, not null |
| | `investor_type` | text, one of `vc`, `cvc`, `pe`, `angel`, `public`, `accelerator`, `other` |
| | `website_url` | text |
| | `aliases` | text array of `_normalize_investor()` forms, GIN index |
| | `is_public` | boolean, default false |
| | `created_at`, `updated_at` | timestamps |
| `bw_investor_links` | `investor_id` | references `bw_investors(id)` on delete cascade |
| | `brand_id` | references `bw_brands(id)` on delete cascade |
| | `relation` | text, `investor` or `lead` |
| | `source` | text, one of `old_site`, `crunchbase`, `vendor_submitted`, `manual` |
| | | primary key `(investor_id, brand_id, source)` |

The sync upserts links on that key, so a second run adds nothing. A name that appears in both
`investors` and `lead_investors` is one link with relation `lead`. Entries such as "+ 4 Other
investors" (pattern `^\+ ?\d+ other investors?$`) are skipped.

### 6.3 Listing requests and the registry add function

`market_vendor_requests` gains `payload jsonb`, `status`, `decided_at`, `decided_by` and
`brand_id`. `status` is one of `new`, `approved`, `declined`, `duplicate`, `legacy`, default
`new`. The migration sets existing rows to `legacy`. The table's existing `source` column
(`mm_014`) is untouched: form rows are `form`, and the old-site Hornetsecurity row is `old_site`.
`downgrade()` drops the new columns and tables.

`app/services/registry.py` gets one function:

```
add_listing(conn, market_id, spec, brand_id=None) -> {"brand_id", "created": bool, "warnings": [...]}
```

`spec` holds `display_name`, `website`, `linkedin_url`, `crunchbase_url`, `hq_country`,
`founded_year`, `description`, `description_source`, `tags` (slugs with sources and one primary),
`status`, `acquired_by`, `origin` and `tracked_at`. It does only this:

1. If `brand_id` is given, use that brand and change nothing on it. Otherwise create a brand
   with `enabled = FALSE`, a unique slug, and its logo from `find_mark` (moved from
   `scripts/fetch_vendor_logos.py` into `app/services` so the app can import it).
2. Insert or update the `bw_market_brands` row: role `vendor`, `collection_enabled` and
   `social_collection_enabled` `FALSE`, category and sub-category from the primary tag, and
   `baseline.registry` holding country, founded year, description, `origin`, `tracked_at` and
   `reviewed_at`. On update it fills only empty fields.
3. Insert identifiers the brand does not have yet.
4. Insert tags the brand does not have yet.
5. Insert or update the `bw_market_vendor_controls` row with `status` and `acquired_by`.

It does not touch search keywords, query terms, social accounts, collection schedules or paid
reads. Matching an existing brand is the caller's job (10.1). The existing
`scripts/market_add_vendor.py` and `POST /markets/{id}/vendors` are unchanged for other markets.

`origin` is `{"source": "aisocnews" | "aisecwire" | "ctem" | "old_site" | "form" | "analyst",
"db": "...", "brand_id": ...}`. It stays private.

## 7. Public JSON and logos

All are under `/api/market-monitor/markets/{id}/registry/` and return 404 unless the market has
`config.kind = "registry"` and `is_public = true`. The check is a small helper extracted from
`market_report`'s inline check (`market_monitor_routes.py:1507`), without the signed-link and
subscriber-key paths, which a registry does not use.

| Path | Returns |
|---|---|
| `directory.json` | Every vendor, as below. Filters: `tag` (slug, repeatable, all must match), `region`, `country`, `q` (name contains). |
| `tags.json` | The tag list by facet and area, with a vendor count on each tag. |
| `investors.json` | Public investors, each with its vendors' slugs. |
| `logos/<slug>.png` | The vendor's logo, decoded from `bw_brands.logo_data`, or 404. |

Only `bw_market_brands` rows with role `vendor` appear. The per-vendor `bw_market_brands.is_public`
flag is not used on a registry market: every vendor in it is public once the market is.

**Vendor fields:** the JSON is built from this allow-list and nothing else.

| Field | Type | Source |
|---|---|---|
| `slug` | text | `bw_brands.name` |
| `name` | text | `bw_brands.display_name` |
| `website`, `linkedin_url`, `crunchbase_url` | text or null | `bw_vendor_identifiers` |
| `logo_url` | text or null | `logos/<slug>.png` when `logo_data` is set |
| `description`, `description_source` | text or null | `bw_market_brands.baseline` (4.7) |
| `primary_tag` | `{slug, label, area}` | `bw_brand_tags` |
| `tags` | list of `{slug, label, facet, source}` | `bw_brand_tags` |
| `hq_country`, `region` | text | baseline; region from the lookup in 4.4 |
| `founded_year` | integer or null | baseline |
| `status` | `active`, `acquired` or `closed` | `bw_market_vendor_controls`; `incumbent` shows as `active` (the Incumbent tag carries it) |
| `investors` | list of `{name, slug or null, relation}` | section 6.2; `slug` is null for a private investor |
| `tracked_at` | list of `{site, url}` | baseline; `url` is the site's front page |
| `reviewed_at` | date or null | baseline |

`directory.json` uses `market_lists.envelope()` with the whole list as one page, sorted by name.
The exact field list is agreed with the landing-page builder before phase 4. A CORS header is
added only if the JSON is served from another domain than the landing page (Q4); `feed.json`'s
`Access-Control-Allow-Origin: *` is the pattern to copy.

## 8. Submission form

The same route, `POST /api/market-monitor/markets/{id}/vendor-request`, accepts the extra fields
below only when the market is a registry. Other markets keep today's `VendorRequest` model, so the
aisocnews.com form is unchanged.

| Field | New listing | Correction | Stored as |
|---|---|---|---|
| Company name, website, contact email | required | required | columns `company`, `website`, `email` |
| What to correct | — | required | column `note` |
| LinkedIn company page | required | optional | `payload.linkedin_url` |
| HQ country | required, from the country list | optional | `payload.hq_country` |
| Capabilities, one to five, one marked primary | required, slugs from `tags.json` | optional | `payload.capability_tags`, `payload.primary_tag` |
| How it is sold | optional | optional | `payload.offering_tags` |
| Description, at most 300 characters | required | optional | `payload.description` |
| Consent to be listed | required checkbox | required checkbox | `payload.consent_at`, stamped by the server |
| Contact name, founded year, Crunchbase URL, investors | optional | optional | `payload` |

The server rejects unknown tag slugs, a primary tag outside the capability list, and a country not
on the list. The page shows "We received your request; a person reviews every listing." No email
goes to the submitter. The operator gets the existing notification (Q5).

## 9. Admin side

All review work uses the Market Monitor tab's Review segment (`bw_review_tasks`). Two task kinds
are raised for the registry market only:

| Task kind | Raised when | Actions |
|---|---|---|
| `listing_request` | a form request arrives (`source = 'form'`) | Add (runs the registry add function and shows the new listing's link or the error), Decline, Duplicate. For a correction, the analyst edits the listing and closes the task. |
| `registry_match` | the sync or a request matches an existing brand by name only, or a vendor has no capability tag | Attach to the named brand, create a new brand, or pick tags. |

New session-only routes under `/api/market-monitor`, each behind `_require_admin`:

| Method and path | Does |
|---|---|
| `POST /markets/{id}/listing-requests/{rid}/add` | runs the registry add function on a request |
| `POST /markets/{id}/listing-requests/{rid}/decide` | body `{"status": "declined"}` or `{"status": "duplicate"}` |
| `PUT /markets/{id}/listings/{brand_id}` | replaces the listing's country, founded year, description and tags; sets `reviewed_at` |
| `PUT /investors/{investor_id}` | edits type, website, `is_public`, aliases |
| `POST /investors/{investor_id}/merge` | body `{"into": <investor_id>}`; moves links and aliases |

The UI changes go in `MarketMonitorTab` in `ui/src` and are built with `./ui/deploy-react-ui.sh`.

## 10. Import and weekly sync

`scripts/registry_sync.py --market <id> [--old-site <dump path>] [--apply]` does the first import
and the weekly copy. Without `--apply` it reports what it would do.

### 10.1 Reading and matching

| Source | How it is read |
|---|---|
| aisocnews.com | directly from bugfixing |
| aisecwire.com, CTEM Europe | through `registry_reader`, a read-only role on the `aisecurity` and `ctem` databases with `SELECT` on `bw_markets`, `bw_market_brands`, `bw_brands`, `bw_vendor_identifiers`, `bw_entity_profiles`, `bw_vendor_snapshots` and `bw_market_vendor_controls`. Connection strings are `REGISTRY_AISECURITY_DSN` and `REGISTRY_CTEM_DSN` in bugfixing's `.env`. The role is created once by hand with `sudo -u postgres psql`. |
| Old site | the plain-text dump, first import only, from `vendordata`, `investors` and `vendors` |

For each source vendor the sync looks for an existing brand on bugfixing, in or out of the
registry, in this order:

1. The same website domain (lower case, without `www.`) in `bw_vendor_identifiers`.
2. The same LinkedIn company URL (without query string or trailing slash).
3. The same name, case and punctuation ignored. This does not attach: it raises a
   `registry_match` task, and the vendor waits until the analyst decides.

A matched brand is passed to `add_listing` as `brand_id`. From each market vendor the sync takes
name, identifiers, country (4.4), founded year, description (4.7), category, `status` and
`acquired_by`, and its latest funding snapshot's investor names. A vendor that leaves its source
market stays listed and loses that `tracked_at` entry.

### 10.2 Tags from each source

The mapped tag is the primary tag.

| Source category (exact string) | Tags (primary first) |
|---|---|
| aisocnews.com "AI Security" / "SOC Automation" | SOC Automation |
| aisocnews.com "Operations" / "SOC Automation" | SOC Automation |
| aisocnews.com "AI Security" / "SOC Automation (forensic investigation)" | SOC Automation, Digital Forensics and Incident Response |
| aisocnews.com "AI Security" / "SOC Automation (threat hunting)" | SOC Automation, Threat Hunting |
| aisocnews.com, `segment = 'ai_mdr'` | Managed Detection and Response, SOC Automation; offering Managed Service |
| aisecwire.com "AI Security" / "Runtime Protection", "Agent Governance", "AI Gateway", "AI Red Teaming & Testing", "Agent Identity" | AI Runtime Protection, Agent Governance, AI Gateway, AI Red Teaming and Testing, Agent Identity respectively |
| CTEM "Exposure Management" / "Continuous Testing / PTaaS / Crowdsourced" | Penetration Testing and PTaaS |
| CTEM … / "Exposure Assessment Platform / RBVM" | Vulnerability Management |
| CTEM … / "Security Ratings / Third-party Exposure" | Security Ratings and Third-Party Risk |
| CTEM … / "External Attack Surface Management" | Attack Surface Management |
| CTEM … / "Digital Risk Protection" | Digital Risk Protection |
| CTEM … / "Adversarial Exposure Validation" | Adversarial Exposure Validation |
| CTEM … / "Cyber Asset Attack Surface Management / Controls Monitoring" | Cyber Asset Attack Surface Management |
| CTEM … / "Large incumbent" | area Exposure Management; company type Incumbent |
| Any source, `bw_market_vendor_controls.status = 'incumbent'` | company type Incumbent |

A keyword pass then adds capability and offering tags from each tag's `match_terms`, matched
case-insensitively on whole words against the description and, for old-site vendors, the LinkedIn
specialties. A tag needs two different terms to match, or its exact label once. The pass never
changes a mapped primary tag and stops at five capability tags, keeping those with most matches.
An old-site vendor's primary tag is its keyword tag with the most matching terms, ties going to
the tag listed first in `registry_tags.yaml`. A vendor with no capability tag raises a
`registry_match` task.

### 10.3 Old-site specifics

- **Investors:** the 75 rows lose three exact repeats (Accel, Alicorn Venture Partners, OTB
  Ventures) and two same-firm pairs (Sequoia Capital and Sequoia; Andreessen Horowitz and a16z),
  leaving 70. "Startup Wiuse Guys" becomes Startup Wise Guys; "DTS Global" becomes DST Global. Old
  type `VC` and the 19 empty types become `vc`. All 70 are public, and each old spelling goes into
  `aliases`. Investors named in a vendor's scraped `investors` field become links with source
  `old_site`.
- **Hornetsecurity** comes from the old `vendors` table: a request row with `source = 'old_site'`
  and `status = 'approved'`, and a listing with status `acquired`.
- **Left out:** Ericsson Enterprise, the test vendor row, headcount, the last funding round, the
  six old logins, the blog links, the PDF and the 20 storage images. The PDF and images are
  downloaded for the landing-page builder in phase 3.

### 10.4 Schedule and done-when

A cron file, `/etc/cron.d/cyberfuturists-registry`, runs the sync as `orochford` every Monday at
05:00 with bugfixing's `.venv`, logging to `/var/log/aunoo/registry_sync.log`. A failed run logs
the error and changes nothing, because each run is one transaction.

**Done when** the first import lists 286 vendors (less any held for a `registry_match` decision,
which it reports by name) and 70 old-site investors, every listed vendor has a primary tag, a
second run adds nothing, and `bw_collection_runs` has no rows for the registry market.

## 11. nginx

`/etc/nginx/sites-available/cyberfuturists.com` serves the landing page at `/` from its own files
and passes only these paths to the app on 127.0.0.1:10004, where `<id>` is the registry market's
id (known after phase 1):

| Public path | App path | Cache |
|---|---|---|
| `/registry/directory.json` | `/api/market-monitor/markets/<id>/registry/directory.json` (query string passed) | 5 min |
| `/registry/tags.json`, `/registry/investors.json` | `…/registry/tags.json`, `…/registry/investors.json` | 5 min |
| `/registry/logos/<slug>.png` | `…/registry/logos/<slug>.png` | 1 day |
| `POST /registry/submit` | `POST …/markets/<id>/vendor-request` | none |

Each cached location sets `proxy_ignore_headers Cache-Control Expires`, because the app marks
responses private, and keys the cache on the full request URI. The site has its own cache zone and
its own per-IP zone, declared in `/etc/nginx/conf.d/cyberfuturists-ratelimit.conf` as aisocnews
does in `aisoc-ratelimit.conf`, and it includes the existing `aisocnews-deny.conf` deny list. No
other path reaches the app. The certificate comes from certbot.

## 12. MCP

- `get_market_vendors` gains optional `tags` and `country` filters. For a registry market it
  returns the allow-list fields from section 7, not the raw baseline.
- `list_investors(min_vendors=1)` returns public investors and their vendors.

The MCP market list only advertises markets with `enabled = true`
(`app/mcp_access/tools.py:463`). For the registry to appear, that filter also admits
`config.kind = "registry"`. One line about the registry goes into `data/mcp_site_guide.md`.

## 13. Phases

Estimates are elapsed time for an AI agent doing the work on bugfixing, including running the
tests.

| Phase | Work | Tests | Estimate |
|---|---|---|---|
| 1. Schema and market | `mm_045_registry`; the registry market; the tick guard; 404 on other views; Add button refusal; `add_listing` | migration up and down on a scratch copy of `test` made with `pg_dump`; `add_listing` creates no keywords, schedules or queued reads and leaves a given brand unchanged; the tick skips the market with `enabled` forced on | 3 hours |
| 2. Tags | `registry_tags.yaml` and its loader; the mapping table; keyword match | every source category in 10.2 maps; keyword match on ten hand-checked descriptions | 2 hours |
| 3. Sync | `registry_sync.py`, `registry_reader`, the first run, cron; download the old site's PDF and images | dry-run counts (286 vendors, 70 investors); a second run adds nothing; name-only matches raise tasks | 4 hours |
| 4. JSON | the three endpoints, the logo route, the access helper | 404 on a private or non-registry market; JSON holds only allow-listed keys; tag, region and country filters | 3 hours |
| 5. Form and admin | registry form fields, review actions, listing and investor edits | the aisocnews form still accepts its four fields; registry validation; request to listing end to end; investor merge | 4 hours |
| 6. nginx and MCP | site config, certificate, MCP changes | each JSON path returns 200, `/api/` paths return 404 on the new domain, the landing page's files are served | 2 hours |

After phase 3 the list can be checked on the signed-in Market Monitor tab. Setting
`bw_markets.is_public = true` at the end of phase 4 publishes it.

## 14. Open questions

1. **Who draws the pages?** The spec proposes the landing page, from the JSON (4.2). If the
   landing page cannot produce pages search engines can read, the app would render them instead.
2. **Descriptions:** show a short, credited excerpt of the LinkedIn text (4.7), or leave
   descriptions out until vendors supply their own?
3. Are companies headquartered in Russia or Belarus listed? The spec assumes not.
4. Is the JSON served from cyberfuturists.com paths (assumed) or a subdomain? A subdomain needs a
   CORS header.
5. Who receives submissions: `MARKET_TRIAL_NOTIFY_EMAIL`, as for aisocnews, or a cyberfuturists.com
   address?
6. Approve the tag list in 4.5 before phase 3, when it is applied to 286 vendors.

## 15. As built (2026-11-03)

The registry runs on its own site, as Oliver intended: `cyberfuturists.aunoo.ai`, app port
10033, database `cyberfuturists`, service `cyberfuturists.aunoo.ai.service`, Market Monitor as
the only module, paid-read budget 0. "Cybersecurity Vendor Registry" is market 1 there. It was
first built on bugfixing as market 2779, then moved the same day; bugfixing keeps the code (the
registry is generic) but none of the data. The open questions in section 14 were taken at their
stated assumptions, except Q4, which the DNS answered.

**Where it runs, instead of 4.1.** All three source sites, bugfixing included, are read through
the read-only role `registry_reader` (`REGISTRY_AISOCNEWS_DSN`, `REGISTRY_AISECURITY_DSN`,
`REGISTRY_CTEM_DSN` in the registry site's `.env`). Every vendor is a new, switched-off brand on
the registry's own database, with its logo copied from its source site.

**Where the build differs from the sections above:**

- **Address (Q4).** cyberfuturists.com points to another host (13.248.243.5 and
  76.223.105.230), so nginx here cannot serve its paths. The JSON is served instead from
  `registry.cyberfuturists.com`, using the nginx site
  `/etc/nginx/sites-available/registry.cyberfuturists.com`. That site is written and tested but
  not enabled, because the name has no DNS record yet; the file says how to enable it. The paths
  there are `/directory.json`, `/tags.json`, `/investors.json`, `/logos/<slug>.png` and
  `/submit`. Every JSON response carries `Access-Control-Allow-Origin: *`.
- **Form.** The registry has its own route,
  `POST /api/market-monitor/markets/{id}/registry/submit`, instead of extra fields on
  `vendor-request`, which therefore stays exactly as aisocnews.com uses it. It accepts JSON or a
  plain form post. A form post needs no CORS preflight; nginx answers the preflight for JSON.
  `tags.json` also lists the countries and regions for the form's drop-downs.
- **Logos.** The sync copies `logo_data` from the source site, so only vendors from the old site
  are fetched, with `find_mark` from `scripts/fetch_vendor_logos.py`. It was not moved into
  `app/services`; Add from a form request leaves the logo for the next weekly run to fetch.
- **Review outcomes.** `bw_review_tasks.outcome` only allows `fixed`, `accepted`, `dismissed`
  and `superseded`. Add, attach, new and tagged record `fixed`; decline and duplicate record
  `dismissed`. The registry's own decision goes in `resolution.decision`.
- **Re-runs and hand edits.** On a listing that already has tags, the sync adds only tags mapped
  from a source category. It never re-adds keyword tags or a second company type, so a tag the
  analyst removes stays removed.
- **Lead investors.** Crunchbase lists every investor as a lead for 40 of 117 vendors with a
  funding record. Where the two lists are identical, no link is marked `lead`.
- **Analyst decisions in code.** The tags, countries and Group Unit types set by hand on the first
  import are kept in `scripts/registry_sync.py` (`ANALYST_TAGS`, `ANALYST_COUNTRIES`,
  `GROUP_UNITS`), so a rebuild reproduces them.
- **Counts.** 302 candidates became 285 companies. Binalyze and Sekoia merged with their
  aisocnews.com entries through their LinkedIn pages, which section 2.1 had counted as separate.

**First import:** 285 vendors, 805 investors (70 public, from the old site), 962 investor links,
275 logos. No collection runs, no new brand
switched on. Six old-site vendors with no keyword match were tagged by hand. Red Hot Cyber, an
Italian security community rather than a vendor, waits in the review queue.

**Not done:**

- The weekly cron entry, `/etc/cron.d/aunoo-cyberfuturists-registry`, running
  `scripts/registry_sync.py --market 1 --apply` from `/home/orochford/tenants/cyberfuturists.aunoo.ai`
  on Mondays at 05:00 as orochford.
- Publishing: `UPDATE bw_markets SET is_public = TRUE WHERE id = 1` on the `cyberfuturists`
  database. Until then every public endpoint returns 404.
- DNS for `registry.cyberfuturists.com`, then the nginx steps in the site file.
- An investor admin screen. The routes exist (`GET .../registry/admin/investors`,
  `PUT /investors/{id}`, `POST /investors/{id}/merge`); the UI does not use them yet.

