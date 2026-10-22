/**
 * Readers tab: people reading the market's public site, for sponsors
 * (app/services/market_audience.py). Only what a person did is counted: a
 * view needs a visible tab, a real input event and 1.5 s of visible time, so
 * crawlers and scanners that only fetch the page are left out. A visitor is
 * counted once a day. This is the older app's copy of ui-next's Readers view.
 */

import { useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { audienceCsvUrl, getAudience, type AudienceCount, type MarketAudience } from '../../services/marketMonitorApi';

function seconds(s: number | null): string {
  if (s === null) return '—';
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
}

function Tile({ label, value, meta }: { label: string; value: string; meta?: string }) {
  return (
    <div className="rounded-lg border bg-white p-4 dark:border-gray-700 dark:bg-gray-800">
      <div className="text-xs text-slate-500 dark:text-gray-400">{label}</div>
      <div className="mt-1 text-2xl font-semibold text-slate-900 dark:text-gray-100">{value}</div>
      {meta && <div className="mt-1 text-xs text-slate-500 dark:text-gray-400">{meta}</div>}
    </div>
  );
}

function CountPanel({ title, note, header, rows }: { title: string; note: string; header: string; rows: AudienceCount[] }) {
  return (
    <div className="rounded-lg border bg-white p-4 dark:border-gray-700 dark:bg-gray-800">
      <h3 className="text-sm font-medium text-slate-900 dark:text-gray-100">{title}</h3>
      <p className="mb-2 text-xs text-slate-500 dark:text-gray-400">{note}</p>
      {rows.length === 0 ? (
        <p className="text-xs text-slate-500 dark:text-gray-400">Nothing yet.</p>
      ) : (
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs text-slate-500 dark:text-gray-400">
              <th className="py-1 font-normal">{header}</th>
              <th className="py-1 text-right font-normal">Count</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.name} className="border-t dark:border-gray-700">
                <td className="py-1 pr-2 break-all text-slate-700 dark:text-gray-300">{r.name}</td>
                <td className="py-1 text-right tabular-nums text-slate-700 dark:text-gray-300">{r.count.toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

export function MarketReadersView({ marketId, days, isPublic }: { marketId: number; days: number; isPublic: boolean }) {
  const [data, setData] = useState<MarketAudience | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    setData(null);
    setError(null);
    getAudience(marketId, days).then(
      (r) => { if (live) setData(r); },
      (e) => { if (live) setError(e instanceof Error ? e.message : String(e)); });
    return () => { live = false; };
  }, [marketId, days]);

  if (error) {
    return <div className="mt-4 rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">Readers didn’t load: {error}</div>;
  }
  if (!data) {
    return <div className="mt-6 flex items-center gap-2 text-sm text-slate-500"><Loader2 className="h-4 w-4 animate-spin" /> Loading readers…</div>;
  }
  if (!isPublic && !data.counting_since) {
    return <p className="mt-6 text-sm text-slate-500 dark:text-gray-400">This market has no public site. Readers are counted on a market’s public pages only.</p>;
  }
  const t = data.totals;
  const since = data.counting_since
    ? new Date(data.counting_since).toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' })
    : null;
  return (
    <div className="mt-4 space-y-4">
      <p className="text-xs text-slate-500 dark:text-gray-400">
        People reading the public site, last {data.days} days. A view counts only when the page is open in front of someone who has moved the mouse, typed or touched the screen, for at least 1.5 seconds, so crawlers and scanners are left out. Each visitor counts once a day, so a period's visitors are the sum of the daily counts. No cookies, IP addresses or browser details are stored.
        {since ? ` Counting started ${since}.` : ' Nothing has been counted yet.'}{' '}
        <a className="text-sky-700 underline dark:text-sky-400" href={audienceCsvUrl(marketId, days)}>Daily figures (CSV)</a>
      </p>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Tile label="Visitors" value={t.visitors.toLocaleString()} meta="counted once a day" />
        <Tile label="Page views" value={t.page_views.toLocaleString()} />
        <Tile label="Engaged reads" value={t.engaged.toLocaleString()}
              meta={t.engaged_share !== null ? `${Math.round(t.engaged_share * 100)}% of views: 20 seconds or half the page` : '20 seconds or half the page'} />
        <Tile label="Median read time" value={seconds(t.median_read_seconds)} meta={`${t.clicks.toLocaleString()} clicks on outside links`} />
      </div>
      <div className="rounded-lg border bg-white p-4 dark:border-gray-700 dark:bg-gray-800">
        <h3 className="mb-2 text-sm font-medium text-slate-900 dark:text-gray-100">By day</h3>
        <div style={{ width: '100%', height: 240 }}>
          <ResponsiveContainer>
            <LineChart data={data.daily.map((d) => ({ ...d, label: d.day.slice(5) }))}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis dataKey="label" tick={{ fontSize: 11 }} />
              <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
              <Tooltip />
              <Legend />
              <Line type="monotone" dataKey="visitors" name="Visitors" stroke="#0E7C86" dot={false} />
              <Line type="monotone" dataKey="page_views" name="Page views" stroke="#7c3aed" dot={false} />
            </LineChart>
          </ResponsiveContainer>
        </div>
      </div>
      <div className="grid gap-3 md:grid-cols-3">
        <CountPanel title="Where readers came from" header="Source" rows={data.sources}
                    note="The link's tag (utm_source) when it has one, else the referring site. Clicks between our own pages are left out." />
        <CountPanel title="Pages read" header="Page" rows={data.pages} note="Views by page." />
        <CountPanel title="Outside links clicked" header="Link" rows={data.clicks}
                    note="Clicks from our pages to other sites, for example a vendor's or a sponsor's." />
      </div>
    </div>
  );
}
