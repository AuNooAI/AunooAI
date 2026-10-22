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
  if (!market.is_public && !data.counting_since) {
    return <EmptyState icon="Users" title="This market has no public site">Readers are counted on a market’s public pages only.</EmptyState>;
  }
  const t = data.totals;
  const v = data.daily.map((d) => d.visitors);
  const pv = data.daily.map((d) => d.page_views);
  const { domain, ticks } = scale([...v, ...pv]);
  const since = data.counting_since ? new Date(data.counting_since).toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' }) : null;
  return (
    <Stack gap="lg">
      <Text variant="caption">
        People reading the public site, last {data.days} days. A view counts only when the page is open in front of someone who has moved the mouse, typed or touched the screen, for at least 1.5 seconds, so crawlers and scanners are left out. Each visitor counts once a day, so a period's visitors are the sum of the daily counts. No cookies, IP addresses or browser details are stored.
        {since ? ` Counting started ${since}.` : ' Nothing has been counted yet.'}{' '}
        <TextLink href={audienceCsvUrl(marketId, periodDays)}>Daily figures (CSV)</TextLink>
      </Text>
      <Grid columns={4}>
        <Stat label="Visitors" value={t.visitors.toLocaleString()} meta="counted once a day" />
        <Stat label="Page views" value={t.page_views.toLocaleString()} />
        <Stat label="Engaged reads" value={t.engaged.toLocaleString()} meta={t.engaged_share !== null ? `${Math.round(t.engaged_share * 100)}% of views: 20 seconds or half the page` : '20 seconds or half the page'} />
        <Stat label="Median read time" value={seconds(t.median_read_seconds)} meta={`${t.clicks.toLocaleString()} clicks on outside links`} />
      </Grid>
      <Panel title="By day">
        <LineChart
          title="Visitors and page views by day"
          categories={data.daily.map((d) => d.day.slice(5))}
          categoryLabels={data.daily.map((d) => d.day)}
          yDomain={domain}
          yTicks={ticks}
          series={[
            { id: 'visitors', label: 'Visitors', color: 1, values: v },
            { id: 'views', label: 'Page views', color: 2, values: pv },
          ]}
        />
      </Panel>
      <Grid columns={3}>
        <Panel title="Where readers came from" description="The link's tag (utm_source) when it has one, else the referring site. Clicks between our own pages are left out.">
          <CountTable caption="Views by source" header="Source" rows={data.sources} />
        </Panel>
        <Panel title="Pages read" description="Views by page.">
          <CountTable caption="Views by page" header="Page" rows={data.pages} />
        </Panel>
        <Panel title="Outside links clicked" description="Clicks from our pages to other sites, for example a vendor's or a sponsor's.">
          <CountTable caption="Clicks by link" header="Link" rows={data.clicks} />
        </Panel>
      </Grid>
    </Stack>
  );
}
