/**
 * Market Monitor API Service
 *
 * A market is a tracked vendor portfolio built on Brand Watcher brands. The
 * endpoints mirror app/routes/market_monitor_routes.py one for one.
 */

const BASE = '/api/market-monitor';

// ============================================================================
// Types
// ============================================================================

// ---------------------------------------------------------------------------
// The metric contract
// ---------------------------------------------------------------------------

/** What a figure's state actually is. Only `observed_zero` licenses printing a
 *  zero: it means a collector ran, completed across the stated population, and
 *  found nothing. The four states in `UNMEASURED_STATES` mean the number is not
 *  a measurement and must not be rendered as one. */
export type DataState =
  | 'observed_zero' | 'healthy' | 'not_configured' | 'never_collected'
  | 'collecting' | 'partial' | 'stale' | 'failed';

/** States where there is no defensible value to show. Mirrors
 *  market_metrics.UNMEASURED on the server; the server's copy is
 *  authoritative and `MetricMeta.measured` already carries the verdict, so
 *  prefer that over re-deriving it here. */
export const UNMEASURED_STATES: DataState[] = [
  'not_configured', 'never_collected', 'collecting', 'failed',
];

export interface MetricSource {
  provider: string;
  dataset: string;
  platform: string;
  ownership: string;
  status: DataState;
  last_success_at: string | null;
  expected_interval_seconds: number;
  records_observed: number | null;
  truncated: boolean;
}

/** Collection completeness — how much of the market we successfully measured.
 *  Deliberately not called "coverage" on its own: that word was doing double
 *  duty for this and for content volume, which is why a percentage alone is
 *  never enough. Numerator and denominator both travel. */
export interface MetricCoverage {
  registry_total: number;
  eligible: number;
  attempted: number;
  successful: number;
  pct_of_eligible: number | null;
  label: string;
}

export interface MetricFreshness {
  last_success_at: string | null;
  expected_interval_seconds: number;
  stale_after: string | null;
  is_stale: boolean;
}

/** Travels with every figure. Feeds the "What this means" control, so a reader
 *  can always get to the definition, the period, the provider and the
 *  limitations without leaving the page. */
export interface MetricMeta {
  metric_id: string;
  label: string;
  definition: string;
  numerator: string;
  denominator: string | null;
  window: { days?: number | null; start?: string; end?: string } | null;
  as_of: string;
  data_state: DataState;
  data_state_label: string;
  /** False when the figure is not a measurement. Render the state, not a 0. */
  measured: boolean;
  state_detail: string | null;
  sources: MetricSource[];
  coverage: MetricCoverage | null;
  freshness: MetricFreshness | null;
  limitations: string[];
}

export interface SourceLegendRow {
  key: string;
  content: string;
  platform: string;
  provider: string;
  ownership: string;
  dataset: string;
}

export interface Market {
  id: number;
  name: string;
  slug: string;
  question: string | null;
  description: string | null;
  enabled: boolean;
  is_public: boolean;
  vendors: number;
  collecting: number;
  public_vendors: number;
  created_at: string | null;
  updated_at: string | null;
  counts?: MarketCounts;
  open_review_tasks?: number;
  /** What the tracked vendor cohort actually covers. The investor report
   *  states this verbatim when set, and says plainly that scope was never
   *  defined when it isn't — never infers it from who's in the registry. */
  market_scope_description?: string | null;
  inclusion_criteria?: string | null;
  exclusion_criteria?: string | null;
}

export interface MarketCounts {
  vendors: number;
  excluded: number;
  collecting: number;
  public_vendors: number;
}

export interface VendorIdentifier {
  kind: string;
  value: string | null;
  normalized: string;
}

export interface VendorBaseline {
  source_row?: number;
  hq_country?: string | null;
  founded_year?: number | null;
  taxonomy?: { category?: string | null; sub_category?: string | null };
  /** The three funding states are distinct. A null amount under "Undisclosed"
   * means the raise was never disclosed — not that it was zero. */
  funding_baseline?: {
    status?: string | null;
    total_musd?: number | null;
    notes?: string | null;
  };
  metrics?: {
    employee_count?: number | null;
    employee_growth_ytd?: number | null;
  };
  analyst_note?: string | null;
  warnings?: string[];
}

export interface Vendor {
  brand_id: number;
  slug: string;
  display_name: string;
  role: 'vendor' | 'watch' | 'excluded';
  sort_order: number;
  is_public: boolean;
  collection_enabled: boolean;
  /** Whether this vendor is also a Brand Watcher brand in its own right. */
  brand_monitoring_enabled: boolean;
  review_status: string;
  enabled: boolean;
  baseline: VendorBaseline;
  identifiers: VendorIdentifier[] | null;
  /** Brand colour (#rrggbb, bw_brands.color); null when none is set. */
  color?: string | null;
}

export interface FacetValue { value: string; n: number }

export interface Facets {
  funding_status: FacetValue[];
  countries: FacetValue[];
  categories: FacetValue[];
  sub_categories: FacetValue[];
  roles: FacetValue[];
  totals: { total: number; collecting: number; public: number };
}

/** Every field optional; supplied fields are ANDed, values within one ORed.
 * An empty filter is refused by the server rather than read as "all". */
export interface VendorFilter {
  funding_status?: string[];
  countries?: string[];
  categories?: string[];
  sub_categories?: string[];
  roles?: string[];
  min_headcount?: number;
  max_headcount?: number;
  min_founded_year?: number;
  max_founded_year?: number;
  min_funding_musd?: number;
  has_linkedin?: boolean;
  brand_ids?: number[];
}

export interface CollectionToggleResult {
  field?: VendorSwitch;
  keywords_rewritten?: number;
  dry_run: boolean;
  enabled: boolean;
  matched: number;
  would_change?: number;
  changed?: number;
  vendors: { brand_id: number; name: string; currently?: boolean }[];
}

export interface ReviewTask {
  /** The baseline key this task is about, when it is about one. Null means the
   *  task can be accepted or dismissed but not corrected from the queue. */
  target_field: string | null;
  /** fixed | accepted | dismissed | superseded — set once resolved. */
  outcome: string | null;
  /** What the registry currently holds for target_field. */
  current_value: string | null;
  auto_closed_at: string | null;
  id: number;
  brand_id: number | null;
  vendor: string | null;
  kind: string;
  severity: 'low' | 'medium' | 'high';
  status: 'open' | 'in_progress' | 'resolved' | 'dismissed';
  field: string | null;
  message: string;
  source_ref: Record<string, unknown>;
  created_at: string | null;
  resolved_at: string | null;
}

export interface SourceHealthRow {
  source: string;
  provider: string;
  runs: number;
  failed: number;
  succeeded: number;
  in_flight: number;
  last_success: string | null;
  last_attempt: string | null;
  records_new: number | null;
  records_received: number | null;
  /** Only set when the most recent run is the one that failed. */
  last_error: string | null;
  stale_hours: number | null;
  /** State of the most recent run, not a tally over the window. */
  state: 'healthy' | 'failing' | 'in_flight' | 'unknown';
  healthy: boolean;
  found_nothing: boolean;
}

export interface SourceHealth {
  market_id: number;
  sources: SourceHealthRow[];
  coverage: { collecting: number; without_linkedin: number };
  providers: {
    brightdata_linkedin_enabled: boolean;
    webhook_secret_set: boolean;
  };
}

export interface CollectionRun {
  id: number;
  brand_id: number | null;
  vendor: string | null;
  source: string;
  provider: string;
  job_id: string | null;
  status: string;
  records_received: number;
  records_new: number;
  records_skipped: number;
  started_at: string | null;
  completed_at: string | null;
  latency_ms: number | null;
  error: string | null;
}

export interface ImportReport {
  batch_id: string;
  ok: boolean;
  errors: string[];
  counts: {
    rows: number;
    active: number;
    excluded: number;
    websites: number;
    linkedin: number;
    aliases: number;
    review_tasks: number;
    review_tasks_by_severity: Record<string, number>;
    provenance_records: number;
    provenance_unmatched: number;
  };
  vendors: {
    row: number;
    display_name: string;
    slug: string;
    role: string;
    aliases: string[];
    former_names: string[];
    domain: string | null;
    linkedin_url: string | null;
    hq_country: string | null;
    founded_year: number | null;
    headcount: number | null;
    funding_status: string | null;
    total_funding_musd: number | null;
    warnings: string[];
  }[];
  review_tasks: {
    kind: string;
    severity: string;
    field: string | null;
    vendor: string | null;
    message: string;
  }[];
}

// ============================================================================
// Calls
// ============================================================================

async function jsonOrThrow(res: Response, what: string) {
  if (!res.ok) {
    let detail = `${res.status}`;
    try {
      const body = await res.json();
      if (typeof body?.detail === 'string') detail = body.detail;
    } catch { /* keep the status */ }
    throw new Error(`${what}: ${detail}`);
  }
  return res.json();
}

export async function getMarkets(): Promise<Market[]> {
  return jsonOrThrow(await fetch(`${BASE}/markets`, { credentials: 'include' }),
    'Failed to load markets');
}

export async function getMarket(id: number): Promise<Market> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${id}`, { credentials: 'include' }),
    'Failed to load market');
}

export async function createMarket(body: {
  name: string; question?: string; description?: string;
}): Promise<Market> {
  return jsonOrThrow(await fetch(`${BASE}/markets`, {
    method: 'POST', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }), 'Failed to create market');
}

export async function updateMarket(id: number, body: {
  name?: string; question?: string; description?: string;
  market_scope_description?: string; inclusion_criteria?: string;
  exclusion_criteria?: string; enabled?: boolean; is_public?: boolean;
}): Promise<Market> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${id}`, {
    method: 'PUT', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }), 'Failed to update market');
}

export async function getVendors(
  marketId: number,
  opts: { role?: string; collectingOnly?: boolean } = {},
): Promise<Vendor[]> {
  const params = new URLSearchParams();
  if (opts.role) params.set('role', opts.role);
  if (opts.collectingOnly) params.set('collecting_only', 'true');
  const qs = params.toString();
  return jsonOrThrow(await fetch(
    `${BASE}/markets/${marketId}/vendors${qs ? `?${qs}` : ''}`,
    { credentials: 'include' }), 'Failed to load vendors');
}

export async function getFacets(marketId: number): Promise<Facets> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/vendors/facets`,
    { credentials: 'include' }), 'Failed to load facets');
}

/** Defaults to a dry run on the server too — pass dryRun false deliberately. */
/** Which switch to throw. `collection` is whether we spend on watching a
 *  vendor; `brand_monitoring` is whether it appears in Brand Watcher as a
 *  brand in its own right. They are independent. */
export type VendorSwitch = 'collection' | 'brand_monitoring';

/** Every vendor in scope. The API refuses an empty filter on purpose — an
 *  empty rule must not silently mean "all" — so "all" is stated as the two
 *  in-scope roles, which leaves anything marked excluded alone. */
export const ALL_IN_SCOPE: VendorFilter = { roles: ['vendor', 'watch'] };

/** Add one competitor to the registry by name — a company that shows up in
 *  the market's own coverage without being tracked, the way Intezer did,
 *  needs this rather than a full workbook re-import. */
export async function addVendor(
  marketId: number, displayName: string, website?: string,
): Promise<{ brand_id: number; display_name: string; created_brand: boolean }> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/vendors`, {
    method: 'POST', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ display_name: displayName, website: website || undefined }),
  }), 'Failed to add vendor');
}

