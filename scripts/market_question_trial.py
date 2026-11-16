"""Ask the market question about a file of known cases and report how many it
gets right. Reads only; one model call per case.

    PYTHONPATH=. .venv/bin/python scripts/market_question_trial.py 2 tests/data/market_question_cases_soc.json [-v]

Run it before and after any change to the wording in
app/services/market_admission.py. On 15 Nov 2026 the wording in use scored
54 of 54 on the AI SOC cases and 17 of 24 on the exposure management cases.
On 16 Nov the yes-list gained financial results, awards and the vendor's own
research on the market's problem: 21 of 24 on exposure management, 52 or 53
of 54 on AI SOC (two cases score within 0.03 of the pass mark and flip between
runs). Run each site's cases against that site's database."""
import sys, json
from sqlalchemy import text
from app.database import get_database_instance
from app.services import market_admission as door
import app.services.market_admission as m
mid=int(sys.argv[1]); cases=json.load(open(sys.argv[2]))
conn=get_database_instance()._temp_get_connection()
print("database:", conn.execute(text("select current_database()")).scalar(), "| code:", m.__file__)
name, topic = conn.execute(text("SELECT name, COALESCE(config->'collection'->>'topic_name','Market Monitoring '||name) FROM bw_markets WHERE id=:m"), {"m": mid}).fetchone()
gate=door.Door(conn, mid, topic); about=gate.about(); ok=0; n=0
for c in cases:
    r=conn.execute(text("select uri,title,summary from articles where uri=:u"),{"u":c["uri"]}).mappings().first()
    if not r: print("  missing", c["title"][:60]); continue
    bid=gate.tied_vendor(dict(r)); v=door.ask(r["title"] or "", r["summary"] or "", about, gate.vendor(bid) if bid else None)
    if v is None: print("  no answer", c["title"][:60]); continue
    n+=1; got="in" if v["accepted"] else "out"; ok+= got==c["expect"]
    if got!=c["expect"] or "-v" in sys.argv: print(f'  {"WRONG" if got!=c["expect"] else "ok   "} want {c["expect"]:3} got {v["score"]:.2f} | {c["why"]:16} | {c["title"][:85]}')
print(f"market {mid} {name}: {ok} of {n} right")
