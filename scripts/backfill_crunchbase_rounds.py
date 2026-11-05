#!/usr/bin/env python3
"""Re-ingest recent Crunchbase snapshots so the stored funding records carry the fields added on
5 Nov 2026 (rounds with their investors, dated funding headlines). Bright Data keeps a delivered
snapshot for a while and downloading it again costs nothing, so no new collection is needed.

Run from the site's own directory, with its venv:

    .venv/bin/python scripts/backfill_crunchbase_rounds.py            # dry run: downloads, maps, counts
    .venv/bin/python scripts/backfill_crunchbase_rounds.py --apply    # also stores the snapshots

Runs are replayed oldest first, so each vendor's newest record is stored last and stays its latest.
"""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from sqlalchemy import text  # noqa: E402

from app.database import get_database_instance  # noqa: E402
from app.services import market_collect as mc  # noqa: E402
from app.services.brightdata_linkedin import (  # noqa: E402
    BrightDataError, LinkedInDatasetClient, api_key, map_crunchbase_company)


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--days", type=int, default=14, help="replay runs started in the last N days")
    a = ap.parse_args()

    client = LinkedInDatasetClient(api_key())
    conn = get_database_instance()._temp_get_connection()
    runs = conn.execute(text("""
        SELECT id FROM bw_collection_runs
         WHERE source = :s AND job_id IS NOT NULL AND status = 'succeeded'
           AND started_at > NOW() - make_interval(days => :d)
         ORDER BY started_at, id"""), {"s": mc.CRUNCHBASE_SOURCE, "d": a.days}).scalars().all()
    print(f"{len(runs)} Crunchbase runs in the last {a.days} days")
    totals = {"stored": 0, "unchanged": 0, "unmatched": 0, "records": 0, "with_rounds": 0, "gone": 0}
    for run_id in runs:
        run = mc.load_run(conn, run_id)
        try:
            records = await client.fetch_snapshot(run["job_id"])
        except BrightDataError as e:
            totals["gone"] += 1
            print(f"  run {run_id}: snapshot {run['job_id']} not available ({e})")
            continue
        totals["records"] += len(records)
        totals["with_rounds"] += sum(1 for r in records if isinstance(r, dict) and (map_crunchbase_company(r) or {}).get("rounds"))
        if not a.apply:
            continue
        result = mc.ingest_crunchbase(conn, run=run, records=records,
                                      url_to_brand=mc.crunchbase_url_map(conn, run["market_id"]))
        conn.commit()
        for k in ("stored", "unchanged", "unmatched"):
            totals[k] += result.get(k, 0)
    print(totals if a.apply else {k: totals[k] for k in ("records", "with_rounds", "gone")})
    print("applied" if a.apply else "dry run: nothing stored")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