export async function setVendorCollection(
  marketId: number, enabled: boolean, filter: VendorFilter, dryRun = true,
  field: VendorSwitch = 'collection',
): Promise<CollectionToggleResult> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/vendors/collection`, {
    method: 'POST', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled, filter, dry_run: dryRun, field }),
  }), 'Failed to change collection');
}

export async function setVendorVisibility(
  marketId: number, brandIds: number[], isPublic: boolean,
): Promise<{ updated: number }> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/vendors/visibility`, {
    method: 'PUT', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ brand_ids: brandIds, is_public: isPublic }),
  }), 'Failed to change visibility');
}

export async function getReviewTasks(
  marketId: number, opts: { status?: string; severity?: string } = {},
): Promise<ReviewTask[]> {
  const params = new URLSearchParams();
  if (opts.status) params.set('status', opts.status);
  if (opts.severity) params.set('severity', opts.severity);
  const qs = params.toString();
  return jsonOrThrow(await fetch(
    `${BASE}/markets/${marketId}/review-tasks${qs ? `?${qs}` : ''}`,
    { credentials: 'include' }), 'Failed to load review tasks');
}

export async function updateReviewTask(
  marketId: number, taskId: number, status: ReviewTask['status'],
): Promise<void> {
  await jsonOrThrow(await fetch(
    `${BASE}/markets/${marketId}/review-tasks/${taskId}`, {
      method: 'PUT', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status, resolution: {} }),
    }), 'Failed to update review task');
}

export async function getSourceHealth(marketId: number): Promise<SourceHealth> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/source-health`,
    { credentials: 'include' }), 'Failed to load source health');
}

export async function getRuns(marketId: number, limit = 50): Promise<CollectionRun[]> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/runs?limit=${limit}`,
    { credentials: 'include' }), 'Failed to load runs');
}

export async function startRun(marketId: number, source: string, brandId?: number):
  Promise<{ run_id: number; status: string; source: string }> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/runs`, {
    method: 'POST', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ source, brand_id: brandId ?? null }),
  }), 'Failed to queue run');
}

/** PitchBook and ZoomInfo URLs have no auto-discovery — their id is opaque
 *  and cannot be guessed from a company name — so this is the only way one
 *  gets on file. Supersedes any existing identifier of the same kind rather
 *  than overwriting it. */
export async function setVendorIdentifier(
  marketId: number, brandId: number, kind: 'pitchbook_url' | 'zoominfo_url',
  value: string,
): Promise<{ ok: boolean; kind: string; value: string }> {
  return jsonOrThrow(await fetch(
    `${BASE}/markets/${marketId}/vendors/${brandId}/identifier`, {
      method: 'PUT', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind, value }),
    }), 'Failed to save identifier');
}

export async function validateImport(file: File): Promise<ImportReport> {
  const form = new FormData();
  form.append('file', file);
  return jsonOrThrow(await fetch(`${BASE}/markets/import/validate`, {
    method: 'POST', credentials: 'include', body: form,
  }), 'Validation failed');
}

export async function commitImport(
  marketId: number, file: File, batchId: string,
): Promise<Record<string, unknown>> {
  const form = new FormData();
  form.append('file', file);
  form.append('market_id', String(marketId));
  form.append('batch_id', batchId);
  return jsonOrThrow(await fetch(`${BASE}/markets/import/commit`, {
    method: 'POST', credentials: 'include', body: form,
  }), 'Import failed');
}

export interface CollectionPlan {
  /** The market's own search language — what the category is called. */
  market_terms: string[];
  /** Terms past the 30-character cap, and what they will really be searched
   * as. A term that quietly broadens is worse than one refused. */
  truncated?: { term: string; searched_as: string }[];
  /** Vendor names, per the vendor_names mode. */
  vendor_keywords: string[];
  vendor_names: 'none' | 'funded' | 'all';
  funded_vendors?: number;
  error?: string;
  keywords: string[];
  /** Names too short or too ordinary to search alone; a qualifier was added
   * so the collector demands both words. */
  qualified: string[];
  skipped: string[];
  vendors: number;
  qualifier: string;
  group_name: string;
  topic_name: string;
  dry_run?: boolean;
  group_id?: number;
  group_created?: boolean;
  topic_created?: boolean;
  keywords_written?: number;
  existing?: {
    group_id: number; group_name: string; topic_name: string;
    keywords: number; qualifier: string;
  } | null;
}

export async function getCollectionPlan(
  marketId: number, vendorNames: 'none' | 'funded' | 'all' = 'funded',
  qualifier = 'security',
): Promise<CollectionPlan> {
  const params = new URLSearchParams({ qualifier, vendor_names: vendorNames });
  return jsonOrThrow(await fetch(
    `${BASE}/markets/${marketId}/collection-plan?${params}`,
    { credentials: 'include' }), 'Failed to load collection plan');
}

export async function setCollectionTerms(
  marketId: number, terms: string[],
): Promise<{ terms: string[]; truncated: { term: string; searched_as: string }[] }> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/collection-terms`, {
    method: 'PUT', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ terms }),
  }), 'Failed to save terms');
}

export async function setupCollection(
  marketId: number, opts: {
    qualifier?: string; vendorNames?: 'none' | 'funded' | 'all'; dryRun?: boolean;
  } = {},
): Promise<CollectionPlan> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/collection-setup`, {
    method: 'POST', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      qualifier: opts.qualifier ?? 'security',
      vendor_names: opts.vendorNames ?? 'funded',
      dry_run: opts.dryRun ?? true,
    }),
  }), 'Failed to set up collection');
}

export interface CandidateVendor {
  name: string;
  amount_musd: number | null;
  round: string | null;
  matched_by: string;
  mentions: number;
  article_uri: string;
  article_title: string | null;
  news_source: string | null;
  published: string | null;
}

export interface DiscoveryResult {
  scanned: number;
  /** Articles in the topic but below the relevance floor. Reported so a zero
   * result reads as "nothing relevant" rather than "nothing collected". */
  below_alignment_floor?: number;
  min_alignment?: number;
  candidates: number;
  written?: number;
  days: number;
  topic?: string;
  error?: string;
  proposals: CandidateVendor[];
}

/** Reads the market's own funding coverage for companies not in the registry.
 * Costs nothing external — it re-reads articles already collected. */
export async function discoverCandidates(
  marketId: number, days = 14, dryRun = false,
): Promise<DiscoveryResult> {
  const params = new URLSearchParams({ days: String(days), dry_run: String(dryRun) });
  return jsonOrThrow(await fetch(
    `${BASE}/markets/${marketId}/discover?${params}`,
    { method: 'POST', credentials: 'include' }), 'Discovery failed');
}

// ============================================================================
// Timeline
// ============================================================================
//
// The market is a scope in the shared timeline (`scope_type: 'topic'`,
// `scope_id` = its collection topic), the same machinery brands use. Nothing
// market-specific here beyond knowing which scope to ask for.

export interface TimelineEvent {
  id: number;
  event_type: string;
  event_subtype: string | null;
  title: string;
  description: string | null;
  significance: 'low' | 'medium' | 'high' | 'critical';
  entities: unknown;
  article_uris: string[] | null;
  article_count: number;
  event_date: string;
  occurrence_count: number;
  granularity: string;
}

export async function getMarketTimeline(
  topicName: string, limit = 50, days?: number,
): Promise<{ total: number; events: TimelineEvent[] }> {
  const params = new URLSearchParams({
    scope_type: 'topic', scope_id: topicName, limit: String(limit),
  });
  if (days) params.set('days', String(days));
  return jsonOrThrow(await fetch(`/api/timeline/events?${params}`,
    { credentials: 'include' }), 'Failed to load timeline');
}

/** Extract events for the last N days. Only the two most recent days use the
 * LLM, so a wide backfill stays cheap. */
export async function generateMarketTimeline(
  topicName: string, daysBack = 3,
): Promise<{ articles_processed: number; events_created: number;
             events_deduplicated: number }> {
  return jsonOrThrow(await fetch('/api/timeline/generate', {
    method: 'POST', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      scope_type: 'topic', scope_id: topicName, days_back: daysBack,
      use_llm: true,
    }),
  }), 'Failed to generate timeline');
}

export interface WireArticle {
  uri: string; title: string; news_source: string | null;
  publication_date: string | null;
  vendors: { brand_id: number; vendor: string }[];
}

/** Titles and links for a Wire event's ``article_uris`` — what a count and a
 *  significance were computed from. Called on demand from an expanded
 *  event, not on every event-list load. */
export async function getWireArticles(uris: string[]): Promise<WireArticle[]> {
  if (!uris.length) return [];
  const r = await jsonOrThrow(await fetch('/api/timeline/articles', {
    method: 'POST', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ uris }),
  }), 'Failed to load articles') as { articles: WireArticle[] };
  return r.articles;
}

// ============================================================================
// Brief, dataset, sources
// ============================================================================

/** Same shape as a Wire TimelineEvent — the brief reads the same table — so
 *  WireEventCard (article_uris expand-on-click, vendor pivot) works for both. */
export type BriefEvent = TimelineEvent;

export interface QuietVendor {
  brand_id: number;
  vendor: string;
  /** When collection last succeeded for this vendor. Null in `unmeasured`. */
  collected_at: string | null;
  /** The vendor's most recent own post at any time, not just inside the
   *  selected window — see the note in market_analysis.share_of_voice. */
  last_posted_at: string | null;
  posts_in_selected_window: number;
}

export interface HeadcountMover {
  vendor: string;
  brand_id: number;
  /** Both readings come from LinkedIn, so the difference is a measurement of
   *  the same thing twice. Each carries its own date because a +1 over two days
   *  and a +1 over four months are not the same fact. */
  previous: number;
  previous_at: string | null;
  latest: number;
  latest_at: string | null;
  delta: number;
  pct: number | null;
  fresh: boolean;
}

/** A vendor we cannot report movement for, and why. Shown instead of listing
 *  it as unchanged, which would be a claim we have no reading to support. */
export interface HeadcountGap {
  vendor: string;
  brand_id: number;
  reason: string;
  latest?: number;
  latest_at?: string | null;
  workbook?: number | null;
}

/** The workbook-vs-LinkedIn comparison, kept separate from movement above
 *  because the two figures are different measurements months apart. */
export interface HeadcountBaseline {
  rows: { vendor: string; brand_id: number; workbook: number;
          latest: number; delta: number; pct: number | null }[];
  total: number;
  source: string;
  caution: string;
}

export interface MarketPulse {
  market: string;
  question: string | null;
  period_days: number;
  generated_at: string;
  standing_summary: string | null;
  events: BriefEvent[];
  headcount_movers: HeadcountMover[];
  /** Mean and median growth across every vendor with both a baseline and a
   *  current headcount reading — not just the movers shown above, which are
   *  the ten biggest changes and would skew the figure. */
  headcount_avg_pct: number | null;
  headcount_median_pct: number | null;
  headcount_n: number;
  observed_market_headcount: number;
  headcount_cohort: number;
  headcount_insufficient: number;
  headcount_baseline: HeadcountBaseline;
  headcount_metric: MetricMeta;
  loudest_vendors: { vendor: string; posts: number }[];
  /** Whatever matched this market's phrases in the window, ranked by
   *  engagement then recency. Fetch titles/links via getWireArticles. */
  top_article_uris: string[];
  coverage: { watching: number; registry: number; excluded: number;
              paused: number; vendors: number };
  open_questions: { severity: string; kind: string; n: number }[];
}

export interface ThemeCluster {
  id: number;
  size: number;
  sample: { uri: string; title: string; source: string | null;
           published: string | null }[];
  top_vendors: { vendor: string; n: number }[];
  date_range: [string | null, string | null];
}

export interface MarketThemes {
  scope: 'all' | 'vendor';
  n: number;
  k: number;
  clusters: ThemeCluster[];
  /** Set instead of clusters being useful when there is too little matched,
   *  embedded coverage to group — e.g. a brand-new market. */
  reason?: string;
  /** Only present when the caller asked for it — a model call, not free. */
  narrative?: string;
}

export async function getThemes(
  marketId: number,
  opts: { scope?: 'all' | 'vendor'; days?: number; narrate?: boolean;
          model?: string } = {},
): Promise<MarketThemes> {
  const q = new URLSearchParams();
  if (opts.scope) q.set('scope', opts.scope);
  if (opts.days) q.set('days', String(opts.days));
  if (opts.narrate) q.set('narrate', 'true');
  if (opts.model) q.set('model', opts.model);
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/themes?${q}`,
      { credentials: 'include' }), 'Failed to load themes');
}

