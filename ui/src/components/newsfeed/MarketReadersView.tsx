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
import { audienceCsvUrl, audienceHtmlUrl, getAudience, type AudienceCount, type MarketAudience } from '../../services/marketMonitorApi';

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
  if (!isPublic && !data.counting_since && !data.log?.first_day) {
    return <p className="mt-6 text-sm text-slate-500 dark:text-gray-400">This market has no public site. Readers are counted on a market’s public pages only.</p>;
  }
  const t = data.totals;
  const log = data.log;
  const lt = log?.totals;
  const logDays = (log?.daily ?? []).filter((d) => d.visitors !== null);
  const chartDays = logDays.length ? logDays : data.daily;
  const fmt = (iso: string | null | undefined) =>
    iso ? new Date(iso).toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' }) : null;
  const since = fmt(data.counting_since);
  const logFrom = fmt(log?.first_day);
  return (
    <div className="mt-4 space-y-4">
      <p className="text-xs text-slate-500 dark:text-gray-400">
        Visitors to the public site, last {data.days} days, read from the server log{logFrom ? ` (first visitor ${logFrom})` : ''}. A visitor is one address and browser on one day that opened a page in an ordinary browser and also opened a second page, came from another site, or loaded the site icon; crawlers, scripts and our own server are left out.{' '}
        Download for a sponsor:{' '}
        <a className="text-sky-700 underline dark:text-sky-400" href={audienceHtmlUrl(marketId, data.days)}>report (HTML)</a>{' · '}
        <a className="text-sky-700 underline dark:text-sky-400" href={audienceCsvUrl(marketId, data.days)}>daily figures (CSV)</a>
      </p>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Tile label="Visitors" value={lt ? lt.visitors.toLocaleString() : '—'} meta={log ? `server log, ${log.days_with_data} days` : 'server log not read yet'} />
        <Tile label="Page views" value={lt ? lt.page_views.toLocaleString() : '—'} meta="server log" />
        <Tile label="Confirmed readers" value={t.visitors.toLocaleString()} meta={since ? `page script, since ${since}` : 'page script, nothing yet'} />
        <Tile label="Engaged reads" value={t.engaged.toLocaleString()}
              meta={`20 seconds or half the page · ${t.clicks.toLocaleString()} outside-link clicks · median read ${seconds(t.median_read_seconds)}`} />
      </div>
      <div className="rounded-lg border bg-white p-4 dark:border-gray-700 dark:bg-gray-800">
        <h3 className="mb-2 text-sm font-medium text-slate-900 dark:text-gray-100">By day <span className="font-normal text-slate-500">(server log)</span></h3>
        <div style={{ width: '100%', height: 240 }}>
          <ResponsiveContainer>
            <LineChart data={chartDays.map((d) => ({ ...d, label: d.day.slice(5) }))}>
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
      {log?.ai && (
        <div className="rounded-lg border bg-white p-4 dark:border-gray-700 dark:bg-gray-800">
          <h3 className="text-sm font-medium text-slate-900 dark:text-gray-100">AI</h3>
          <p className="mb-3 text-xs text-slate-500 dark:text-gray-400">From the server log. People who clicked through from an AI assistant; pages an assistant read because someone asked it a question; and pages AI search engines read for their index. Claude Code reads may include our own work.</p>
          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            <Tile label="Visitors from AI" value={log.ai.referrals.toLocaleString()} meta="clicked through from ChatGPT, Claude, Perplexity and others" />
            <Tile label="AI assistant reads" value={log.ai.reads.toLocaleString()} meta="an assistant read a page because a person asked" />
            <Tile label="AI search indexing" value={log.ai.index.toLocaleString()} meta="pages read for an AI search index" />
            <CountPanel title="Clicked through from" header="Assistant" rows={log.ai.referrals_by} note="Visitors per assistant." />
            <CountPanel title="Read by" header="Assistant" rows={log.ai.reads_by} note="Pages read per assistant." />
            <CountPanel title="Indexed by" header="Search engine" rows={log.ai.index_by} note="Pages read per AI search engine." />
          </div>
        </div>
      )}
      <div className="grid gap-3 md:grid-cols-3">
        <CountPanel title="Where visitors came from" header="Source" rows={(log?.sources ?? []).map((r) => (r.ai ? { ...r, name: `${r.name} (AI)` } : r))}
                    note="Server log: the referring site, once per visitor per day. No referrer means email, a chat app or a typed address." />
        <CountPanel title="Pages opened" header="Page" rows={log?.pages ?? []} note="Server log: visitors who opened each page." />
        <CountPanel title="Outside links clicked" header="Link" rows={data.clicks}
                    note="Page script: clicks from our pages to other sites, for example a vendor's or a sponsor's." />
      </div>
    </div>
  );
}
