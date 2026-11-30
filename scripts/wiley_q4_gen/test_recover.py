"""Free regression check for the second reading (brief.py recover). No model call.

    test_recover.py [brief output folder]

1. The passage finder must pick up, from the frozen Scientific Publishing articles, the three facts the first reading
   dropped on 27 Nov 2026: Wiley's quarterly AI revenue and its OpenEvidence contract value (results release and
   earnings call), Elsevier's JAMA Network agreement for ClinicalKey AI, and Sage's agreement with OpenEvidence.
2. If a brief folder is given, its recovered developments must hold each of the three, citing the right article.
3. Every article the finder selects must end with a development or a stated "nothing new": none may go silent.
"""
import json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("Q4GEN_INPUTS", os.path.join(HERE, "out", "brief_inputs_frozen_20261127"))
if len(sys.argv) > 1:
    os.environ["Q4GEN_BRIEF_OUT"] = os.path.abspath(sys.argv[1])
sys.path.insert(0, HERE)
_argv, sys.argv = sys.argv, [sys.argv[0]]
import brief as B  # noqa: E402
sys.argv = _argv

CASES = [("Wiley's AI licensing revenue for the quarter", r"Wiley Reports First Quarter|Earnings call transcript: Wiley", r"\$14 million|\$14M"),
         ("the value of Wiley's OpenEvidence agreement", r"Earnings call transcript: Wiley", r"OpenEvidence.{0,80}\$15 million|\$15 million.{0,80}OpenEvidence"),
         ("Elsevier's JAMA Network agreement for ClinicalKey AI", r"Elsevier and JAMA Network sign", r"JAMA Network.{0,200}ClinicalKey AI|ClinicalKey AI.{0,200}JAMA"),
         ("Sage's agreement with OpenEvidence", r"Sage and OpenEvidence Partner", r"Sage.{0,200}OpenEvidence|OpenEvidence.{0,200}Sage")]
cands = {x["n"]: (x, " ".join(ps)) for x, ps, _ in B.recover_candidates(5)}
bad = 0
for name, title, fact in CASES:
    hit = [n for n, (x, text) in cands.items() if re.search(title, x["title"]) and re.search(fact, text)]
    print(("ok   " if hit else "FAIL ") + "passages found for " + name + (f" in article {hit}" if hit else ""))
    bad += not hit
if len(_argv) > 1:
    rec = B.load("recovered_t5.json", [])
    corpus = B.topic_data(5)[1]
    for name, title, fact in CASES:
        hit = [d["id"] for d in rec if re.search(fact, B.ev_text(d)) and any(re.search(title, corpus[a]["title"]) for a in B.C.evidence_ns(d) if a in corpus)]
        print(("ok   " if hit else "FAIL ") + "recovered development holds " + name + (f": {hit}" if hit else ""))
        bad += not hit
    for n in B.TOPICS:
        kept, nothing = B.recover_verify(n)
        c = B.recover_candidates(n)
        silent = [x["n"] for x, _, have in c if not have and x["n"] not in nothing and x["n"] not in {a for d in kept for a in B.C.evidence_ns(d)}]
        print(("ok   " if not silent else "FAIL ") + f"topic {n}: {len(c)} articles read again, {len(silent)} left with no development and no stated reason {silent or ''}")
        bad += bool(silent)
print("PASSED" if not bad else f"{bad} FAILED")
sys.exit(1 if bad else 0)
