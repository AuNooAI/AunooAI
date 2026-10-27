#!/usr/bin/env python3
"""Print the measurements behind the Reddit seeding detector's thresholds.

For one market: the copy-score histogram, the top pairs, every burst, each
short vendor name with its match count, and how often A1 (creation wave) and
A2 (young accounts) fire by chance over random groups of the topic's authors.
Writes nothing.

    .venv/bin/python scripts/seeding_measure.py --market-id 2 [--days 90]

Spec: docs/SPEC_reddit_seeding_detection.md, section 4 and step 2.
"""
import argparse
import os
import random
import sys
from collections import Counter

sys.path.insert(0, os.getcwd())

from dotenv import load_dotenv  # noqa: E402

load_dotenv(".env")

from app.database import get_database_instance  # noqa: E402
from app.services import market_seeding as ms  # noqa: E402
from app.services import market_seeding_store as st  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--market-id", type=int, required=True)
    ap.add_argument("--days", type=int, default=st.WINDOW_DAYS)
    ap.add_argument("--trials", type=int, default=2000)
    args = ap.parse_args()

    conn = get_database_instance()._temp_get_connection()
    market = st.load_market(conn, args.market_id)
    if not market:
        sys.exit(f"market {args.market_id} not found")
    topics = st.scope_topics(conn, market)
    posts = st.load_posts(conn, args.market_id, topics, days=args.days)
    matchers, overridden = st.load_vendor_terms(conn, args.market_id)
    print(f"Market {args.market_id} ({market['name']}), topics {topics}")
    print(f"{len(posts)} Reddit posts, {len({p.author for p in posts})} authors, "
          f"last {args.days} days\n")

    texts = [p.text for p in posts]
    print("Short names (match count as a name / as a lowercase word):")
    for m in matchers:
        for s in m.short:
            name = ms._phrase_re(s, 0)
            low = ms._phrase_re(s.lower(), 0)
            print(f"  {m.vendor:40s} {s:24s} {sum(1 for t in texts if name.search(t)):4d} "
                  f"/ {sum(1 for t in texts if low.search(t)):4d}")
    dropped = ms.drop_common_short_names(matchers, texts, overridden)
    print("Dropped as common words:", dropped or "none", "\n")

    ms.prepare(posts, matchers)
    cand = [p for p in posts if len(p.words) >= ms.COPY_MIN_WORDS]
    hist: Counter = Counter()
    pairs = []
    for i in range(len(cand)):
        for j in range(i + 1, len(cand)):
            a, b = cand[i], cand[j]
            if a.author == b.author:
                continue
            s = ms.jaccard(a.words, b.words)
            hist[min(int(s * 10), 9)] += 1
            if s > 0.3:
                pairs.append((s, a, b))
    print(f"Copy scores over {sum(hist.values())} pairs by different authors "
          f"(posts with at least {ms.COPY_MIN_WORDS} content words):")
    for k in range(10):
        print(f"  {k / 10:.1f}-{(k + 1) / 10:.1f}: {hist.get(k, 0)}")
    print("\nTop pairs:")
    for s, a, b in sorted(pairs, key=lambda x: -x[0])[:20]:
        print(f"  {s:.2f}  {a.author} r/{a.subreddit}  |  {b.author} r/{b.subreddit}")

    print("\nBursts:")
    for b in ms.bursts(posts):
        print(f"  {b.start.isoformat()} {b.vendor}: {len(b.members)} posts, "
              f"{len({posts[i].author for i in b.members})} authors, "
              f"{sorted({posts[i].subreddit for i in b.members})}")

    authors = sorted({p.author for p in posts})
    accounts = st.load_accounts(conn, authors)
    first: dict = {}
    for p in posts:
        if p.time and (p.author not in first or p.time < first[p.author]):
            first[p.author] = p.time
    dated = [a for a in authors if (accounts.get(a) or {}).get("created_at")]
    print(f"\n{len(dated)} of {len(authors)} authors have a creation date.")
    rnd = random.Random(1)
    for size in (3, 4, 5, 6):
        if len(dated) < size:
            break
        a1 = a2 = 0
        for _ in range(args.trials):
            pick = rnd.sample(dated, size)
            g = ms.Group(seeds=set(), context=set(), authors=set(pick), copies=[], bursts=[])
            fake = [ms.Post(uri=a, author=a, subreddit="", time=first.get(a)) for a in pick]
            g.seeds = set(range(len(fake)))
            s = ms.account_signals(g, fake, accounts)
            a1 += bool(s["A1"])
            a2 += bool(s["A2"])
        print(f"  random groups of {size}: A1 fires {a1 / args.trials:.1%}, "
              f"A2 fires {a2 / args.trials:.1%}")


if __name__ == "__main__":
    main()