export async function getPulse(marketId: number, days = 7): Promise<MarketPulse> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/brief?days=${days}`,
    { credentials: 'include' }), 'Failed to load pulse');
}

export interface HeadcountTrendPoint {
  week: string;
  n_vendors: number;
  avg_pct_vs_baseline: number | null;
  median_pct_vs_baseline: number | null;
  /** True when fewer than half of watched vendors have a reading as of this
   * week — the chart should render this point as low-confidence. */
  thin_coverage: boolean;
}

export interface MarketHeadcountTrend {
  weeks: number;
  watching: number;
  points: HeadcountTrendPoint[];
}

export async function getHeadcountTrend(
  marketId: number, weeks = 26,
): Promise<MarketHeadcountTrend> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/headcount-trend?weeks=${weeks}`,
      { credentials: 'include' }), 'Failed to load headcount trend');
}

/** Observed market headcount and movement.
 *
 *  Separate from getHeadcountTrend, which is a normalized weekly index. This is
 *  the absolute total plus the vendors that actually moved, and it holds to the
 *  rule that movement needs two readings of the same measurement — so
 *  `movers` is often much shorter than the vendor list and
 *  `insufficient_history` carries the rest with a reason each.
 */
export interface MarketHeadcount {
  observed_market_headcount: number;
  /** Vendors whose latest exact reading is current. Shown beside the total,
   *  because a market total without its cohort is not interpretable. */
  cohort: number;
  registry_total: number;
  with_exact_reading: number;
  workbook_only: number;
  increases: HeadcountMover[];
  decreases: HeadcountMover[];
  movers: HeadcountMover[];
  movers_total: number;
  insufficient_history: HeadcountGap[];
  insufficient_total: number;
  baseline_comparison: HeadcountBaseline;
  metric: MetricMeta;
}

export async function getHeadcountMarket(
  marketId: number,
): Promise<MarketHeadcount> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/headcount/movers`,
      { credentials: 'include' }), 'Failed to load market headcount');
}

/** Per-source collection state: whether a zero on this page is a measurement.
 *
 *  Distinct from getSourceHealth, which answers "is the collector working".
 *  This answers "may I believe this number", and its denominator is that
 *  source's own eligible vendors rather than the whole registry.
 */
export interface CollectionStateRow {
  source: string;
  state: DataState;
  state_detail: string | null;
  scheduled: boolean;
  coverage: MetricCoverage;
  freshness: MetricFreshness;
  latest_run: {
    status: string; error_code: string | null;
    records_received: number | null;
    started_at: string | null; completed_at: string | null;
  } | null;
}

export interface CollectionStateResponse {
  market_id: number;
  sources: CollectionStateRow[];
  legend: SourceLegendRow[];
  state_labels: Record<string, string>;
  /** Which states mean "not a measurement". Sent by the server so the browser
   *  does not keep its own copy of the rule. */
  unmeasured_states: string[];
}

export async function getCollectionState(
  marketId: number,
): Promise<CollectionStateResponse> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/collection-state`,
      { credentials: 'include' }), 'Failed to load collection state');
}

// ---------------------------------------------------------------------------
// Drill-downs: the records behind a number
// ---------------------------------------------------------------------------

/** The shape every list endpoint returns.
 *
 *  `applied_filters` is echoed by the server so a caller can prove the list it
 *  is showing is the one it asked for. A drill-down whose filters differ from
 *  the aggregate's will report a different total, and then neither number can
 *  be trusted -- so pass the card's own filters through rather than rebuilding
 *  them here.
 */
export interface ListEnvelope<T> {
  data: T[];
  meta: {
    metric: MetricMeta | null;
    pagination: {
      page: number; page_size: number; total: number; pages: number;
      sort: string; has_more: boolean;
    };
    applied_filters: Record<string, unknown>;
    /** Disclosed caps or unclassifiable subsets. A silently bounded list reads
     *  as a complete one, so anything the query could not answer is said. */
    notes: string[];
  };
}

export interface PostRecord {
  brand_id: number; vendor: string; uri: string;
  title: string | null; url: string | null;
  published_at: string | null; observed_at: string | null;
  excerpt: string | null; account: string | null; platform: string;
  engagement: number; is_reshare: boolean; is_owned: boolean;
  /** Four values. A LinkedIn post and a post on the vendor's own site are both
   *  the vendor speaking; a reshare is it amplifying somebody else; earned is
   *  anyone else publishing about it. The vendor's website used to fall into
   *  `earned`, which was half this market's supposed third-party coverage. */
  ownership: 'owned' | 'owned_web' | 'reshared' | 'earned';
  classification: string;
  classification_raw: string | null;
  classification_kind: string | null;
  why_relevant: string | null;
  matched_terms: string[] | null;
  relevance_score: number | null;
  provider: string;
}

export interface CoverageRecord {
  uri: string; title: string | null; url: string | null;
  published_at: string | null; bias_source: string | null;
  platform: string; ownership: string; excerpt: string | null;
}

export type JobStatus = 'currently_observed' | 'newly_observed'
                      | 'no_longer_observed' | 'first_observation';

export interface JobRecord {
  provider_item_id: string; brand_id: number; vendor: string;
  title: string | null; location: string | null; seniority: string | null;
  function: string | null; function_group: string;
  employment_type: string | null; url: string | null;
  /** Which collector found it: `linkedin_jobs` or `ats_jobs`. Listings are only
   *  ever compared against runs of their own source, or every listing from one
   *  would read as closed on the next sweep of the other. */
  source: string;
  /** The board it came from, e.g. `ats:greenhouse`. */
  observed_source: string | null;
  /** First seen and last seen by us, never an opening or closing date -- we
   *  observe listings, we do not see the hiring decision. */
  first_seen: string; last_seen: string;
  /** When the company published it, where its board says so. Greenhouse and
   *  Ashby both do; the LinkedIn dataset never did reliably, so this is null
   *  for most LinkedIn listings. */
  posted_at: string | null;
  status: JobStatus;
  runs_covering_vendor: number;
}

export interface FundingRecord {
  brand_id: number; vendor: string;
  disclosed_total_musd: number | null;
  /** `undisclosed` is a company that chose not to say; `unavailable` is data we
   *  do not have. Rendering either as 0 puts them at the bottom of a chart
   *  beside genuinely small raises. */
  disclosure: 'disclosed' | 'undisclosed' | 'unavailable';
  funding_status: string | null;
  stage_raw: string | null; stage_group: string; is_equity_stage: boolean;
  rounds: number | null; growth_score: number | null;
  heat_score: number | null; cb_rank: number | null;
  investors: string[] | null; lead_investors: string[] | null;
  crunchbase_url: string | null; crunchbase_read_at: string | null;
  /** Per field, because the total and the stage have different origins. */
  sources: Record<string, string>;
}

export interface InvestorRecord {
  investor: string; normalized: string; vendor_count: number;
  forms?: string[];
  vendors: { brand_id: number; vendor: string; evidence_url: string | null }[];
}

export interface VoicePostRecord {
  uri: string; title: string | null; url: string | null;
  published_at: string | null; platform: string; engagement: number;
  excerpt: string | null; matched_terms: string[] | null;
  relevance_score: number | null; why_relevant: string | null;
  vendors_mentioned: string[];
}

function listQuery(params: Record<string, unknown>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== '') q.set(k, String(v));
  }
  const s = q.toString();
  return s ? `?${s}` : '';
}

export async function getMarketPosts(
  marketId: number,
  params: {
    days?: number | null; vendor_id?: number; platform?: string;
    ownership?: string; classification?: string;
    page?: number; page_size?: number; sort?: string;
  } = {},
): Promise<ListEnvelope<PostRecord>> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/posts${listQuery(params)}`,
      { credentials: 'include' }), 'Failed to load posts');
}

export async function getCoverageItems(
  marketId: number,
  params: {
    days?: number | null; week?: string; source?: string; vendor_id?: number;
    page?: number; page_size?: number; sort?: string;
  } = {},
): Promise<ListEnvelope<CoverageRecord>> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/coverage/items${listQuery(params)}`,
      { credentials: 'include' }), 'Failed to load coverage items');
}

export async function getMarketJobs(
  marketId: number,
  params: {
    brand_id?: number; status?: JobStatus; source?: string;
    page?: number; page_size?: number; sort?: string;
  } = {},
): Promise<ListEnvelope<JobRecord> & { openings: number; postings: JobRecord[] }> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/jobs${listQuery(params)}`,
      { credentials: 'include' }), 'Failed to load job listings');
}

export async function getFundingVendors(
  marketId: number,
  params: { stage?: string; disclosure?: string;
            page?: number; page_size?: number; sort?: string } = {},
): Promise<ListEnvelope<FundingRecord>> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/funding/vendors${listQuery(params)}`,
      { credentials: 'include' }), 'Failed to load funding');
}

export async function getInvestors(
  marketId: number,
  params: { min_vendors?: number; page?: number; page_size?: number } = {},
): Promise<ListEnvelope<InvestorRecord>> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/funding/investors${listQuery(params)}`,
      { credentials: 'include' }), 'Failed to load investors');
}

export async function getInvestorVendors(
  marketId: number, investor: string,
): Promise<ListEnvelope<{ brand_id: number; vendor: string;
                          evidence_url: string | null }>> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/funding/investors/`
                + encodeURIComponent(investor),
      { credentials: 'include' }), 'Failed to load investor');
}

export async function getVoicePosts(
  marketId: number, author: string,
  params: { days?: number | null; page?: number; page_size?: number } = {},
): Promise<ListEnvelope<VoicePostRecord>> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/voices/`
                + encodeURIComponent(author) + `/posts${listQuery(params)}`,
      { credentials: 'include' }), 'Failed to load posts for this account');
}

/** CSV of a list, using the same server-side filters as the JSON.
 *
 *  Built as a URL rather than fetched so the browser downloads it directly.
 *  The server applies the same authorization it applies to the list itself.
 */
export function listCsvUrl(
  marketId: number, path: string, params: Record<string, unknown> = {},
): string {
  return `${BASE}/markets/${marketId}/${path}`
       + listQuery({ ...params, fmt: 'csv' });
}

export interface DatasetRow { [key: string]: unknown }

export async function getDataset(
  marketId: number,
): Promise<{ rows: number; columns: string[]; data: DatasetRow[] }> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/dataset`,
    { credentials: 'include' }), 'Failed to load dataset');
}

