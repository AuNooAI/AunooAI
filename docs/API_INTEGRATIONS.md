# External API integrations: monolith and saas

_Surveyed 25 Oct 2026, read-only. Code: the monolith canonical tree `/home/orochford/tenants/bugfixing.aunoo.ai` (branch `fix/ingest-pipeline-spec`) and the saas canonical tree `saasmvp-app/` (branch `feature/propogationupdate1`), plus the saas prod copy `/home/orochford/tenants/saas.aunoo.ai`. Env var names were read from each running site's `.env`; no values were printed or copied here._

This document lists every outside service the two products call, every service that calls us, which sites have each key, and what limits spend. It names files so the next person can find the code. Line numbers drift; search for the function name if one is off.

## 1. Things to fix or decide, in order of risk

1. **Partly done 26 Oct: the Google OAuth secret and the hub admin password are out of the repo files** (`1c07d99d`, `954e27ae`). Both stay in git history. The OAuth client `316098467370-o7fck3g9ftkisddj5rj1ft9s2onc234b` still has to be deleted in Google Cloud (APIs & Services, Credentials). The hub password was not used for any real login.
2. **Done 26 Oct: the trial sites no longer hold the live Stripe key.** We deleted `STRIPE_SECRET_KEY` and both webhook secrets from the `.env` and every `.env.bak*` on dalet, jabra, panaya and peri, then restarted them. Their payment tables were empty, so no customer was affected, and the buy buttons now stay hidden. bugfixing and aisecurity keep the key on purpose (aisocnews.com and aisecwire.com sell calls and subscriptions).
3. **Done 26 Oct: both Stripe webhooks refuse events when their secret is unset** (`de1d8b5c`). Before, `event_from_webhook` checked signatures against an empty key, so anyone could sign a fake paid event. The same patch is on abm, aisecurity, bwtemplate and the four trial sites; bugfixing, abm and aisecurity load it at their next restart.
4. **Done 26 Oct: web search no longer depends on Google Custom Search, which closes on 1 Jan 2027.** Auspex, deep research and the MCP `google_web_search` tool try Bright Data first and Google second (`67ce069e`, `eb35e7a4`), and `paid_call_guard` refuses Google from 1 Jan 2027. aisecurity, abm, oviva, panaya, sunstar, wbm and wiley had none of the Bright Data code; on 26 Oct they got `brightdata_web.py`, the three hooks from `67ce069e`, the MCP change and `BRIGHTDATA_MCP_TOKEN`, so all 12 running sites search through Bright Data (live test from abm: 5 results). panaya also got `shared_ledger.py`, which it lacked. The Bright Data budget in `quota_policy.json` is 150 calls a day across every site (120 used on 25 Oct); raise it, and the plan, once the extra sites show their use.
5. **Partly done 26 Oct: Xpoz.** The pause lifted on 26 Oct with 124,952 extra credits; at about 8,000 a day that lasts to the 6 Nov renewal with roughly 35,000 spare, and `xpoz_pause_watch.py` now emails when credits run low or out (saas `17ef46d9`). saas `57143372` adds `XPOZ_CREDITS_PER_DAY`, a per-site daily cap that skips Xpoz like a pause does; the honeypot (12,018 credits in the week to 26 Oct, typical day 2,100, peak 3,960) gets 2,500 once `/var/tmp/aunoo_handoff_20261026.sh` is run. The hourly freshness probe costs about 315 credits a day and is unchanged.
6. **Done 26 Oct: paid calls without a collector go through the shared ledger** (`48ebb6c7`, on all 13 running monolith sites). `app/services/paid_call_guard.py` counts Firecrawl, Google Custom Search, OpenWebNinja and Opoint calls, refuses them while the key is paused or a budget in `quota_policy.json` is spent, and pauses the key on every site after a 429 (15 min) or used-up credits (6 h). Xpoz profile lookups and deep dives honour the Xpoz pause and record their credits. None of the new providers has a budget yet: set one in `quota_policy.json` once a week of counts is in.
7. **Partly done 26 Oct: AI spend per site is watched, not capped.** `scripts/ai_spend_alert.py` (`05f13efd`) alerts by email and Discord when a site's spend today passes max($5, 3 x its 14-day median). It needs `/var/tmp/aunoo_handoff_20261026.sh` to install its cron entry. It never blocks, and saas is not covered. ElevenLabs is still neither logged nor capped.
8. **An unknown model name silently becomes Sonnet 5.5** in the monolith (`app/ai_models.py:149`), the most expensive default. Calls never break, but a typo in a `*_MODEL` var raises spend without notice.
9. **Done 26 Oct: canonical saas now holds every newsletter for review, as prod does** (`867d6411`, a port of `29bb92c5`). Copying canonical to prod no longer turns auto-publish back on.
10. **Keys and data cross the network in plain HTTP.** NewsFirehose is called at `http://5.9.100.178:8000` (this host's own public IP) with its API key. `app/config/litellm_config.yaml.local`, merged into every monolith site's model router, lists models at `http://5.9.100.178:4000` and an Ollama port. Those entries have no key and nothing calls them, so they are dormant.
11. **Brand alert webhooks POST to any URL an editor types** (`app/services/brand_alert_service.py:334`). There is no allowlist and no block on internal addresses. Only signed-in editors can set it.
12. **Subscriber access keys travel in the URL** (`/?key=<token>`, `market_subscription.py:151`), so they land in nginx logs and Referer headers. The key is stored hashed and dies with the Stripe subscription.
13. **The `/mcp` endpoint has no rate limit** on either product, only its OAuth registration (30/min) and token (60/min) routes in the monolith.
14. **Done 26 Oct: Reader Pro Plus is closed to new buyers** (saas `0dfd9eb5`; prod once `/var/tmp/aunoo_handoff_20261026.sh` runs). It stays hidden at $29 for its three accounts, which are test or free ones.
15. **saas: 28 use cases still default to Sonnet 4.5,** which reaches end of life on 8 Apr 2027. Kimi K2.5, Qwen3 and gpt-oss models run with no price row, so they log a cost of zero.
16. **Backups never leave the host.** `pg_backup.sh` and `backup_tenant_configs.sh` write to local disk only.
17. **The owner's personal Gmail is the hard-coded default contact** (`OFFICIAL_SOURCES_CONTACT_EMAIL`, `bw_official_sources.py:54`) sent to SEC, Crossref and OpenAlex in the User-Agent.

## 2. Monolith: AI and model services

**Every cloud model call goes to AWS Bedrock.** The model names in code and env vars still say `gpt-4o`, `gpt-5-mini` and so on, but the per-site alias file `app/config/litellm_config.yaml` maps all of them to Bedrock. LiteLLM runs as a library inside the app; there is no proxy.

| Service | Used for | Code | Env vars | Spend tracking | Status |
|---|---|---|---|---|---|
| AWS Bedrock: Claude Sonnet 5.5, Opus 5, Haiku 4.5; Kimi K2.5, K3; Nova Lite, Pro | All AI writing and judging: article analysis, Auspex, briefings, market reviews, Brand Watcher, relevance, forecasts, Wiley, title translation | `app/ai_models.py`, `app/config/litellm_config.yaml`, `app/model_tiers.py` | `AWS_BEDROCK_API_KEY`, `AWS_REGION_NAME`; about 40 `*_MODEL` per feature; `MODEL_TIER_FAST/STANDARD/PREMIUM`; `LLM_MAX_CONCURRENCY` (16) | Every call logged to `llm_usage_log` with cost (`app/services/llm_usage_logger.py`) | Active, all 16 running sites |
| TypeSafe Jev (`api.typesafe.ai/v1/systemone`) | Typed yes/no judgments: relevance, brand decisions, social evaluation, market post review, forecast assessment, Wiley extraction, MCP `typed_judgment`; plus shadow comparisons | `app/services/typesafe_client.py`, 26 callers | `TYPESAFE_API_KEY`, `TYPESAFE_MODEL` (jev-1.13.0), `TYPESAFE_DECIDE_*` (live), `TYPESAFE_SHADOW_*` (shadow, with `_MAX`/`_RATE` caps) | Logged to `llm_usage_log` | Active on 12 sites |
| DeBERTa encoder, `127.0.0.1:8001` | Article embeddings for semantic search (768 dimensions) | `app/vector_store_pgvector.py:37` | `DEBERTA_ENCODER_URL` | Local, not logged | Active; one service shared by every site and saas |
| ElevenLabs | Podcast voices | `app/main.py:89`, `app/routes/podcast_routes.py` | `ELEVENLABS_API_KEY` | None | Key on 16 sites; no cap |
| saas Skills API and saas MCP | Trust-signal tools in the monolith MCP; Brand Watcher signals | `app/mcp_access/trust_tools.py:91`, `app/services/bw_signals_service.py:100` | `SAAS_SKILLS_URL` (`http://127.0.0.1:10017`, saas prod), `SAAS_SKILLS_KEY`, `AUNOO_SAAS_MCP_URL` (`https://saas.aunoo.ai`), `AUNOO_SAAS_MCP_KEY` | Billed on the saas side | Configured; saas prod answers on both; tool calls not tested end to end |
| Local vLLM, `127.0.0.1:8765` (Phi-3 mini) | Old summarisation and local classifiers | `summarization_service.py`, `category_service.py` and others | `VLLM_BASE_URL` | Logged at zero cost | Mostly dead. Six callers ask for Qwen2.5-3B, which the server does not serve. The service runs from a user's home venv |
| In-process models (no network) | Reranker (`BAAI/bge-reranker-base`), relevance classifiers, AI-tells detector | `app/retrieval/reranker.py`, `hybrid_relevance_service.py` | `RERANK_ENABLED`, `RERANK_MODEL`, `RELEVANCE_USE_CE_TIER` | None | Active |

**Fallbacks.** If a Bedrock model fails, the router tries the next one in the yaml list (Sonnet → Haiku → Nova Pro; mini → Kimi → Nova Lite). A circuit breaker opens after 5 failures for 5 minutes and walks the same list (`app/utils/circuit_breaker.py`). All fallbacks stay on Bedrock.

**Present but unused:** `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` and `GEMINI_API_KEY` are set on most sites but nothing routes to them. Gemini, Mistral, Cohere, Azure, Groq and Perplexity exist only as key names. The `gemma3:4b` Ollama alias has no `OLLAMA_BASE_URL`. Dia text-to-speech (`app/services/dia_client.py`) points at port 8000, where nothing listens. `import openai` in `vector_store_pgvector.py` is unused. The header comment of `litellm_config.yaml` describes the old mapping (Haiku and Sonnet 4.5).

## 3. Monolith: data sources

### News

| Source | Feeds | Code | Env vars | Guard | Status |
|---|---|---|---|---|---|
| NewsFirehose (our own service on this host) | Topic ingest, top priority in dedup | `app/collectors/newsfirehose_collector.py` | `PROVIDER_NEWSFIREHOSE_API_KEY`, `NEWSFIREHOSE_BASE_URL` | None; health check every 30 min by `/home/orochford/bin/collector_health_check.sh` | 13 sites; plain HTTP |
| TheNewsAPI | Topic ingest; last web-search fallback | `thenewsapi_collector.py`, `search_router.py:321` | `PROVIDER_THENEWSAPI_KEY`, `THENEWSAPI_KEY` | Shared ledger, count only | 13 sites; this week 7,987 calls, 3,913 refused by the provider |
| NewsData.io | Topic ingest | `newsdata_collector.py` | `PROVIDER_NEWSDATA_API_KEY`, `NEWSDATA_API_KEY` | Ledger, 200 a day | 10 sites |
| NewsAPI | Topic ingest | `newsapi_collector.py` | `PROVIDER_NEWSAPI_KEY` | Ledger, 100 per 24 h | wbm, wiley, wileytest; idle since 7 Oct |
| Opoint | Topic ingest | `opoint_collector.py` | `PROVIDER_OPOINT_API_KEY` | None | wbm, wiley, wileytest |
| RSS and Atom (any feed, including Google News RSS URLs) | Topic ingest, vendor feeds | `rss_collector.py`, `app/tasks/rss_feed_monitor.py` | `RSS_*` tuning; feeds in `rss_feeds` | Per-host limit where set | Active |
| Wayback Machine CDX | Checks whether a feed re-stamps old items as new | `rss_collector.py:61` | `RSS_RESTAMP_CHECK` | None | Active; uses `http://` |

### Research and official sources

| Source | Feeds | Code | Key | Status |
|---|---|---|---|---|
| arXiv | Topic ingest | `arxiv_collector.py` | none | Active; spaces calls 3 s apart |
| Semantic Scholar | Topic ingest; Brand Watcher venue counts | `semantic_scholar_collector.py`, `brand_watcher_routes.py:1312` | `SEMANTIC_SCHOLAR_API_KEY` (set nowhere) | Mostly refused: 201 "quota" answers against 33 "ok" since 11 Oct |
| Crossref, OpenAlex, SEC EDGAR | Brand Watcher official sources, daily per opted-in brand | `app/services/bw_official_sources.py` | none | Active |
| CourtListener | Same | same | `COURTLISTENER_API_TOKEN` (set nowhere) | Runs anonymously |
| regulations.gov | Same | same | `REGULATIONS_GOV_API_KEY` (set nowhere) | Never runs |
| Wikidata | Brand identity checks | `app/services/wikidata_client.py` | none | Active; 5 requests a second |

### Social

| Source | Feeds | Code | Env vars | Guard | Status |
|---|---|---|---|---|---|
| Xpoz (X, Reddit, Instagram, TikTok) | Keyword groups, Brand Watcher social, engagement refresh, Market voice profiles and followed accounts | `app/collectors/xpoz_collector.py`, `social_profile_service.py` | `XPOZ_API_KEY`, `XPOZ_PLATFORMS`, `XPOZ_*_CREDITS_PER_DAY`, `XPOZ_TERM_MATCH` | Shared ledger pause; credit file `_shared/xpoz_credits.sqlite` refuses only Instagram and TikTok over their daily allowance | 14 sites; paused until 1 Nov |
| Bluesky (signed in, and the public AppView) | Topic ingest, Brand Watcher, Market accounts, source checks | `bluesky_collector.py`, `social_engagement_refresh.py` | `PROVIDER_BLUESKY_USERNAME/PASSWORD` | Page budget only | 12 sites |
| Reddit (free RSS) | Topic ingest | `reddit_collector.py` | `REDDIT_USER_AGENT` | 10 a minute per host | Active |
| Telegram (public channel preview) | Topic ingest | `telegram_collector.py` | `TELEGRAM_CHANNELS` | None | bugfixing, panaya |

### Web access and company data

| Source | Feeds | Code | Env vars | Guard | Status |
|---|---|---|---|---|---|
| Bright Data MCP (`search_engine`, `scrape_as_markdown` only) | Auspex web search, deep research, Wiley evidence, source checks | `app/services/brightdata_web.py` | `BRIGHTDATA_MCP_TOKEN`, `BRIGHTDATA_WEB_DAILY_CALLS` (150) | Ledger, 150 a day for the whole host | bugfixing, dalet, jabra, peri, wileytest; this week 412 used, 424 refused |
| Bright Data datasets | LinkedIn company profiles (weekly), posts (12 h), jobs (twice weekly), Crunchbase (weekly), Google Play and App Store reviews (7 days) | `brightdata_linkedin.py`, `bw_app_reviews.py` | `BRIGHTDATA_API_KEY`, `BRIGHTDATA_LINKEDIN_ENABLED`, `BRIGHTDATA_LINKEDIN_WEBHOOK_SECRET`, `BRIGHTDATA_*_DATASET_ID` | `MARKET_MONTHLY_BUDGET_USD` per site; `BW_APP_REVIEWS_MONTHLY_RECORDS` (4,000) | 10 sites |
| Firecrawl | Fallback fetch for blocked pages; Auspex URL lookups | `firecrawl_fetch.py`, `research.py` | `FIRECRAWL_API_KEY`, `PROVIDER_FIRECRAWL_KEY` | Only source checks count it | 14 sites |
| Google Custom Search | Auspex and search-router fallback; MCP `google_web_search` | `external_data/google_search.py`, `auspex_tools.py:613` | `GOOGLE_API_KEY`, `GOOGLE_CSE_ID` | None | 12 sites; **closes 1 Jan 2027** |
| OpenWebNinja (Glassdoor) | Brand Watcher and Market employer ratings | `bw_official_sources.py:365` | `OPENWEBNINJA_API_KEY` | None | 12 sites |
| Job boards: Greenhouse, Ashby, Lever, Workable, SmartRecruiters, Teamtailor, Recruitee, Workday, Oracle, Eightfold and others | Market open-roles counts | `app/collectors/ats_collector.py`, `careers_count.py` | none | None needed | Active |
| Direct page fetch with trafilatura | Source checks, Wiley source capture, vendor web snapshots | `app/sourcecheck/fetchers.py`, `wiley_source_capture.py`, `vendor_web_collector.py` | none | 0.3 s between requests to one host | Active |

## 4. Monolith: email, payments, login, alerts

| Service | Direction | Used for | Code | Env vars | Status |
|---|---|---|---|---|---|
| Resend | Out | All app email: signal and brand alerts, digests, inquiries, subscriber credentials, Wiley delivery; host health emails | `app/services/email_service.py:341` | `RESEND_API_KEY`, `RESEND_FROM_EMAIL` | Active, every site. SMTP fallback is coded but configured nowhere |
| Stripe Checkout | Out | Paid analyst calls and MCP/dataset subscriptions on the market sites | `market_inquiry.py`, `market_subscription.py` | `STRIPE_SECRET_KEY`, `STRIPE_PRICE_INQUIRY_30/60`, `STRIPE_PRICE_SUB_MCP`, `STRIPE_PRICE_SUB_DATASET` | bugfixing, aisecurity, plus trial clones dalet, jabra, panaya, peri. One Stripe account shared with saas; each app ignores the other's events by `metadata.app` |
| Stripe webhooks | In | Payment confirmation | `market_inquiry_routes.py:241`, `market_subscription_routes.py:248` | `STRIPE_WEBHOOK_SECRET`, `STRIPE_SUB_WEBHOOK_SECRET` | Signature checked; see risk 3 |
| OAuth login: Google, GitHub, Microsoft | Out | Sign-in | `app/security/oauth.py` | `GOOGLE/GITHUB/MICROSOFT_CLIENT_ID/_SECRET` | Coded, configured on no site |
| Generic alert webhook | Out | Brand Watcher alerts to a Slack-style URL | `brand_alert_service.py:334` | per brand in `bw_alert_config` | Active where set; unsigned |
| Discord | Out | Host health alerts | `/home/orochford/bin/discord_notify.sh`, Alertmanager | webhook URL in `/opt/monitoring/secrets/` | Active |
| Google Fonts | Out (readers' browsers) | Public market pages | `market_report_html.py:49` | none | Active; readers' browsers contact Google |

Monitoring (Prometheus, Grafana, Loki, Alertmanager in `/opt/monitoring`) runs on the host and only scrapes localhost. The app has no Sentry, analytics, CAPTCHA, cloud storage or CRM integration.

## 5. Monolith: services that call us

| Endpoint | Caller | Code | Protection |
|---|---|---|---|
| `/mcp` and its OAuth server (`/.well-known/*`, `/oauth/register`, `/authorize`, `/token`) | Claude, ChatGPT and other MCP clients | `app/mcp_access/` | Bearer token: OAuth access token or hashed API key. Rate limits on register and token only |
| `/webhooks/brightdata/linkedin` | Bright Data | `market_monitor_routes.py:3885` | Shared secret, constant-time compare, refuses all when unset |
| `/markets/{id}/inquiry/webhook`, `/subscribe/webhook` | Stripe | see section 4 | Stripe signature |
| `/markets/{id}/feed.xml`, `/feed.json` | Feed readers | `market_monitor_routes.py:1245` | Public market, session, or signed link; 200 items |
| `/markets/{id}/beacon` | Readers' browsers (reader counter) | `market_audience_routes.py:25` | No raw IP stored; daily salted hash; bot filter |
| `robots.txt`, `llms.txt` | Crawlers | nginx, `deploy/public-sites/` | Static |

## 6. saas

saas uses the same LiteLLM approach but picks models from the `ai_model_configs` table per use case, not from a yaml file. Prod spent about $540 on Bedrock in the 7 days to 25 Oct.

### AI and models

| Service | Used for | Code | Status |
|---|---|---|---|
| AWS Bedrock: Sonnet 4.5 (28 use cases), Haiku 4.5 (14), Opus 4.6 (newsletter fact check), Nova, GLM-4.7-flash, Llama 3.3 70B; fallback Mistral Large 3 | Everything | `app/ai/llm.py` | Active. 7-day cost: Sonnet $170, Haiku $161, Opus $88, Llama $84, GLM $19, Nova $16 |
| TypeSafe Jev | Relevance shadow (capped at $5 a day), honeypot judging | `app/ai/typesafe_client.py`, `app/relevance/providers/jev.py` | Active, about $4.20 in 7 days. 2,956 calls failed with "out of credits" this week; fine since 10:36 on 25 Oct |
| DeBERTa `:8001`, E5 `:8002`, RoBERTa sentiment and toxicity `:8013` | Embeddings, retrieval, social signals | `ml/` | Active (saas-e5-encoder, saas-classifier units) |
| OpenAI, Anthropic direct, Ollama, vLLM | none | none | Unused in the main app. The labeler and benchmark sub-apps use OpenAI |

### Data sources

| Source | Code | Status |
|---|---|---|
| NewsFirehose | `scripts/import_firehose_corpus.py`, timers `saas-firehose-import` (hourly) and `saas-firehose-check` (daily, emails on lag) | Main news feed; plain HTTP |
| RSS, WebSub, Google News RSS, JSON Feed | `app/collectors/rss.py`, `app/services/websub.py` | Active |
| SEC EDGAR, Crossref, OpenAlex, CourtListener, arXiv, Semantic Scholar, Wikidata, Wikipedia | `app/collectors/factory.py`, `app/tasks/` | Active, anonymous. regulations.gov off (no key) |
| Bluesky, Xpoz, Reddit RSS, ThinkPol (Reddit archive) | `app/collectors/` | Active; Xpoz paused host-wide |
| Newly registered domains list (GitHub raw) | `app/domain_intel/nrd_feed.py` | Active |
| Article validation: Tavily, Google Fact Check, Firecrawl, Bright Data Web Unlocker | `app/services/article_validation/adapters/` | Keys stored encrypted in `platform_validator_keys`. **The encryption key derives from `JWT_SECRET`: rotating it destroys every stored key.** Firecrawl last used 23 Sep; ClaimBuster and FullFact coded, no key |
| Bright Data LinkedIn, Google Custom Search, NewsAPI | — | Off in saas (Market Monitor disabled; keys unset) |

### Email, payments, login, publishing

| Service | Code | Status |
|---|---|---|
| Resend | `app/services/email_service.py` | Active |
| Stripe: 8 plans, about 30 prices including add-ons and metered MCP calls | `app/billing/` | Wired, signature-checked webhook; no paying tenant yet; `STRIPE_PRICE_AGENT_ANNUAL` unset |
| OAuth: Google, GitHub; Bluesky atproto OAuth for the mirror page | `app/auth/` | Active. Microsoft coded, unset |
| WordPress (news.aunoo.ai) | `app/services/wordpress_publisher.py` | Publishes a daily post with no draft step |
| Slack and Discord webhooks set by customers | `app/agents/slack.py`, `discord.py` | Active per tenant |
| Honeypot Bluesky account | `honeypot-app/` | Can post; needs an approved draft |

### Services that call saas

`/mcp` and `/mcp/{pack}` (14 packs, 37 tools, metered to Stripe above the plan allowance); a full OAuth server (74 registered clients, device flow included); REST at `/api/v1` with customer API keys (24 active); public feeds and the mirror (`MIRROR_DAILY_CAP=2000`); webhooks from Stripe and WebSub hubs.

### Prod vs canonical

The provider code is the same in both trees. Prod is ahead on four files (risk 9). Canonical has `app/sourcecheck/`, untracked and not deployed, yet prod's ledger shows 726 source-check Jev calls on 25 Oct with no tenant, most likely a hand run with the prod `.env`.

## 7. Code and services the two products share

- `app/sourcecheck/` (byte-identical), `app/services/shared_ledger.py`, `app/services/provider_quota.py`, and three collector helpers.
- The host-wide quota ledger `/home/orochford/tenants/_shared/collector_ledger.sqlite` and the Xpoz credit file beside it. A key that hits its limit on one site pauses it for all.
- The DeBERTa encoder on :8001.
- The Xpoz pause watcher, run by root's cron from `saasmvp-app/scripts/xpoz_pause_watch.py` every 10 minutes.
- One Stripe account, split by `metadata.app`.

## 8. How spend and quotas are limited

| Guard | Where | Covers |
|---|---|---|
| Shared ledger, per provider and key, host-wide | `app/services/shared_ledger.py`, policy in `_shared/quota_policy.json` | NewsAPI 100/24 h, NewsData 200/day, Semantic Scholar 100 per 5 min, Bright Data MCP 150/day, Reddit 10/min; counts TheNewsAPI, Xpoz, Firecrawl. A 429 or "out of credits" pauses the key everywhere |
| Xpoz credit file | `app/services/xpoz_budget.py` | Refuses Instagram and TikTok over their daily allowance; records X and Reddit |
| Market Monitor monthly cap | `MARKET_MONTHLY_BUDGET_USD`, `app/tasks/market_monitor.py:300` | Bright Data dataset records, priced at $1.50 per 1,000; per site |
| App reviews | `BW_APP_REVIEWS_MONTHLY_RECORDS` | 4,000 records a month per site |
| Wiley runs | `WILEY_RUN_BUDGET_USD`, `wiley_run_budget.py` | Kills a run that passes its cap |
| Brand judge | `BRAND_JUDGE_MAX_CALLS_PER_HOUR` | 600 an hour |
| saas Jev relevance | `TYPESAFE_RELEVANCE_DAILY_USD` | $5 a day |

## 9. Which running site has which key

✓ = key set in that site's `.env`. Sites not listed (abbott, bwtemplate, community, helpnet, ibaset, interroll, opendemo, pbm, pearson, sage, spiros, testbed, vc) are stopped; their `.env` is encrypted.

| Site | Bedrock | Jev | Resend | Stripe | Xpoz | Bluesky | Bright Data datasets | Bright Data MCP | Firecrawl | Google CSE | NewsFirehose | TheNewsAPI | NewsData | NewsAPI / Opoint | OpenWebNinja | ElevenLabs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bugfixing | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | | ✓ | ✓ |
| aisecurity | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | | ✓ | ✓ | ✓ | ✓ | ✓ | | ✓ | ✓ |
| abm | ✓ | ✓ | ✓ | | ✓ | ✓ | ✓ | | ✓ | ✓ | ✓ | ✓ | | | ✓ | ✓ |
| dalet | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | | ✓ | ✓ |
| jabra | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | | ✓ | ✓ |
| oviva | ✓ | ✓ | ✓ | | ✓ | ✓ | ✓ | | ✓ | ✓ | ✓ | ✓ | ✓ | | ✓ | ✓ |
| panaya | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | | ✓ | ✓ | ✓ | ✓ | | | ✓ | ✓ |
| peri | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | | ✓ | ✓ |
| sunstar | ✓ | ✓ | ✓ | | ✓ | ✓ | ✓ | | ✓ | ✓ | ✓ | ✓ | ✓ | | ✓ | ✓ |
| wbm | ✓ | | ✓ | | ✓ | ✓ | | | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| wiley | ✓ | ✓ | ✓ | | | | | | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | | ✓ |
| wileytest | ✓ | ✓ | ✓ | | ✓ | ✓ | | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| skunkworkx | | | ✓ | | | | | | ✓ | | | ✓ | | | | |
| saas (prod) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ (validation only) | | | | ✓ | | | | | |

skunkworkx also has `MISTRAL_API_KEY` and `OPENAI_API_KEY` and no Bedrock key. saas also has `THINKPOL_API_KEY`, Google and GitHub OAuth, and WordPress credentials.

## 10. Leftovers worth deleting

- `.bak-*` copies of collectors in `app/collectors/` and `.bak-discord-*` scripts in `/home/orochford/bin/`.
- `app/services/external_data/semantic_scholar.py` (no callers), `ontology_aware_classifier.py` and `explanation_service.py` (imported nowhere).
- Root's crontab runs saasmvp's `daily_import.py` at 05:00. saasmvp was shut down on 15 Oct but has been running again since 23 Oct (port 10016, from `saasmvp-app/`), so check whether both are still wanted.
