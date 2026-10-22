import { useEffect, useState } from 'react';
import { Banner, EmptyState, Grid, LineChart, Panel, Skeleton, Stack, Stat, Table, Text, TextLink } from '@aunoo/ui';
import { audienceCsvUrl, getAudience, type AudienceCount, type MarketAudience } from '@monolith/marketMonitorApi';
import { errorText } from '../../../shell';
import type { MmContext } from '../context';

/*
 * Readers of the market's public site, for sponsors (app/services/market_audience.py). Only what a
 * person did is counted: a view needs a visible tab, a real input event and 1.5 s of visible time,
 * so crawlers and scanners that only fetch the page are left out. A visitor is counted once a day.
 */

function scale(values: number[]): { domain: [number, number]; ticks: number[] } {
  const max = Math.max(1, ...values);
  const step = Math.max(1, Math.ceil(max / 4 / Math.pow(10, Math.floor(Math.log10(max / 4 || 1)))) * Math.pow(10, Math.floor(Math.log10(max / 4 || 1))));
  const top = Math.ceil(max / step) * step;
  const ticks: number[] = [];
  for (let t = 0; t <= top; t += step) ticks.push(t);
  return { domain: [0, top], ticks };
}

function seconds(s: number | null): string {
  if (s === null) return '—';
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
}

function CountTable({ caption, rows, header }: { caption: string; rows: AudienceCount[]; header: string }) {
  if (!rows.length) return <Text variant="caption">Nothing yet.</Text>;
  return (
    <Table
      caption={caption}
      hideCaption
      rows={rows}
      rowKey={(r) => r.name}
      columns={[
        { key: 'name', header, rowHeader: true, wrap: true },
        { key: 'count', header: 'Count', align: 'end', render: (r) => r.count.toLocaleString() },
      ]}
    />
  );
}

export function Readers(ctx: MmContext) {
  const { marketId, market, periodDays } = ctx;
  const [data, setData] = useState<MarketAudience | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    setData(null);
    getAudience(marketId, periodDays).then((r) => live && setData(r), (e) => live && setError(errorText(e)));
    return () => {
      live = false;
    };
  }, [marketId, periodDays]);

  if (error) return <Banner tone="error" title="Readers didn’t load" description={error} />;
  if (!data) return <Skeleton variant="block" size="card" />;
  if (!market.is_public && !data.counting_since && !data.log?.first_day) {
    return <EmptyState icon="Users" title="This market has no public site">Readers are counted on a market’s public pages only.</EmptyState>;
  }
  const t = data.totals;
  const log = data.log;
  const lt = log?.totals;
  const logDays = (log?.daily ?? []).filter((d) => d.visitors !== null);
  const days = logDays.length ? logDays : data.daily;
  const v = days.map((d) => d.visitors ?? 0);
  const pv = days.map((d) => d.page_views ?? 0);
  const { domain, ticks } = scale([...v, ...pv]);
  const fmt = (iso: string | null | undefined) =>
    iso ? new Date(iso).toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' }) : null;
  const since = fmt(data.counting_since);
  const logFrom = fmt(log?.first_day);
  return (
    <Stack gap="lg">
      <Text variant="caption">
        Visitors to the public site, last {data.days} days, read from the server log{logFrom ? ` (first visitor ${logFrom})` : ''}. A visitor is one address and browser on one day that opened a page in an ordinary browser and also opened a second page, came from another site, or loaded the site icon; crawlers, scripts and our own server are left out. This is the same count as the Monday visitor email.{' '}
        <TextLink href={audienceCsvUrl(marketId, periodDays)}>Daily figures (CSV)</TextLink>
      </Text>
      <Grid columns={4}>
        <Stat label="Visitors" value={lt ? lt.visitors.toLocaleString() : '—'} meta={log ? `server log, ${log.days_with_data} days` : 'server log not read yet'} />
        <Stat label="Page views" value={lt ? lt.page_views.toLocaleString() : '—'} meta="server log" />
        <Stat label="Confirmed readers" value={t.visitors.toLocaleString()} meta={since ? `page script, since ${since}` : 'page script, nothing yet'} />
        <Stat label="Engaged reads" value={t.engaged.toLocaleString()} meta={`20 seconds or half the page · ${t.clicks.toLocaleString()} outside-link clicks · median read ${seconds(t.median_read_seconds)}`} />
      </Grid>
      <Panel title="By day" description="From the server log.">
        <LineChart
          title="Visitors and page views by day"
          categories={days.map((d) => d.day.slice(5))}
          categoryLabels={days.map((d) => d.day)}
          yDomain={domain}
          yTicks={ticks}
          series={[
            { id: 'visitors', label: 'Visitors', color: 1, values: v },
            { id: 'views', label: 'Page views', color: 2, values: pv },
          ]}
        />
      </Panel>
      <Grid columns={3}>
        <Panel title="Where visitors came from" description="Server log: the referring site, once per visitor per day. No referrer means email, a chat app or a typed address.">
          <CountTable caption="Visitors by source" header="Source" rows={log?.sources ?? []} />
        </Panel>
        <Panel title="Pages opened" description="Server log: visitors who opened each page.">
          <CountTable caption="Visitors by page" header="Page" rows={log?.pages ?? []} />
        </Panel>
        <Panel title="Outside links clicked" description="Page script: clicks from our pages to other sites, for example a vendor's or a sponsor's.">
          <CountTable caption="Clicks by link" header="Link" rows={data.clicks} />
        </Panel>
      </Grid>
    </Stack>
  );
}