export function datasetCsvUrl(marketId: number): string {
  return `${BASE}/markets/${marketId}/dataset?fmt=csv`;
}

export function feedUrl(marketId: number): string {
  return `${BASE}/markets/${marketId}/feed.xml`;
}

export interface SourceSetting {
  source: string;
  paid: boolean;
  enabled: boolean;
  interval_hours: number | null;
  default_interval_hours: number;
  effective_interval_hours: number;
  last_success: string | null;
}

export async function getSources(
  marketId: number,
): Promise<{ sources: SourceSetting[]; min_interval_hours: number }> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/sources`,
    { credentials: 'include' }), 'Failed to load sources');
}

export async function saveSources(
  marketId: number,
  settings: Record<string, { enabled: boolean; interval_hours?: number | null }>,
): Promise<unknown> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/sources`, {
    method: 'PUT', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(settings),
  }), 'Failed to save sources');
}

// ============================================================================
// One vendor, everything we hold
// ============================================================================

export interface VendorIdentifier2 {
  kind: string;
  display_value: string | null;
  normalized_value: string;
  provenance: Record<string, unknown>;
  verified: boolean;
  /** Superseded identifiers are kept and shown on demand — a corrected
   * identifier is part of how the registry got here. */
  live: boolean;
  valid_to: string | null;
}

export interface ProfileReading {
  observed_at: string;
  employee_count: number | null;
  followers: number | null;
}

export interface WatchedPage {
  url: string;
  observed_at: string;
  kind: string | null;
  title: string | null;
  http_status: string | null;
  diff: {
    added: string[]; removed: string[];
    added_count: number; removed_count: number; material: boolean;
  } | null;
}

export interface VendorDetail {
  brand_id: number;
  slug: string;
  display_name: string;
  role: string;
  collection_enabled: boolean;
  is_public: boolean;
  review_status: string;
  enabled: boolean;
  /** Brand colour (#rrggbb, bw_brands.color); null when none is set. */
  color?: string | null;
  baseline: VendorBaseline;
  identifiers: VendorIdentifier2[];
  profile_series: ProfileReading[];
  funding: Record<string, any> | null;
  pages: WatchedPage[];
  jobs: { title: string; location: string | null; seniority: string | null;
          function: string | null; posted_date: string | null; url: string | null }[];
  posts: { uri: string; title: string; summary: string | null;
           publication_date: string | null; url: string | null;
           social_meta: Record<string, any> | null }[];
  /** Posts the review pass judged to state a fact, with what kind. */
  announcements: { uri: string; title: string; publication_date: string | null;
                   url: string | null; review_kind: string | null;
                   review_reason: string | null }[];
  post_verdicts: Record<string, number>;
  coverage_by_category: { category: string; n: number }[];
  recent_coverage: { uri: string; title: string; news_source: string | null;
                     publication_date: string | null; sentiment: string | null;
                     url: string | null }[];
  review_tasks: { id: number; kind: string; severity: string; status: string;
                  field: string | null; message: string }[];
  feeds: { name: string; url: string; is_active: boolean;
           last_checked_at: string | null; articles_fetched: number }[];
}

export async function getVendorDetail(
  marketId: number, brandId: number,
): Promise<VendorDetail> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/vendors/${brandId}`,
    { credentials: 'include' }), 'Failed to load vendor');
}

// ============================================================================
// Overview and corpus
// ============================================================================

export interface MarketOverview {
  market: string;
  market_id: number;
  question: string | null;
  period_days: number;
  generated_at: string;
  coverage: {
    registry: number; excluded: number; watching: number;
    paused: number; observed: number; vendors: number;
  };
  funding: {
    disclosed: number; undisclosed: number; total_musd: number | null;
  };
  top_funded: { vendor: string; brand_id: number; musd: number | null;
                last_round: string | null }[];
  /** Ranked by Activity Index. A vendor whose index is null was not measured
   *  on every channel, so it is listed without a rank rather than ranked low
   *  on evidence we never collected. */
  most_active: { brand_id: number; vendor: string; posts: number;
                 jobs: number; articles: number; earned: number;
                 activity_index: number | null;
                 activity_percentiles: { posts: number; jobs: number;
                                         mentions: number } | null;
                 channel_states: Record<string, string>;
                 index_unavailable_because: string | null }[];
  activity_index: { scored: number; withheld: number; channels: string[] };
  quiet_vendors: number;
  corpus: CorpusSummary | Record<string, never>;
  last_runs: { source: string; status: string; records_received: number;
               started_at: string | null; completed_at: string | null;
               error: string | null }[];
  latest_events: { id: number; title: string; event_type: string;
                   significance: string; event_date: string;
                   article_count: number | null }[];
}

/** What kind of thing an article is. A vendor's own blog post and a trade-press
 * story are not the same evidence, so the feed and the UI keep them apart. */
export type ArticleClass = 'news' | 'vendor' | 'social' | 'discussion'
  | 'research';

export interface CorpusSummary {
  by_class: Record<ArticleClass, number>;
  by_verdict: Record<string, number>;
  signal_kinds: { kind: string; n: number }[];
  total: number;
  /** Matched and collected under the market's own topic. */
  collected: number;
  /** Matched from articles collected for some other topic — the ones a
   * vendor-name classifier can never find. */
  corpus: number;
  last_scan: string | null;
  recent_days: number;
  recent: number;
  top_terms: { term: string; n: number }[];
  top_sources: { source: string; n: number }[];
  /** `partial` marks a bar that is still filling: the current week is not
   *  over, and matching runs behind publication for several days after that.
   *  Drawn hatched, never as a plain bar — the last bar always under-reads. */
  by_week: {
    week: string; n: number;
    partial?: boolean; days_covered?: number; partial_reason?: string;
  }[];
  collection_terms?: string[];
  context_terms?: string[];
  /** Weekly net-sentiment index (%positive minus %negative among classified
   * coverage) — null for a week under the minimum classified-article floor,
   * not zero. net_vendor is coverage attributed to a tracked vendor;
   * net_broad is everything else matched. */
  sentiment_trend: { week: string; scored_all: number;
                     net_all: number | null; net_vendor: number | null;
                     net_broad: number | null }[];
}

export interface CorpusArticle {
  uri: string;
  title: string;
  summary: string | null;
  news_source: string | null;
  topic: string | null;
  published: string | null;
  sentiment: string | null;
  category: string | null;
  analyzed: boolean | null;
  score: number;
  matched_terms: string[];
  origin: 'collected' | 'corpus';
  article_class: ArticleClass;
  title_terms: number;
  /** Author, platform and engagement for a social post; null otherwise. */
  social_meta: {
    author?: string; author_name?: string; platform?: string;
    likes?: number; comments?: number; reposts?: number; shares?: number;
    thumbnail?: string; hashtags?: string[]; post_type?: string;
  } | null;
  /** Vendors this article is attributed to. */
  vendors: { brand_id: number; vendor: string }[];
  /** Present when other coverage says the same thing. */
  cluster?: {
    size: number;
    others: { uri: string; title: string | null; news_source: string | null;
              published: string | null; article_class: string;
              author?: string | null }[];
  };
  /** Set on vendor posts that were read by the review pass. */
  review_verdict: 'signal' | 'commentary' | 'noise' | null;
  review_kind: string | null;
  review_reason: string | null;
}

export async function getOverview(
  marketId: number, days = 30,
): Promise<MarketOverview> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/overview?days=${days}`,
      { credentials: 'include' }), 'Failed to load overview');
}

export async function getCorpusSummary(
  marketId: number, days = 30,
): Promise<CorpusSummary> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/corpus/summary?days=${days}`,
      { credentials: 'include' }), 'Failed to load corpus summary');
}

export async function getCorpusArticles(
  marketId: number,
  opts: { limit?: number; offset?: number; days?: number;
          origin?: string; classes?: string; minScore?: number;
          allPosts?: boolean; vendorId?: number; group?: boolean } = {},
): Promise<{ articles: CorpusArticle[]; limit: number; offset: number;
             grouped: boolean; has_more: boolean }> {
  const q = new URLSearchParams();
  if (opts.limit) q.set('limit', String(opts.limit));
  if (opts.offset) q.set('offset', String(opts.offset));
  if (opts.days) q.set('days', String(opts.days));
  if (opts.origin) q.set('origin', opts.origin);
  if (opts.classes) q.set('classes', opts.classes);
  if (opts.allPosts) q.set('all_posts', 'true');
  if (opts.vendorId) q.set('vendor_id', String(opts.vendorId));
  if (opts.group === false) q.set('group', 'false');
  if (opts.minScore !== undefined) q.set('min_score', String(opts.minScore));
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/corpus?${q}`,
      { credentials: 'include' }), 'Failed to load corpus');
}

export async function scanCorpus(
  marketId: number,
  body: { days?: number; limit?: number; min_score?: number;
          dry_run?: boolean } = {},
): Promise<{ terms: number; scanned: number; matched: number;
             inserted: number; updated: number; below_min_score: number;
             truncated: boolean; dry_run: boolean }> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/corpus/scan`, {
    method: 'POST', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }), 'Corpus scan failed');
}

// ============================================================================
// Post review and the data inventory
// ============================================================================

export interface PostReviewResult {
  model: string;
  candidates: number;
  reviewed: number;
  batches: number;
  failed_batches: number;
  dry_run: boolean;
  counts: { signal: number; commentary: number; noise: number };
  samples: { vendor?: string; title?: string; kind?: string; reason?: string }[];
}

export async function reviewPosts(
  marketId: number,
  body: { limit?: number; batch?: number; days?: number;
          redo?: boolean; dry_run?: boolean } = {},
): Promise<PostReviewResult> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/posts/review`, {
    method: 'POST', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }), 'Post review failed');
}

export interface DatasetInfo {
  dataset: string;
  description: string;
  rows: number;
  last_updated: string | null;
}

export async function getDataInventory(
  marketId: number,
): Promise<{ datasets: DatasetInfo[] }> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/data`,
    { credentials: 'include' }), 'Failed to load data inventory');
}

/** One named dataset from the data inventory. Distinct from ``getDataset``,
 *  which is the vendor table and predates this. */
export async function getMarketTable(
  marketId: number, dataset: string, limit = 200,
): Promise<{ dataset: string; total: number; limit: number;
             rows: Record<string, any>[] }> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/data/${dataset}?limit=${limit}`,
      { credentials: 'include' }), 'Failed to load dataset');
}

/** CSV download. Uncapped, unlike the on-screen table. */
export function datasetCsvDownloadUrl(marketId: number, dataset: string): string {
  return `${BASE}/markets/${marketId}/data/${dataset}?fmt=csv`;
}

// ============================================================================
// Analysis
// ============================================================================

/** Every analysis states what it rests on. A figure without its denominator
 *  invites the wrong conclusion — "one shared investor" reads as a fragmented
 *  market when it actually means half the Crunchbase pages are unread. */
export interface Coverage {
  measured: number;
  total: number;
  unit: string;
  complete: boolean;
  label: string;
}

export interface FormationAnalysis {
  founded_by_year: { year: number; vendors: number }[];
  announcements_by_month: {
    month: string; signal: number; commentary: number; posts: number;
  }[];
  founded_since_2023: number;
  vendors_in_scope: number;
  reviewed_posts: number;
  coverage: Coverage;
  announcement_coverage: Coverage;
}

