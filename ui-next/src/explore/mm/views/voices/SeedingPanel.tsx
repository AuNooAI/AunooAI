import { useCallback, useEffect, useState } from 'react';
import {
  Banner, Button, Chip, Collapsible, CollapsibleContent, CollapsibleTrigger, Icon, Panel, Stack, Text, TextArea, TextLink,
} from '@aunoo/ui';
import { dismissSeedingGroup, getSeeding, type SeedingGroup, type SeedingPost, type SeedingRun } from '@monolith/marketMonitorApi';
import { errorText } from '../../../../shell';

/*
 * Suspected seeding: groups of Reddit posts that look coordinated, from the daily detector
 * (docs/SPEC_reddit_seeding_detection.md). Admin-only: the route answers 403 to anyone else, and the
 * panel then renders nothing. A group names accounts and vendors, which is a claim about them, so the
 * panel shows the evidence and never labels a vendor as the one who gained.
 */

const HELP: [string, string][] = [
  ['P1 Burst', 'At least three accounts named the same vendor within six hours, in at least two subreddits.'],
  ['P2 Copy', 'Two accounts posted near-copies of the same text (at least half their words shared), with vendor names ignored.'],
  ['P2+ Repeated copy', 'At least two copy pairs involving at least three accounts. Counts as two points.'],
  ['P3 Anchor outside the burst', 'One vendor is named in most of the group’s vendor-naming posts, and also in a post outside any burst.'],
  ['P4 Vendor copy', 'A post shares several rare phrases with that vendor’s own posts or web pages.'],
  ['P5 Low engagement', 'The posts got fewer upvotes than usual for their subreddits. Evidence only.'],
  ['A1 Creation wave', 'At least three of the accounts, and at least half of those with a known date, were created within 21 days.'],
  ['A2 Young accounts', 'At least half the dated accounts were under a year old. Evidence only: this is common in these subreddits.'],
  ['A3 Missing account', 'Reddit no longer has the account. Evidence only.'],
  ['A4 Default or garbled handle', 'Reddit’s suggested name pattern, or five consonants in a row. Evidence only.'],
];

function date(s: string | null | undefined) {
  return (s ?? '').slice(0, 10) || '—';
}

function yes(v: unknown) {
  return v === true;
}

function PostList({ posts }: { posts: SeedingPost[] }) {
  return (
    <Stack gap="sm">
      {posts.map((p) => (
        <Text key={p.uri} variant="caption">
          <TextLink href={p.uri} external>{p.title || p.uri}</TextLink>
          {` — u/${p.author}, r/${p.subreddit}, ${date(p.time)}`}
          {p.hidden ? ' (already hidden from readers)' : ''}
          {!p.has_market_row ? ' (not in the market’s posts)' : ''}
        </Text>
      ))}
    </Stack>
  );
}

function GroupCard({ g, onDismiss }: { g: SeedingGroup; onDismiss: (g: SeedingGroup) => void }) {
  const ps = g.post_signals;
  const acc = g.account_signals;
  const signals: [string, boolean, string][] = [
    ['P1', yes(ps.P1), ps.bursts.map((b) => `${b.start.slice(0, 16).replace('T', ' ')} UTC: ${b.authors.length} accounts named ${b.vendor} in ${b.subreddits.map((s) => `r/${s}`).join(', ')}`).join('; ')],
    [ps['P2+'] ? 'P2+' : 'P2', yes(ps['P2+']) || yes(ps.P2), ps.copies.map((c) => `${c.authors.join(' / ')} (${Math.round(c.score * 100)}% shared words)`).join('; ')],
    ['P3', yes(ps.P3), ps.anchors_outside_burst.join(', ')],
    ['P4', yes(ps.P4), ps.P4_status === 'not measurable' ? 'not measurable: no own content stored for the vendor' : ps.P4_evidence.map((e) => `${e.vendor}: “${e.phrases.join('”, “')}”`).join('; ')],
    ['P5', yes(ps.P5), typeof ps.P5 === 'string' ? ps.P5 : ''],
    ['A1', yes(acc.A1), acc.A1_status === 'not measurable' ? `not measurable: ${acc.dated} of ${g.authors.length} accounts have a creation date` : acc.wave.length ? `created ${acc.wave.join(', ')}` : ''],
    ['A2', yes(acc.A2), acc.young.join(', ')],
    ['A3', yes(acc.A3), acc.missing_accounts.join(', ')],
    ['A4', yes(acc.A4), acc.default_or_garbled.join(', ')],
  ];
  const vendors = Object.entries(ps.vendor_counts);
  return (
    <Panel
      title={`${g.grade === 'probable' ? 'Probable' : 'Possible'}: ${g.authors.length} accounts, ${g.seed_posts.length} posts, ${date(g.first_post)} to ${date(g.last_post)}`}
      headingLevel={4}
      headerAside={g.dismissed ? <Chip tone="muted" size="sm">Dismissed</Chip> : (
        <Button variant="secondary" size="sm" iconStart={<Icon name="X" size="sm" />} onClick={() => onDismiss(g)}>Dismiss</Button>
      )}
    >
      <Stack gap="md">
        {g.dismissed && <Banner tone="info" title={`Dismissed ${date(g.dismissed.at)}${g.dismissed.by ? ` by ${g.dismissed.by}` : ''}`} description={g.dismissed.reason} />}
        {g.dismissed_earlier && <Banner tone="warning" title="Dismissed earlier, then gained an account" description={`Dismissed ${date(g.dismissed_earlier.at)}: ${g.dismissed_earlier.reason}. The group now includes an account the dismissal did not cover, so it is graded again.`} />}
        <Text variant="caption">
          {`Accounts: ${g.authors.map((a) => `u/${a}${acc.created[a] ? ` (created ${acc.created[a]})` : ''}`).join(', ')}`}
        </Text>
        <Text variant="caption">{`Subreddits: ${g.subreddits.map((s) => `r/${s}`).join(', ')}`}</Text>
        {vendors.length > 0 && (
          <Stack direction="row" gap="sm">
            <Text as="span" variant="caption">Vendors named:</Text>
            {vendors.map(([v, n]) => <Chip key={v} tone="neutral" size="sm">{`${v} (${n})`}</Chip>)}
          </Stack>
        )}
        {ps.vendor_swaps.map((s) => (
          <Text key={s.later} variant="caption">{`Vendor swap in a copy: ${s.dropped.join(', ')} → ${s.added.join(', ')} (u/${s.later_author})`}</Text>
        ))}
        <Stack gap="sm">
          {signals.filter(([, on, ev]) => on || ev).map(([name, on, ev]) => (
            <Text key={name} variant="caption">{`${on ? '✓' : '–'} ${name}${ev ? `: ${ev}` : ''}`}</Text>
          ))}
        </Stack>
        {g.citations && g.citations.length > 0 && (
          <Banner tone="warning" title="Published pieces that cite these posts" description={g.citations.map((c) => `${c.label} (${date(c.at)})`).join('; ')} />
        )}
        <Collapsible>
          <CollapsibleTrigger variant="ghost" size="sm">{`Posts (${g.seed_posts.length} in the group, ${g.context_posts.length} other posts by these accounts)`}</CollapsibleTrigger>
          <CollapsibleContent>
            <Stack gap="sm">
              <PostList posts={g.seed_posts} />
              {g.context_posts.length > 0 && <Text variant="hint">Other posts by these accounts (evidence only, not excluded):</Text>}
              <PostList posts={g.context_posts} />
            </Stack>
          </CollapsibleContent>
        </Collapsible>
      </Stack>
    </Panel>
  );
}

