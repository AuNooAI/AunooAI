/**
 * News tips tab: links readers sent through the public form.
 * Accept fetches the link, stores it as an article in the market and has it
 * read like a collected post. Decline closes the tip and changes nothing else.
 * A tip whose link the market already holds is closed when this list loads.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { acceptNewsTip, declineNewsTip, getNewsTips, type NewsTip } from '../../services/marketMonitorApi';

function when(iso: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  return isNaN(d.getTime()) ? iso : d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}

/** What became of a handled tip, in one line. */
function result(t: NewsTip): string {
  if (t.status === 'declined') return 'Declined';
  const o = t.outcome || {};
  if (o.reading) return 'Stored. Being read now…';
  if (o.error) return `Stored, but the read failed: ${o.error}`;
  const read = t.review_verdict
    ? `Read as ${t.review_verdict}${t.review_kind ? ` (${t.review_kind})` : ''}`
    : 'Stored, not read yet';
  const events = o.events && o.events.length
    ? ` · ${o.events.length} development${o.events.length === 1 ? '' : 's'} recorded`
    : '';
  return (o.already_held ? 'Already collected. ' : '') + read + events;
}

export function MarketNewsTipsView({ marketId }: { marketId: number }) {
  const [items, setItems] = useState<NewsTip[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const timer = useRef<number | null>(null);

  const load = useCallback(() => {
    getNewsTips(marketId).then((rows) => {
      setItems(rows);
      // A just-accepted tip is read in the background; look again until it is done.
      if (timer.current) window.clearTimeout(timer.current);
      if (rows.some((r) => r.outcome?.reading)) timer.current = window.setTimeout(load, 8000);
    }).catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, [marketId]);

  useEffect(() => {
    setItems(null); setError(null); load();
    return () => { if (timer.current) window.clearTimeout(timer.current); };
  }, [load]);

  const act = async (t: NewsTip, what: 'accept' | 'decline') => {
    setBusy(t.id); setError(null);
    try {
      if (what === 'accept') await acceptNewsTip(marketId, t.id);
      else await declineNewsTip(marketId, t.id);
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  const open = (items || []).filter((t) => t.status === 'new');
  const handled = (items || []).filter((t) => t.status !== 'new');

  const table = (rows: NewsTip[], isOpen: boolean) => (
    <div className="overflow-x-auto rounded-lg border bg-white dark:border-gray-700 dark:bg-gray-800">
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-xs text-slate-500 dark:text-gray-400">
            <th className="px-3 py-2 font-normal">Sent</th>
            <th className="px-3 py-2 font-normal">From</th>
            <th className="px-3 py-2 font-normal">Link and note</th>
            <th className="px-3 py-2 font-normal">{isOpen ? '' : 'What happened'}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((t) => (
            <tr key={t.id} className="border-t align-top dark:border-gray-700">
              <td className="whitespace-nowrap px-3 py-2 text-slate-700 dark:text-gray-300">{when(t.created_at)}</td>
              <td className="px-3 py-2 break-all text-slate-700 dark:text-gray-300">{t.email || '—'}</td>
              <td className="px-3 py-2 break-all text-slate-700 dark:text-gray-300">
                <div><a href={t.url} target="_blank" rel="noopener noreferrer" className="underline">{t.url}</a></div>
                {t.note && <div>{t.note}</div>}
              </td>
              {isOpen ? (
                <td className="whitespace-nowrap px-3 py-2 text-right">
                  <button disabled={busy === t.id} onClick={() => act(t, 'accept')}
                    className="mr-2 rounded border px-2 py-1 text-xs hover:bg-slate-50 disabled:opacity-50 dark:border-gray-600 dark:hover:bg-gray-700">
                    {busy === t.id ? 'Fetching…' : 'Accept'}</button>
                  <button disabled={busy === t.id} onClick={() => act(t, 'decline')}
                    className="rounded border px-2 py-1 text-xs text-slate-600 hover:bg-slate-50 disabled:opacity-50 dark:border-gray-600 dark:text-gray-400 dark:hover:bg-gray-700">Decline</button>
                </td>
              ) : (
                <td className="px-3 py-2 text-slate-700 dark:text-gray-300">
                  <div>{result(t)}</div>
                  {t.review_headline && <div className="text-slate-500 dark:text-gray-400">{t.review_headline}</div>}
                  <div className="text-xs text-slate-500 dark:text-gray-400">
                    {when(t.handled_at)}{t.handled_by ? ` · ${t.handled_by === 'collection' ? 'closed automatically' : t.handled_by}` : ''}
                  </div>
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );

  return (
    <div className="space-y-3">
      <p className="text-sm text-slate-600 dark:text-gray-400">
        Links readers sent through the news-tip form. Accept fetches the page, adds it to this market and has
        it read like a collected post, so it can become a development on the page. Decline closes the tip.
        A tip whose link we have already collected is closed automatically.
      </p>
      {error && <p className="text-sm text-red-600">{error}</p>}
      {items === null && !error && (
        <div className="flex items-center gap-2 text-sm text-slate-500"><Loader2 className="h-4 w-4 animate-spin" /> Loading…</div>
      )}
      {items !== null && open.length === 0 && (
        <p className="text-sm text-slate-500 dark:text-gray-400">No open tips.</p>
      )}
      {open.length > 0 && table(open, true)}
      {handled.length > 0 && (
        <>
          <h3 className="pt-2 text-sm font-medium text-slate-800 dark:text-gray-200">Handled in the last 30 days</h3>
          {table(handled, false)}
        </>
      )}
    </div>
  );
}