export interface SignalNoiseAnalysis {
  vendors: {
    brand_id: number; vendor: string; signal: number; commentary: number;
    noise: number; posts: number; signal_share: number | null;
  }[];
  signal_kinds: { kind: string; n: number }[];
  min_posts_for_ratio: number;
  totals: { signal: number; commentary: number; noise: number };
  coverage: Coverage;
}

export interface FundingAnalysis {
  /** Vendors ranked by disclosed total funding ($M). Large incumbents and
   * acquired vendors are left out; `incumbents_left_out` counts them. Absent
   * on sites whose backend predates it. */
  raised?: {
    top: { brand_id: number; vendor: string; total_musd: number }[];
    median_musd: number | null;
    eligible: number;
    disclosed: number;
    declared_no_amount: number;
    not_found: number;
    incumbents_left_out: number;
    coverage: Coverage;
  };
  stages: { stage: string; vendors: number }[];
  momentum: {
    brand_id: number; vendor: string;
    growth_score: number | null; heat_score: number | null;
    growth_trend: string | null; heat_trend: string | null;
    cb_rank: number | null; rounds: number | null;
  }[];
  shared_investors: { investor: string; vendors: number; backing: string[] }[];
  /** Monthly as-of level (last-observation-carried-forward) for
   * growth_score/heat_score — a step function, not a live trend: Crunchbase
   * is read at most weekly and only writes a new value when it changed. */
  by_month: { month: string; n_vendors: number;
             avg_heat_score: number | null; avg_growth_score: number | null;
             avg_cb_rank: number | null }[];
  /** The vendor snapshots where a score genuinely moved from the one
   * before it — where the real signal is, since by_month mostly repeats. */
  momentum_events: { vendor: string; observed_at: string;
                     prev_observed_at: string; heat_delta: number | null;
                     growth_delta: number | null }[];
  coverage: Coverage;
}

export interface HiringAnalysis {
  openings: number;
  by_function: { function: string; openings: number }[];
  by_seniority: { seniority: string; openings: number }[];
  by_role: { role: string; openings: number }[];
  by_country: { country: string; openings: number }[];
  by_region: { region: string; openings: number }[];
  function_by_region: Record<string, number | string>[];
  by_vendor: {
    brand_id: number; vendor: string; openings: number;
    engineering: number; sales: number;
    by_function: Record<string, number>;
    by_role: Record<string, number>;
  }[];
  coverage: Coverage;
}

export interface MarketAnalyses {
  share_of_voice?: ShareOfVoice & { error?: string };
  formation?: FormationAnalysis & { error?: string };
  signal_noise?: SignalNoiseAnalysis & { error?: string };
  funding?: FundingAnalysis & { error?: string };
  hiring?: HiringAnalysis & { error?: string };
}

export async function getAnalyses(
  marketId: number, days?: number,
): Promise<MarketAnalyses> {
  const q = days ? `?days=${days}` : '';
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/analysis${q}`,
    { credentials: 'include' }), 'Failed to load analysis');
}

// ============================================================================
// Drilldown
// ============================================================================

export interface DrilldownVendor {
  brand_id: number;
  vendor: string;
  role: string;
  collection_enabled: boolean;
  country: string | null;
  founded: string | null;
  funding_status: string | null;
  musd: number | null;
  staff: number | null;
  announcements: number;
  openings: number;
}

export async function getDrilldown(
  marketId: number, name: string,
): Promise<{ drilldown: string; vendors: DrilldownVendor[]; count: number }> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/drilldown/${name}`,
      { credentials: 'include' }), 'Failed to load drilldown');
}

// ============================================================================
// Report and bundle
// ============================================================================

/** The whole market as one self-contained HTML file. `full=1` with the
 *  session renders every vendor and figure; the same URL without it is the
 *  shared view (vendor cap, blurred evidence, trial form) for anybody,
 *  which is what a pasted link shows. Signed links come from getReportLink(). */
export function reportUrl(marketId: number, days = 30): string {
  return `${BASE}/markets/${marketId}/report.html?days=${days}&full=1`;
}

/** Every dataset in one zip: nine CSVs, market.json, and a README. */
export function exportBundleUrl(marketId: number): string {
  return `${BASE}/markets/${marketId}/export.zip`;
}

/** A signed, expiring URL that opens the report without a login. */
export async function getReportLink(
  marketId: number, days = 30,
): Promise<{ url: string; expires_at: string; ttl_days: number }> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/report-link?days=${days}`,
      { credentials: 'include' }), 'Failed to create report link');
}

// ============================================================================
// Briefings
// ============================================================================

export interface BriefingSummary {
  id: number;
  period_label: string;
  period_start: string;
  period_end: string;
  title: string | null;
  status: 'draft' | 'approved' | 'rejected';
  /** "fallback" means the model returned nothing usable and the stored text is
   *  the assembled evidence rather than written prose; "written" means a
   *  person wrote it and no model was involved. */
  generation: 'generated' | 'fallback' | 'edited' | 'written';
  model_used: string | null;
  created_at: string;
  updated_at: string;
  sources: number | null;
  /** A briefing is written by the model from the period's facts; an analysis
   *  or a note is our own piece, written by a person. */
  kind: 'briefing' | 'analysis' | 'note';
  author: string | null;
  /** When it was first approved; null while a draft. */
  published_at: string | null;
}

export interface BriefingDetail extends BriefingSummary {
  report_content: string;
  /** The evidence the prose was written from. Returned so a reader can check
   *  it: a figure in the briefing that is not here is a fabrication. */
  facts: Record<string, any>;
  article_uris: string[];
  lint: { check: string; detail: string }[];
}

export async function getBriefings(
  marketId: number, limit = 24,
): Promise<{ briefings: BriefingSummary[] }> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/briefings?limit=${limit}`,
      { credentials: 'include' }), 'Failed to load briefings');
}

export async function getBriefing(
  marketId: number, briefingId: number,
): Promise<BriefingDetail> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/briefings/${briefingId}`,
      { credentials: 'include' }), 'Failed to load briefing');
}

export async function generateBriefing(
  marketId: number,
  body: { periodKind?: 'day' | 'week' | 'month' | 'year'; refDate?: string;
         model?: string } = {},
): Promise<{ id?: number; period_label: string; generation: string;
             item_count: number; content: string }> {
  const wireBody = { period_kind: body.periodKind, ref_date: body.refDate,
                     model: body.model };
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/briefings`, {
    method: 'POST', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(wireBody),
  }), 'Briefing generation failed');
}

/** Save a piece a person wrote — an analysis or a note — as a draft. */
export async function writePiece(
  marketId: number,
  body: { kind: 'analysis' | 'note'; title: string; report_content: string; author?: string | null },
): Promise<BriefingDetail> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/briefings/write`, {
    method: 'POST', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }), 'Could not save the piece');
}

export interface BriefingRevision {
  id: number; title: string | null; generation: string | null;
  reason: string; saved_by: string | null; saved_at: string; length: number;
}

/** Replace the briefing's text with a person's; the previous text is kept. */
export async function editBriefing(
  marketId: number, briefingId: number, body: { report_content: string; title?: string | null },
): Promise<BriefingDetail> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/briefings/${briefingId}`, {
      method: 'PUT', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }), 'Could not save the briefing');
}

export async function getBriefingRevisions(
  marketId: number, briefingId: number,
): Promise<{ revisions: BriefingRevision[] }> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/briefings/${briefingId}/revisions`,
      { credentials: 'include' }), 'Could not load the history');
}

export async function getBriefingRevision(
  marketId: number, briefingId: number, revisionId: number,
): Promise<BriefingRevision & { report_content: string }> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/briefings/${briefingId}/revisions/${revisionId}`,
      { credentials: 'include' }), 'Could not load the revision');
}

export async function restoreBriefingRevision(
  marketId: number, briefingId: number, revisionId: number,
): Promise<BriefingDetail> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/briefings/${briefingId}/revisions/${revisionId}/restore`,
      { method: 'POST', credentials: 'include' }), 'Could not restore the revision');
}

export async function setBriefingStatus(
  marketId: number, briefingId: number, status: string,
): Promise<{ ok: boolean; status: string }> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/briefings/${briefingId}/status`, {
      method: 'PUT', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status }),
    }), 'Could not update status');
}

// ============================================================================
// Job postings
// ============================================================================

export interface JobPosting {
  brand_id: number;
  vendor: string;
  title: string | null;
  location: string | null;
  seniority: string | null;
  function: string | null;
  function_group: string;
  employment_type: string | null;
  posted_date: string | null;
  url: string | null;
  observed_at: string;
}

export async function getJobPostings(
  marketId: number, brandId?: number,
): Promise<{ openings: number; postings: JobPosting[] }> {
  const q = brandId ? `?brand_id=${brandId}` : '';
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/jobs${q}`, { credentials: 'include' }),
    'Failed to load job postings');
}

// ============================================================================
// Review task resolution
// ============================================================================

export async function fixReviewTask(
  marketId: number, taskId: number,
  body: { value: unknown; source: string; note?: string },
): Promise<{ ok: boolean; field: string; value: unknown; outcome: string }> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/review-tasks/${taskId}/fix`, {
      method: 'POST', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }), 'Could not apply the correction');
}

export async function closeReviewTask(
  marketId: number, taskId: number, outcome: 'accepted' | 'dismissed',
  note = '',
): Promise<{ ok: boolean; outcome: string; rebuilding?: boolean }> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/review-tasks/${taskId}/close`, {
      method: 'POST', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ outcome, note }),
    }), 'Could not close the task');
}

export async function autoCloseReviewTasks(
  marketId: number, dryRun = false,
): Promise<{ checked: number; closed: number; dry_run: boolean;
             tasks: { id: number; vendor: string; field: string; answer: string }[] }> {
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/review-tasks/auto-close?dry_run=${dryRun}`,
      { method: 'POST', credentials: 'include' }), 'Auto-close failed');
}

// ============================================================================
// Share of voice, top voices, channel mix
// ============================================================================

export interface VoiceRow {
  brand_id: number; vendor: string; own_posts: number; earned: number;
  total: number; earned_share: number | null; own_share: number | null;
  reactions: number; measured_posts: number;
  /** Null when too few posts were measured for an average to mean anything. */
  reactions_per_post: number | null;
}

export interface ShareOfVoice {
  vendors: VoiceRow[];
  /** Vendors posting most about themselves, loudest first. */
  loudest: VoiceRow[];
  /** Vendors with zero own LinkedIn posts in the window — the actual quiet
   *  end of the market, not the bottom of `loudest` reversed. Capped at 10;
   *  see `quietest_total` for the real count. */
  quietest: QuietVendor[];
  quietest_total: number;
  /** Vendors whose post collection has never succeeded. Never folded into
   *  `quietest`: silence we did not listen for is not silence. */
  unmeasured: QuietVendor[];
  unmeasured_total: number;
  metric: MetricMeta;
  reactions_total: number;
  earned_total: number;
  /** False when `earned_total` is too small for a percentage to mean
   *  anything — every vendor's `earned_share` is null in that case. */
  earned_share_reliable: boolean;
  min_earned_for_share: number;
  own_total: number;
  silent: number;
  days: number | null;
  coverage: Coverage;
}

/** The stored account profile behind a handle, when one has been built.
 *  Shared with Brand Watcher's Accounts tab: one social_accounts row. */
