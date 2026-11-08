/**
 * Held posts tab: what the bot checks on the public forms kept back
 * (market_contact.spam_reason). A held row was stored and never mailed.
 * Release sends the editors the mail it would have had and clears the
 * reason; Delete removes the row.
 */

import { useCallback, useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { deleteHeldPost, getHeldPosts, releaseHeldPost, type HeldPost } from '../../services/marketMonitorApi';

function who(p: HeldPost): string {
  return [p.name, p.title, p.company, p.email].filter(Boolean).join(' · ') || '—';
}

function when(iso: string): string {
  const d = new Date(iso);
  return isNaN(d.getTime()) ? iso : d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}

export function MarketHeldPostsView({ marketId }: { marketId: number }) {
  const [items, setItems] = useState<HeldPost[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(() => {
    setError(null);
    getHeldPosts(marketId).then(setItems).catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, [marketId]);

  useEffect(() => { setItems(null); load(); }, [load]);

  const act = async (p: HeldPost, what: 'release' | 'delete') => {
    const key = `${p.kind}:${p.id}`;
    if (what === 'delete' && !window.confirm(`Delete this ${p.label.toLowerCase()} for good?`)) return;
    setBusy(key); setNotice(null);
    try {
      if (what === 'release') {
        const r = await releaseHeldPost(marketId, p.kind, p.id);
        setNotice(r.mailed ? 'Released and mailed to the editors.' : 'Released. No mail went out (mail is not configured here).');
      } else {
        await deleteHeldPost(marketId, p.kind, p.id);
      }
      setItems((cur) => (cur || []).filter((x) => !(x.kind === p.kind && x.id === p.id)));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-3">
      <p className="text-sm text-slate-600 dark:text-gray-400">
        Posts to the public forms (news tip, missing vendor, trial, data access, advisory) that the bot
        checks kept back: a hidden field filled, a Tor exit address, sent within seconds of loading the page,
        random-letter text, or a dotted Gmail address. Nothing here was mailed. Release one if a person wrote
        it; the editors then get the mail it would have had.
      </p>
      {error && <p className="text-sm text-red-600">{error}</p>}
      {notice && <p className="text-sm text-emerald-700 dark:text-emerald-400">{notice}</p>}
      {items === null && !error && (
        <div className="flex items-center gap-2 text-sm text-slate-500"><Loader2 className="h-4 w-4 animate-spin" /> Loading…</div>
      )}
      {items !== null && items.length === 0 && (
        <p className="text-sm text-slate-500 dark:text-gray-400">Nothing held.</p>
      )}
      {items !== null && items.length > 0 && (
        <div className="overflow-x-auto rounded-lg border bg-white dark:border-gray-700 dark:bg-gray-800">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-slate-500 dark:text-gray-400">
                <th className="px-3 py-2 font-normal">When</th>
                <th className="px-3 py-2 font-normal">Form</th>
                <th className="px-3 py-2 font-normal">Held because</th>
                <th className="px-3 py-2 font-normal">Who</th>
                <th className="px-3 py-2 font-normal">What</th>
                <th className="px-3 py-2 font-normal">Address</th>
                <th className="px-3 py-2 font-normal"></th>
              </tr>
            </thead>
            <tbody>
              {items.map((p) => {
                const key = `${p.kind}:${p.id}`;
                return (
                  <tr key={key} className="border-t align-top dark:border-gray-700">
                    <td className="whitespace-nowrap px-3 py-2 text-slate-700 dark:text-gray-300">{when(p.created_at)}</td>
                    <td className="whitespace-nowrap px-3 py-2 text-slate-700 dark:text-gray-300">{p.label}</td>
                    <td className="px-3 py-2 text-slate-700 dark:text-gray-300">{p.spam_reason}</td>
                    <td className="px-3 py-2 break-all text-slate-700 dark:text-gray-300">{who(p)}</td>
                    <td className="px-3 py-2 break-all text-slate-700 dark:text-gray-300">
                      {p.link && <div><a href={p.link} target="_blank" rel="noopener noreferrer" className="underline">{p.link}</a></div>}
                      {p.note && <div>{p.note}</div>}
                      {!p.link && !p.note && '—'}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2 font-mono text-xs text-slate-500 dark:text-gray-400" title={p.user_agent || ''}>{p.ip || '—'}</td>
                    <td className="whitespace-nowrap px-3 py-2 text-right">
                      <button disabled={busy === key} onClick={() => act(p, 'release')}
                        className="mr-2 rounded border px-2 py-1 text-xs hover:bg-slate-50 disabled:opacity-50 dark:border-gray-600 dark:hover:bg-gray-700">Release</button>
                      <button disabled={busy === key} onClick={() => act(p, 'delete')}
                        className="rounded border border-red-200 px-2 py-1 text-xs text-red-700 hover:bg-red-50 disabled:opacity-50 dark:border-red-900 dark:text-red-400 dark:hover:bg-red-950">Delete</button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