export function SeedingPanel({ marketId }: { marketId: number }) {
  const [data, setData] = useState<SeedingRun | null | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const [dismissing, setDismissing] = useState<SeedingGroup | null>(null);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  const load = useCallback(() => getSeeding(marketId).then(setData, (e) => setError(errorText(e))), [marketId]);
  useEffect(() => {
    setData(undefined);
    setError(null);
    void load();
  }, [load]);

  if (data === null) return null; // not an admin
  if (data === undefined && !error) return null;

  const submit = async () => {
    if (!dismissing || !reason.trim()) return;
    setBusy(true);
    try {
      const r = await dismissSeedingGroup(marketId, dismissing.group_key, reason.trim());
      setNote(`Dismissed. ${r.restored} posts got their earlier verdicts back.`);
      setDismissing(null);
      setReason('');
      await load();
    } catch (e) {
      setNote(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const run = data?.run;
  return (
    <Panel
      title="Suspected seeding (admins only)"
      headingLevel={3}
      description="Groups of Reddit posts that look coordinated: copies across accounts, bursts naming one vendor, accounts created close together. This shows coordination patterns, not who wrote the posts or why."
    >
      <Stack gap="md">
        {error && <Banner tone="error" title="Couldn’t load suspected seeding" description={error} />}
        {run && (
          <Text variant="caption">
            {`Last run ${date(run.run_at)}: ${run.posts_scanned} Reddit posts over ${run.window_days} days. `}
            {data?.write_enabled
              ? `Posts of probable groups are left out of the market’s pages (${data.excluded_now ?? 0} now).`
              : 'Exclusion is off on this site: groups are shown here only.'}
            {run.lookups_left ? ` ${run.lookups_left} accounts are waiting for a creation-date lookup.` : ''}
          </Text>
        )}
        {run?.error && <Banner tone="error" title="The last run failed" description={run.error} />}
        {data && !run && <Text variant="caption">The detector has not run for this market yet.</Text>}
        {data && run && data.groups.length === 0 && <Text variant="caption">No group found in the last run.</Text>}
        {note && <Banner tone="info" title="Suspected seeding" description={note} />}
        {dismissing && (
          <Stack gap="sm">
            <TextArea label={`Why dismiss the group of ${dismissing.authors.length} accounts?`} value={reason} onChange={setReason} rows={3} placeholder="For example: these are colleagues sharing the same announcement." />
            <Stack direction="row" gap="sm">
              <Button busy={busy} disabled={!reason.trim()} onClick={() => void submit()}>Dismiss the group</Button>
              <Button variant="secondary" onClick={() => setDismissing(null)}>Cancel</Button>
            </Stack>
            <Text variant="hint">Dismissing gives the group’s posts their earlier verdicts back at once. Later runs leave them alone unless the group gains a new account.</Text>
          </Stack>
        )}
        {data?.groups.map((g) => <GroupCard key={g.group_key} g={g} onDismiss={(x) => { setDismissing(x); setReason(''); }} />)}
        <Collapsible>
          <CollapsibleTrigger variant="ghost" size="sm">What the signals mean</CollapsibleTrigger>
          <CollapsibleContent>
            <Stack gap="sm">
              {HELP.map(([k, v]) => <Text key={k} variant="caption">{`${k}: ${v}`}</Text>)}
              <Text variant="hint">Probable needs A1 and at least two points from P1–P4. Possible needs A1 and one point, or two points without A1. Only probable groups are left out of the market’s pages.</Text>
            </Stack>
          </CollapsibleContent>
        </Collapsible>
      </Stack>
    </Panel>
  );
}