export interface VoiceAccount {
  account_id: number;
  handle: string;
  handle_canonical: string;
  display_name: string | null;
  followers: number | null;
  posts_count: number | null;
  summary: string | null;
  bio: string | null;
  profile_url: string | null;
  avatar_url: string | null;
  verified: boolean;
  watchlisted: boolean;
  tags: string[];
  topics: string[];
  /** The account's part in this market, as the profile read it. */
  relation: string | null;
  /** One of vendor, vendor_staff, practitioner, analyst_or_press, reseller,
   *  promoter_or_bot, unrelated — or null for a profile built before roles. */
  role: string | null;
  /** The company the account is or works for, when the profile named one. */
  org: string | null;
  last_profiled_at: string | null;
  profiled: boolean;
}

export interface Voice {
  author: string; platform: string; posts: number; likes: number;
  comments: number; reposts: number; engagement: number; last_seen: string;
  /** What this account talks about, and whom it talks about. */
  terms: { term: string; n: number }[];
  vendors: { vendor: string; n: number }[];
  /** The account's page on its platform. */
  profile_url: string | null;
  latest_post: { url: string | null; title: string | null };
  /** Null when we have seen the handle post but never profiled it. */
  account: VoiceAccount | null;
  /** Set when the account is a vendor's own or a vendor's staff — from the
   *  profile's role, or from the handle matching a tracked vendor. Kept on
   *  the list, tagged. */
  vendor_tag: { label: string; org: string | null; brand_id: number | null;
                tracked: boolean; linked: boolean; source: string } | null;
  /** Which audience the account belongs to (patient, clinician, customer,
   *  journalist ...): from its profile role when profiled, else the majority
   *  of its posts as read by the social evaluation. Null when neither can say. */
  audience: { role: string; label: string; source: 'account_profile' | 'account_posts'; n: number | null } | null;
  sample_of_one: boolean;
}

export interface TopVoices {
  voices: Voice[];
  consistent: Voice[];
  breakout: Voice[];
  consistent_min_posts: number;
  /** Accounts in the period, all of them, not just the rows returned. */
  accounts: number;
  accounts_multi_post: number;
  /** How many of the returned rows carry a profile. */
  profiled: number;
  days: number | null;
  coverage: Coverage;
}

export interface VoiceProfileJob {
  state: 'idle' | 'running' | 'done';
  market_id: number;
  total?: number; done?: number; built?: number; failed?: number;
  skipped?: number; errors?: string[];
  started_at?: string; finished_at?: string | null;
}

export interface ChannelMix {
  by_class: { kind: string; articles: number }[];
  by_month: Record<string, number | string>[];
  total: number;
  days: number | null;
}

export interface NetworkLeaderboard {
  platform: string;
  /** Earned mentions only — a vendor's own post doesn't count as others
   *  discussing it. Often empty: brand attribution barely reaches
   *  third-party social posts today, which is a real data gap, not a bug. */
  most_discussed: { vendor: string; brand_id: number; mentions: number }[];
  most_shared: { vendor: string; brand_id: number; shares: number }[];
  /** Any post on this platform, owned or earned — the one ranking here
   *  that doesn't depend on brand attribution, so it's the one most likely
   *  to actually have data. */
  top_posts: {
    uri: string; title: string | null; author: string | null;
    news_source: string | null; is_owned: boolean; engagement: number;
  }[];
}

export interface CareerMove {
  vendor: string; brand_id: number; title: string; uri: string;
  review_reason: string | null; published: string | null;
}

export interface Leaderboards {
  networks: NetworkLeaderboard[];
  career_moves: { moves: CareerMove[]; days: number | null; coverage: Coverage };
}

// ---- The follow list: accounts whose timelines we read for the market ----

export interface FollowedAccount {
  id: number; platform: string; handle: string; display_name: string | null;
  followers_count: number | null; profile_url: string | null; avatar_url: string | null;
  last_profiled_at: string | null; role: string | null;
}

export async function getFollowed(marketId: number): Promise<{ accounts: FollowedAccount[] }> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/follow`,
    { credentials: 'include' }), 'Failed to load the follow list');
}

/** Follow an account; it is profiled first when it has no profile. */
export async function followAccount(
  marketId: number, platform: string, handle: string,
): Promise<unknown> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/follow`, {
    method: 'POST', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ platform, handle }),
  }), 'Could not follow the account');
}

export async function unfollowAccount(
  marketId: number, platform: string, handle: string,
): Promise<unknown> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/follow`, {
    method: 'DELETE', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ platform, handle }),
  }), 'Could not unfollow the account');
}

/** Read the followed accounts' timelines now and keep what touches the market. */
export async function collectFollowed(
  marketId: number,
): Promise<{ accounts: number; fetched: number; matched: number; stored: number; skipped: string[] }> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/follow/collect`, {
    method: 'POST', credentials: 'include',
  }), 'Could not read the followed accounts');
}

export async function getTopVoices(
  marketId: number, days?: number, limit = 25,
): Promise<TopVoices> {
  const q = new URLSearchParams({ limit: String(limit) });
  if (days) q.set('days', String(days));
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/voices?${q}`,
    { credentials: 'include' }), 'Failed to load voices');
}

// Market Horizon: scale against momentum, one dot per rated vendor.
export interface HorizonInput {
  value: number; percentile: number; weight: number; axis: 'scale' | 'momentum';
}
/** The stage cuts (scale scores, three of them) and band cuts (momentum scores, two). */
export type HorizonCuts = { stage_cuts?: number[]; band_cuts?: number[] };

export interface HorizonVendor {
  brand_id: number; vendor: string; scale: number; momentum: number;
  tier: 'executors' | 'innovators' | 'established' | 'emerging';
  /** The momentum band: accelerating, growing or holding. */
  band?: 'accelerating' | 'growing' | 'holding';
  inputs: Record<string, HorizonInput>;
  /** Product-work score beside the axes, and the top-third marker. */
  innovation: number | null;
  innovation_inputs: Record<string, { value: number; percentile: number; weight: number }>;
  innovating: boolean;
  /** Hiring and Funded markers, beside Innovating; absent on maps stored before them. */
  hiring?: boolean;
  hiring_detail?: { open_roles: number } | null;
  funded?: HorizonRound | null;
  /** The analyst's note and per-input multipliers, if any were set. */
  analyst_note: string | null;
  multipliers: Record<string, number> | null;
  previous: { tier: string; scale: number; momentum: number } | null;
  moved: boolean;
  /** Change on each axis since the previous map, and whether it is a large one. */
  shift?: { scale: number; momentum: number } | null;
  big_move?: boolean;
}
export interface HorizonMove {
  brand_id: number; vendor: string; scale: number; momentum: number;
  tier: string; previous_tier: string;
}
export interface HorizonRound {
  date: string; round: string | null; title: string;
  source: 'own post' | 'news event' | 'Crunchbase news' | string;
}
export interface HorizonMarkers {
  hiring: { brand_id: number; vendor: string; rated: boolean; open_roles: number }[];
  funded: ({ brand_id: number; vendor: string; rated: boolean } & HorizonRound)[];
  hiring_bar: number | null;
  min_open_roles: number;
  funded_days: number;
}
export interface HorizonAcquired {
  brand_id: number; vendor: string; status: 'acquired' | 'closed' | 'pivoted' | 'incumbent';
  acquired_by: string | null; status_date: string | null; note: string | null;
}
export interface HorizonControls {
  multipliers: Record<string, number>;
  note: string | null;
  status: 'active' | 'acquired' | 'closed' | 'pivoted' | 'incumbent';
  acquired_by: string | null;
  status_date: string | null;
  updated_by?: string | null;
  updated_at?: string | null;
}
export interface HorizonNotRated {
  brand_id: number; vendor: string;
  missing: { key: string; label: string; reason: string }[];
}
export interface MarketHorizon {
  id?: number;
  market_id: number;
  market: string | null;
  computed_at: string;
  previous_at: string | null;
  days: number;
  config: {
    days: number; customer_days: number;
    inputs: Record<string, { axis: 'scale' | 'momentum'; weight: number; label: string;
                             note?: string; optional?: boolean }>;
    tiers: HorizonCuts;
  };
  tiers: Record<string, { label: string; means: string; count: number }>;
  /** The momentum bands — accelerating, growing, holding — with counts. */
  bands?: Record<string, { label: string; means: string; count: number }>;
  rated: HorizonVendor[];
  not_rated: HorizonNotRated[];
  acquired: HorizonAcquired[];
  innovating: string[];
  markers?: HorizonMarkers;
  /** Large movers since the previous map, biggest first. */
  moves?: HorizonMove[];
  large_shift?: number;
  /** Vendors that look acquired but are not marked so; a person confirms. */
  acquisition_hints: { brand_id: number; vendor: string; why: string }[];
  counts: { eligible: number; rated: number; not_rated: number; acquired: number; innovating: number;
            hiring?: number; funded?: number };
  what_it_is_not: string;
}

export async function getHorizonControls(marketId: number, brandId: number): Promise<{
  controls: HorizonControls;
  inputs: Record<string, { label: string; axis: string; weight: number }>;
  statuses: string[];
}> {
  return jsonOrThrow(await fetch(
    `${BASE}/markets/${marketId}/vendors/${brandId}/horizon-controls`,
    { credentials: 'include' }), 'Failed to load horizon controls');
}

export async function saveHorizonControls(
  marketId: number, brandId: number, body: HorizonControls,
): Promise<HorizonControls> {
  return jsonOrThrow(await fetch(
    `${BASE}/markets/${marketId}/vendors/${brandId}/horizon-controls`, {
      method: 'PUT', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }), 'Failed to save horizon controls');
}

export async function getMarketHorizon(marketId: number): Promise<MarketHorizon | null> {
  const res = await fetch(`${BASE}/markets/${marketId}/horizon`, { credentials: 'include' });
  if (res.status === 404) return null;
  return jsonOrThrow(res, 'Failed to load Market Maturity Map');
}

export async function computeMarketHorizon(marketId: number): Promise<MarketHorizon> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/horizon/compute`, {
    method: 'POST', credentials: 'include',
  }), 'Failed to compute Market Maturity Map');
}

export async function profileVoice(
  marketId: number, platform: string, author: string,
): Promise<Record<string, unknown>> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/voices/profile`, {
    method: 'POST', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ platform, author }),
  }), 'Failed to profile account');
}

export async function profileAllVoices(
  marketId: number, opts: { days?: number; limit?: number; refresh?: boolean } = {},
): Promise<VoiceProfileJob> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/voices/profile-all`, {
    method: 'POST', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(opts),
  }), 'Failed to start profiling');
}

export async function getVoiceProfileJob(marketId: number): Promise<VoiceProfileJob> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/voices/profile-all`,
    { credentials: 'include' }), 'Failed to read profiling status');
}

export async function getChannelMix(
  marketId: number, days?: number,
): Promise<ChannelMix> {
  const q = days ? `?days=${days}` : '';
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/channel-mix${q}`,
    { credentials: 'include' }), 'Failed to load channel mix');
}

export async function getLeaderboards(
  marketId: number, days = 30,
): Promise<Leaderboards> {
  return jsonOrThrow(await fetch(
    `${BASE}/markets/${marketId}/leaderboards?days=${days}`,
    { credentials: 'include' }), 'Failed to load leaderboards');
}

// ---------------------------------------------------------------------------
// Entity intelligence: canonical values with their provenance
// ---------------------------------------------------------------------------
//
// These sit beside the existing vendor reads rather than replacing them. The
// vendor detail response still carries `baseline` — the imported workbook
// values — and these endpoints carry what we currently believe and why. A page
// showing a number without saying who counted it and when is the thing this
// whole layer exists to stop, so every field read carries its winning
// observation, source, date and the policy that chose it.

/** One field's current answer, and the reading behind it. */
export interface CanonicalField {
  field_key: string;
  value_text: string | null;
  value_number: number | null;
  unit: string | null;
  /** current | stale | conflict | manual_override */
  status: string;
  confidence: number | null;
  policy_version: string;
  resolution_reason: string;
  resolved_at: string;
  stale_after: string | null;
  locked: boolean;
  locked_by: string | null;
  lock_reason: string | null;
  observation_id: number;
}

export interface EntityObservation {
  id: number;
  field_key: string;
  value_text: string | null;
  value_number: number | null;
  unit: string | null;
  source: string;
  source_url: string | null;
  observed_at: string;
  confidence: number | null;
  authority: number;
  status: string;
  snapshot_id: number | null;
  article_uri: string | null;
  market_id: number | null;
  /** Whether this reading is the one currently selected. */
  is_canonical: boolean;
}

export interface FieldHistory {
  field_key: string;
  unit: string | null;
  strategy: string;
  canonical: CanonicalField | null;
  /** One entry per compatible measurement. LinkedIn's employee count and a
   *  total workforce estimate are different things and are never merged into
   *  one line, however tempting a single trend looks. */
  series_by_measurement: Record<string, EntityObservation[]>;
  transitions: {
    old_observation_id: number | null; new_observation_id: number | null;
    old_status: string | null; new_status: string | null;
    policy_version: string; reason: string; trigger: string;
    actor: string | null; created_at: string;
  }[];
}

export interface EntityEvent {
  id: number;
  event_type: string;
  event_subtype: string | null;
  title: string;
  description: string;
  /** Null when no source stated when it happened. Not the date we found it. */
  occurred_at: string | null;
  date_precision: string;
  /** vendor_claim | single_source | corroborated | primary_document */
  corroboration: string;
  status: string;
  relation: string;
  /** Distinct sources, not evidence rows: ten syndicated copies count once. */
  sources: number;
  evidence?: {
    evidence_type: string; relationship: string; independence_key: string;
    excerpt: string | null; article_uri: string | null;
    article_title: string | null; news_source: string | null; url: string | null;
  }[];
}

export interface EntityMention {
  id: number;
  article_uri: string;
  mention_type: string;
  channel: string;
  platform: string | null;
  excerpt: string | null;
  relevance: number | null;
  sentiment: string | null;
  /** owned_claim marks the company's own words, which never enter sentiment. */
  stance: string | null;
  status: string;
  evaluated_at: string | null;
  title: string;
  url: string | null;
  news_source: string | null;
  publication_date: string | null;
  author_handle: string | null;
  author_relationship: string | null;
  author_identity_status: string | null;
}

export interface MentionSummaryRow {
  channel: string;
  platform: string | null;
  total: number;
  /** Counted apart from sentiment rather than folded into neutral. */
  unevaluated: number;
  positive: number;
  negative: number;
  owned_claims: number;
}

export interface EntityHealth {
  market_id: number;
  stale_fields: number;
  conflicts: number;
  locked_fields: number;
  pending_normalization: number;
  failed_normalization: number;
  pending_mention_evaluation: number;
  identity_conflicts: number;
  entity_global_tasks: number;
  events: number;
  vendor_claims: number;
  oldest_pending_mention: string | null;
  policy_version: string;
  known_fields: string[];
}

export async function getVendorObservations(
  marketId: number, brandId: number,
  opts: { field?: string; source?: string; limit?: number; cursor?: number } = {},
): Promise<{ observations: EntityObservation[]; next_cursor: number | null;
             policy_version: string }> {
  const q = new URLSearchParams();
  if (opts.field) q.set('field', opts.field);
  if (opts.source) q.set('source', opts.source);
  if (opts.limit) q.set('limit', String(opts.limit));
  if (opts.cursor) q.set('cursor', String(opts.cursor));
  return jsonOrThrow(await fetch(
    `${BASE}/markets/${marketId}/vendors/${brandId}/observations?${q}`,
    { credentials: 'include' }), 'observations');
}

export async function getFieldHistory(
  marketId: number, brandId: number, fieldKey: string,
): Promise<FieldHistory> {
  return jsonOrThrow(await fetch(
    `${BASE}/markets/${marketId}/vendors/${brandId}/fields/${fieldKey}/history`,
    { credentials: 'include' }), 'field history');
}

/** Record an operator's value. Writes an observation and locks the field; it
 *  does not edit anything in place and does not delete what sources said. */
export async function correctField(
  marketId: number, brandId: number, fieldKey: string,
  body: { value: unknown; reason: string; lock?: boolean; market_id?: number },
) {
  return jsonOrThrow(await fetch(
    `${BASE}/markets/${marketId}/vendors/${brandId}/fields/${fieldKey}`,
    { method: 'PUT', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body) }), 'correct field');
}

export async function unlockField(marketId: number, brandId: number,
                                  fieldKey: string) {
  return jsonOrThrow(await fetch(
    `${BASE}/markets/${marketId}/vendors/${brandId}/fields/${fieldKey}/unlock`,
    { method: 'POST', credentials: 'include' }), 'unlock field');
}

/** Re-run the policy over existing readings. Collects nothing and spends
 *  nothing; used after a policy change or a manual unlock. */
export async function replayResolution(marketId: number, brandId: number) {
  return jsonOrThrow(await fetch(
    `${BASE}/markets/${marketId}/vendors/${brandId}/resolve`,
    { method: 'POST', credentials: 'include' }), 'resolve');
}

export async function getVendorEvents(marketId: number, brandId: number,
                                      limit = 50): Promise<{ events: EntityEvent[] }> {
  return jsonOrThrow(await fetch(
    `${BASE}/markets/${marketId}/vendors/${brandId}/events?limit=${limit}`,
    { credentials: 'include' }), 'vendor events');
}

export async function getVendorMentions(
  marketId: number, brandId: number,
  opts: { channel?: string; platform?: string; sentiment?: string;
          limit?: number; cursor?: number } = {},
): Promise<{ mentions: EntityMention[]; summary: MentionSummaryRow[];
             next_cursor: number | null }> {
  const q = new URLSearchParams();
  if (opts.channel) q.set('channel', opts.channel);
  if (opts.platform) q.set('platform', opts.platform);
  if (opts.sentiment) q.set('sentiment', opts.sentiment);
  if (opts.limit) q.set('limit', String(opts.limit));
  if (opts.cursor) q.set('cursor', String(opts.cursor));
  return jsonOrThrow(await fetch(
    `${BASE}/markets/${marketId}/vendors/${brandId}/mentions?${q}`,
    { credentials: 'include' }), 'vendor mentions');
}

export async function getEntityHealth(marketId: number): Promise<EntityHealth> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/entity-health`,
                                 { credentials: 'include' }), 'entity health');
}

/** One field's current answer, read from the canonical row rather than
 *  derived from a page of observations. `status` here is the field's state —
 *  conflict, stale, manual_override — not the observation's. */
export interface CanonicalProfileField {
  field_key: string;
  value_text: string | null;
  value_number: number | null;
  unit: string | null;
  status: string;
  confidence: number | null;
  policy_version: string;
  resolution_reason: string;
  resolved_at: string;
  stale_after: string | null;
  locked: boolean;
  locked_by: string | null;
  lock_reason: string | null;
  observation_id: number;
  source: string;
  observed_at: string;
  source_url: string | null;
}

export interface CanonicalProfile {
  fields: CanonicalProfileField[];
  market_fields: { field_key: string; value_text: string | null;
                   status: string; observation_id: number; source: string;
                   observed_at: string }[];
  conflicts: string[];
  stale_fields: string[];
  locked_fields: string[];
  policy_version: string;
}

/** Returns null when the entity layer is switched off, so callers can render
 *  nothing rather than an error the operator cannot act on. */
export async function getCanonicalProfile(
  marketId: number, brandId: number,
): Promise<CanonicalProfile | null> {
  const res = await fetch(
    `${BASE}/markets/${marketId}/vendors/${brandId}/profile`,
    { credentials: 'include' });
  if (res.status === 404) return null;
  return jsonOrThrow(res, 'canonical profile');
}

/** Per-country vendor counts and what is disclosed about funding.
 *  `total_musd` is null — never 0 — where no vendor has published an amount. */
export interface MarketGeographyCountry {
  country: string;
  vendors: number;
  vendors_with_amount: number;
  not_disclosed: number;
  status_unknown: number;
  total_musd: number | null;
  largest_musd: number | null;
  funding_coverage: number;
  staff: number | null;
}

export interface MarketGeography {
  countries: MarketGeographyCountry[];
  vendors_placed: number;
  vendors_total: number;
  /** Vendors with no resolved country. A map that drops rows quietly lies. */
  vendors_without_country: number;
  countries_with_no_disclosed_funding: string[];
}

export async function getMarketGeography(
  marketId: number,
): Promise<MarketGeography | null> {
  const res = await fetch(`${BASE}/markets/${marketId}/geography`,
                          { credentials: 'include' });
  if (res.status === 404) return null;   // entity layer switched off
  return jsonOrThrow(res, 'market geography');
}

/** One vendor against its market on one metric (spec 4.16).
 *
 *  `vendor_value` is null when the vendor was not measured, which is not the
 *  same as zero and must never be plotted as one — `vendor_unmeasured_because`
 *  says which source is missing. `suppressed` means the market itself had too
 *  few measured peers to compare against, so the aggregates are absent rather
 *  than computed from a cohort too small to mean anything. */
export interface VendorBenchmark {
  metric: { key: string; label: string; unit: string;
            window: 'period' | 'as_of'; as_of_note?: string };
  vendor_id: number;
  vendor: string | null;
  vendor_value: number | null;
  vendor_unmeasured_because: string | null;
  eligible_count: number;
  measured_count: number;
  market_peer_count: number;
  collection: { state: string; label?: string; [k: string]: any };
  as_of: string | null;
  top_peer_count: number;
  top_label: string | null;
  market_median: number | null;
  market_average: number | null;
  top_median: number | null;
  top_average: number | null;
  top_q1: number | null;
  top_q3: number | null;
  vendor_percentile: number | null;
  /** Measured vendors sharing the vendor's exact value, itself included. */
  tied_count?: number | null;
  delta_from_market_median: number | null;
  percentage_delta_from_market_median: number | null;
  delta_from_market_average: number | null;
  delta_from_top_median: number | null;
  percentage_delta_from_top_median: number | null;
  suppressed: boolean;
  degraded: boolean;
  notes: string[];
  /** Only present for a caller entitled to the whole market. */
  cohort?: { brand_id: number; vendor: string | null; value: number }[];
}

export interface VendorBenchmarks {
  market_id: number;
  vendor_id: number;
  vendor: string | null;
  period_days: number;
  cohort_named: boolean;
  metrics: VendorBenchmark[];
  note: string;
}

export async function getVendorBenchmarks(
  marketId: number, brandId: number, days = 30, metrics?: string[],
): Promise<VendorBenchmarks> {
  const q = new URLSearchParams({ days: String(days) });
  if (metrics?.length) q.set('metrics', metrics.join(','));
  return jsonOrThrow(await fetch(
    `${BASE}/markets/${marketId}/vendors/${brandId}/benchmarks?${q}`,
    { credentials: 'include' }), 'vendor benchmarks');
}

// ---------------------------------------------------------------------------
// Findings (spec §4.2): deduplicated market changes with their evidence
// ---------------------------------------------------------------------------

export interface FindingVendor {
  brand_id: number;
  vendor: string;
  relation: string;
}

export interface FindingEvidence {
  excerpt: string | null;
  uri: string | null;
  [k: string]: unknown;
}

export interface MarketFinding {
  finding_id: number;
  headline: string;
  summary: string | null;
  why_it_matters: string | null;
  materiality: 'high' | 'medium' | 'low';
  materiality_reason: string | null;
  finding_type: string;
  finding_subtype: string | null;
  theme: string;
  /** confirmed, corroborated, watch or dismissed. */
  status: string;
  /** vendor_claim, single_source, corroborated … — who is saying this. */
  corroboration: string;
  confidence: number | null;
  review_state: string;
  vendors: FindingVendor[];
  occurred_at: string | null;
  date_precision: string;
  first_observed_at: string | null;
  last_updated_at: string | null;
  independent_source_count: number;
  non_vendor_source_count: number;
  vendor_voiced: boolean;
  self_reportable: boolean;
  evidence_count: number;
  source_platforms: string[];
  strongest_evidence: FindingEvidence | null;
  has_contradiction: boolean;
  limitations: string[];
  attributes: Record<string, unknown>;
  is_new_in_period: boolean;
}

export interface MarketFindings {
  data: MarketFinding[];
  /** The few that deserve attention now; never a low-materiality watch item. */
  executive: MarketFinding[];
  by_theme: Record<string, MarketFinding[]>;
  watch_items: MarketFinding[];
  meta: {
    metric: MetricMeta;
    pagination?: { page?: number; page_size?: number; total?: number; [k: string]: unknown };
    synthesis?: { state: string; detail: string | null; evidence_items?: number };
    counts?: Record<string, unknown>;
    themes?: string[];
    [k: string]: unknown;
  };
}

export async function getMarketFindings(
  marketId: number,
  opts: { days?: number; theme?: string; status?: string; materiality?: string;
          sort?: string; page?: number; pageSize?: number } = {},
): Promise<MarketFindings> {
  const params = new URLSearchParams();
  if (opts.days) params.set('days', String(opts.days));
  if (opts.theme) params.set('theme', opts.theme);
  if (opts.status) params.set('status', opts.status);
  if (opts.materiality) params.set('materiality', opts.materiality);
  if (opts.sort) params.set('sort', opts.sort);
  if (opts.page) params.set('page', String(opts.page));
  if (opts.pageSize) params.set('page_size', String(opts.pageSize));
  return jsonOrThrow(
    await fetch(`${BASE}/markets/${marketId}/findings?${params}`,
      { credentials: 'include' }), 'Failed to load findings');
}

// ---- Analyst feeds: the analyst firms' public pages read for the market ----

export interface AnalystFeed { firm: string; url: string; domain?: string }

export async function getAnalystFeeds(
  marketId: number,
): Promise<{ feeds: AnalystFeed[]; defaults: boolean }> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/analyst-feeds`,
    { credentials: 'include' }), 'Failed to load the analyst feeds');
}

/** Replace the list; the feeds are registered with the RSS monitor at once. */
export async function putAnalystFeeds(
  marketId: number, feeds: { firm: string; url: string }[],
): Promise<{ feeds: AnalystFeed[]; defaults: boolean; sync: { added: number; deactivated: number; feeds: number } }> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/analyst-feeds`, {
    method: 'PUT', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ feeds }),
  }), 'Could not save the analyst feeds');
}

// ============================================================================
// Readers of the public site (app/services/market_audience.py)
// ============================================================================

export interface AudienceDay { day: string; visitors: number; page_views: number; engaged: number; clicks: number }
export interface AudienceCount { name: string; count: number; ai?: boolean; share?: number | null }
/** A sponsored Featured item and how it did: confirmed front-page views while live, clicks on its link. */
export interface AudienceSponsor { id: number; title: string; sponsor: string; kind: string; url: string; clicks: number; front_page_views: number; live: boolean; ends: string | null }
export interface MarketAudience {
  days: number;
  since: string;
  /** When the first event was stored; null when nothing has been counted yet */
  counting_since: string | null;
  totals: { visitors: number; page_views: number; engaged: number; clicks: number; engaged_share: number | null; median_read_seconds: number | null };
  daily: AudienceDay[];
  sources: AudienceCount[];
  pages: AudienceCount[];
  clicks: AudienceCount[];
  /** Sponsored Featured items live in the period. Absent on older backends. */
  sponsors?: AudienceSponsor[];
  /** Visitors from the nginx log, the weekly visitor note's test. A day the
   *  logs did not cover has null. Absent on sites whose backend predates it. */
  log?: {
    first_day: string | null;
    days_with_data: number;
    totals: { visitors: number; page_views: number };
    daily: { day: string; visitors: number | null; page_views: number | null; ai_reads?: number | null; ai_referrals?: number | null; automated?: number | null }[];
    sources: AudienceCount[];
    pages: AudienceCount[];
    /** Who connects from where (mm_042), over the days that have it. Automated
     *  visits (cloud and hosting networks, China and Hong Kong) are left out of
     *  visitors and counted here. Absent on older backends. */
    networks?: {
      days: number;
      people: number;
      automated: number;
      automated_by: AudienceCount[];
      regions: AudienceCount[];
      countries: AudienceCount[];
      business: { work_network: number; work_network_share: number | null; desktop: number; desktop_share: number | null; mobile: number; weekday_share: number | null };
    };
    /** referrals: people who clicked through from an AI assistant. reads:
     *  pages an assistant fetched because a person asked it something.
     *  index: pages AI search engines fetched for their index. */
    ai?: {
      referrals: number; referrals_by: AudienceCount[];
      reads: number; reads_by: AudienceCount[];
      index: number; index_by: AudienceCount[];
    };
  };
}

export async function getAudience(marketId: number, days: number): Promise<MarketAudience> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/audience?days=${days}`,
    { credentials: 'include' }), 'Failed to load readers');
}

export function audienceCsvUrl(marketId: number, days: number): string {
  return `${BASE}/markets/${marketId}/audience?days=${days}&fmt=csv`;
}

export function audienceHtmlUrl(marketId: number, days: number): string {
  return `${BASE}/markets/${marketId}/audience?days=${days}&fmt=html`;
}

// ---------------------------------------------------------------------------
// Suspected seeding (admin only). docs/SPEC_reddit_seeding_detection.md
// ---------------------------------------------------------------------------

export interface SeedingPost {
  uri: string; author: string; subreddit: string; time: string | null; title: string;
  vendors: string[]; likes: number | null; has_market_row: boolean; hidden?: boolean;
}

export interface SeedingCitation { kind: string; id: number; label: string; at: string | null; cited: string[] }

export interface SeedingGroup {
  group_key: string;
  grade: 'probable' | 'possible';
  post_points: number;
  first_post: string | null;
  last_post: string | null;
  authors: string[];
  subreddits: string[];
  seed_posts: SeedingPost[];
  context_posts: SeedingPost[];
  post_signals: {
    P1: boolean; P2: boolean; 'P2+': boolean; P3: boolean; P4: boolean;
    P4_status: boolean | string; P5: boolean | string;
    anchors: string[]; anchors_outside_burst: string[];
    vendor_counts: Record<string, number>;
    vendor_swaps: { earlier: string; later: string; later_author: string; dropped: string[]; added: string[]; score: number }[];
    copies: { a: string; b: string; score: number; authors: string[] }[];
    bursts: { vendor: string; start: string; posts: string[]; authors: string[]; subreddits: string[] }[];
    P4_evidence: { uri: string; vendor: string; phrases: string[] }[];
  };
  account_signals: {
    A1: boolean; A1_status: boolean | string; A2: boolean; A3: boolean; A4: boolean;
    created: Record<string, string>; wave: string[]; dated: number; young: string[];
    missing_accounts: string[]; default_or_garbled: string[]; not_looked_up: string[];
  };
  dismissed?: { id: number; by: string | null; reason: string; at: string };
  dismissed_earlier?: { id: number; by: string | null; reason: string; at: string };
  citations?: SeedingCitation[];
}

export interface SeedingRun {
  run: { id: number; run_at: string; window_days: number; posts_scanned: number; excluded_count: number;
         restored_count: number; lookups_made: number; lookups_left: number; wrote: boolean; error: string | null } | null;
  groups: SeedingGroup[];
  excluded_now?: number;
  write_enabled: boolean;
}

/** The latest seeding run, or null when the viewer is not an admin. */
export async function getSeeding(marketId: number): Promise<SeedingRun | null> {
  const res = await fetch(`${BASE}/markets/${marketId}/seeding`, { credentials: 'include' });
  if (res.status === 403 || res.status === 401) return null;
  return jsonOrThrow(res, 'Failed to load suspected seeding');
}

export async function dismissSeedingGroup(
  marketId: number, groupKey: string, reason: string,
): Promise<{ group_key: string; restored: number }> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/seeding/${groupKey}/dismiss`, {
    method: 'POST', credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ reason }),
  }), 'Failed to dismiss the group');
}

// ============================================================================
// Held posts: what the bot checks kept back from the public forms
// ============================================================================

export interface HeldPost {
  kind: 'tip' | 'vendor' | 'request';
  id: number;
  created_at: string;
  spam_reason: string;
  ip: string | null;
  user_agent: string | null;
  notified: boolean;
  link: string | null;
  note: string | null;
  email: string | null;
  name: string | null;
  company: string | null;
  title: string | null;
  label: string;
}

export async function getHeldPosts(marketId: number): Promise<HeldPost[]> {
  const data = await jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/held-posts`,
    { credentials: 'include' }), 'Failed to load held posts');
  return data.items as HeldPost[];
}

export async function releaseHeldPost(marketId: number, kind: HeldPost['kind'], id: number): Promise<{ mailed: boolean }> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/held-posts/${kind}/${id}/release`,
    { method: 'POST', credentials: 'include' }), 'Failed to release the post');
}

export async function deleteHeldPost(marketId: number, kind: HeldPost['kind'], id: number): Promise<void> {
  await jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/held-posts/${kind}/${id}`,
    { method: 'DELETE', credentials: 'include' }), 'Failed to delete the post');
}

// ============================================================================
// News tips: links readers sent through the public form
// ============================================================================

export interface NewsTip {
  id: number;
  created_at: string;
  url: string;
  note: string | null;
  email: string | null;
  status: 'new' | 'accepted' | 'declined';
  article_uri: string | null;
  handled_at: string | null;
  handled_by: string | null;
  outcome: {
    already_held?: boolean;
    reading?: boolean;
    error?: string | null;
    events?: { id: number; title: string; status: string }[];
  } | null;
  review_verdict: string | null;
  review_kind: string | null;
  review_headline: string | null;
}

export async function getNewsTips(marketId: number): Promise<NewsTip[]> {
  const data = await jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/news-tips`,
    { credentials: 'include' }), 'Failed to load news tips');
  return data.items as NewsTip[];
}

export async function acceptNewsTip(marketId: number, id: number): Promise<{ uri: string; already_held: boolean; read: boolean }> {
  return jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/news-tips/${id}/accept`,
    { method: 'POST', credentials: 'include' }), 'Failed to accept the tip');
}

export async function declineNewsTip(marketId: number, id: number): Promise<void> {
  await jsonOrThrow(await fetch(`${BASE}/markets/${marketId}/news-tips/${id}/decline`,
    { method: 'POST', credentials: 'include' }), 'Failed to decline the tip');
}
