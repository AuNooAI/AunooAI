"""Free regression tests for the code checks, on topic 5's saved files. No model call.

    .venv/bin/python work/q4_gen/test_checks.py

Each case is a wrong item that an earlier version of the checks passed (independent review, 26 Nov 2026), or correct
text from another topic that an earlier version rejected. MUST_FAIL cases have to be rejected; MUST_PASS accepted.
"""
import copy, json, os, sys
import paths  # noqa: E402
HERE = paths.HERE
sys.path.insert(0, HERE); sys.argv = [sys.argv[0]]
import steps as S, chapter as C

topic, _, arts = C.load_inputs(5)
base = json.load(open(os.path.join(paths.DATA, "t5/chapter.json"), encoding="utf8"))
results = []


def chapter_case(name, must_fail, edit, kind=None):
    ch = copy.deepcopy(base); edit(ch)
    r = C.check(ch, arts)
    before = {(x["kind"], x["id"]) for x in C.check(base, arts)["items"] if not x["ok"]}
    newly = [x for x in r["items"] if not x["ok"] and (x["kind"], x["id"]) not in before and (kind is None or x["kind"] == kind)]
    newly += [d for d in r["developments"] if not d["ok"]] if kind in (None, "development") else []
    results.append((name, must_fail, bool(newly), newly[0]["problems"][:1] if newly else ""))


F, P = True, False
b = lambda ch: ch["topic_briefing"]
chapter_case("invented figures in the lede", F, lambda ch: b(ch).__setitem__("lede", "Wiley lost 73% of its library contracts and $912 million."))
chapter_case("invented figures in a scenario title", F, lambda ch: ch["scenarios"][0].__setitem__("title", "Wiley loses $777 billion and 61% of journals"))
chapter_case("invented figure in an insight", F, lambda ch: ch["key_insights"].__setitem__(0, "Retractions rose 840% [31]."))
chapter_case("count and deadline in a principle", F, lambda ch: ch["executive_decision_framework"]["principles"][0].__setitem__("body", "Cut 300 titles before March 2027."))
chapter_case("invented figure in a development", F, lambda ch: ch["developments"][0].__setitem__("what", ch["developments"][0]["what"] + " Wiley closed 4,400 journals."), "development")
chapter_case("the article's title as the passage", F, lambda ch: ch["developments"][0]["evidence"].__setitem__(slice(None), [{"n": arts[0]["n"], "quote": arts[0]["title"]}]), "development")
chapter_case("evidence row with no article number", F, lambda ch: ch["developments"][0]["evidence"].__setitem__(slice(None), [{"n": None, "quote": "x"}]), "development")
for txt in ("Audit 12 journals by 2027 and close 3 of them.", "Close 7 journals within 90 days.", "Close eleven journals by year-end.",
            "Decide by Q1 on closing a dozen titles before March.", "Close three journals within six months."):
    chapter_case("action: " + txt, F, lambda ch, t=txt: ch["next_steps"][0].__setitem__("action", t), "next_step")
chapter_case("citation from an unrelated development", F, lambda ch: ch["scenarios"][0].__setitem__("description", "Elsevier bought a rival this quarter [118]. This would continue."), "scenario")
chapter_case("forecast with citation in an H1 scenario", F, lambda ch: ch["scenarios"][0].__setitem__("description", "Journals will close by 2030 [%d]." % sorted(C.evidence_ns([d for d in ch["developments"] if d["id"] == ch["scenarios"][0]["rests_on"][0]][0]))[0]), "scenario")
chapter_case("citation after the full stop", F, lambda ch: ch["scenarios"][0].__setitem__("description", "Journals would close across the sector. [%d]" % sorted(C.evidence_ns([d for d in ch["developments"] if d["id"] == ch["scenarios"][0]["rests_on"][0]][0]))[0]), "scenario")
chapter_case("unchanged chapter", P, lambda ch: None)

# wording checks on their own
for text, bad in (("drug for severe asthma", P), ("wavefunction collapse was observed", P), ("a “replication crisis” in psychology", P),
                  ("the funding collapse is catastrophic", F)):
    results.append(("severity: " + text, bad, bool(C.severity(text)), C.severity(text)))
for text, bad in (("Cryogenic cooling improved.", P), ("More accurate qubit benchmarks were published.", P), ("The right to publish was upheld.", P),
                  ("Strengthen integrity screening.", P), ("The Q3 call looks prescient.", F), ("This proves the Q3 view and it has come true.", F),
                  ("Last quarter's scenario was right.", F)):
    g = S.grades_last_quarter(text); results.append(("grading: " + text, bad, bool(g), g))
for text, src, bad in (("Humira will lose exclusivity in 2028 [1].", "", F), ("The proposed budget would cut NSF funding by 57% [1].", "", P),
                       ("IBM plans a machine that could run 100 million gates by 2029 [1].", "", P), ("The May ruling removed the fee cap [1].", "", P),
                       ("The register may downgrade the journal [1].", "the register may downgrade the journal next year", P)):
    f = C.forecast_with_citation(text, src); results.append(("forecast: " + text, bad, bool(f), ""))
for tok, src, found in (("18", "see [18] and 118 papers", False), ("18", "retracted 18 papers", True), ("15", "fifteen of the retractions", True),
                        ("2.7x", "ratio was 2.7x compared", True), ("$2.5B", "a $2.5b deal", True), ("$2.5B", "a $3.5b deal", False), ("$806mil", "about £608mil (us$806mil) a year", True), ("£608mil", "about £608mil (us$806mil) a year", True), ("FY2026", "in fiscal year 2026 the agency", True), ("FY2027", "in fiscal 2026", False), ("165", "retracted [165 papers](http://x)", True)):
    results.append((f"token {tok} in '{src}'", not found, not C.has_token(tok, C.CITE.sub(" ", src)), ""))

# cards, speculative scenarios, look back
cards = json.load(open(os.path.join(paths.DATA, "t5/cards_all.json"), encoding="utf8")) if os.path.exists(os.path.join(paths.DATA, "t5/cards_all.json")) else json.load(open(os.path.join(paths.DATA, "t5/cards.json"), encoding="utf8"))
ok_card = next(i for i, v in enumerate(S.check_cards(copy.deepcopy(cards), base)["cards"]) if v["ok"])
def card_case(name, edit, must_fail=True):
    cs = copy.deepcopy(cards); edit(cs[ok_card]); v = S.check_cards(cs, base)["cards"][ok_card]
    results.append((name, must_fail, not v["ok"], v["problems"][:1])); return cs[ok_card]
card_case("card: invented count", lambda c: c.__setitem__("primary_signal", "Wiley closed 18 journals this quarter."))
c = card_case("card: model-written label and timeframe are replaced", lambda c: (c.__setitem__("horizon_label", "Catastrophic collapse 87%"), c["action_window"]["assessment"].__setitem__("timeframe", "By 3 January 2027")), must_fail=False)
results.append(("card: label set by code", False, c["horizon_label"] not in S.HORIZON_LABEL.values() or c["action_window"]["assessment"]["timeframe"] != "First", ""))
outl = json.load(open(os.path.join(paths.DATA, "t5/outliers.json"), encoding="utf8"))
ok_o = next(i for i, v in enumerate(S.check_outliers(outl, base, arts)["scenarios"]) if v["ok"])
def out_case(name, edit):
    o = copy.deepcopy(outl); edit(o[ok_o]); v = S.check_outliers(o, base, arts)["scenarios"][ok_o]
    results.append((name, True, not v["ok"], v["problems"][:1]))
out_case("speculative: probability in the category", lambda s: s.__setitem__("category", "black_swan (probability 85%, impact 9/10)"))
out_case("speculative: time horizon in the past", lambda s: s.__setitem__("time_horizon", "2019-2021"))
out_case("speculative: invented dates", lambda s: s.__setitem__("endpoint", "Wiley would close its journals division by 2027 and be sold in 2028."))
out_case("speculative: cites an article outside its developments", lambda s: s.__setitem__("trajectory", s["trajectory"] + " [999]"))
rows = S.salvage_list(open(os.path.join(paths.DATA, "t5/lookback_reply.txt"), encoding="utf8").read(), "rows")
ok_r = next(i for i, v in enumerate(S.check_lookback(rows, base, 5)["rows"]) if v["ok"] and rows[i]["relation"] == "supports")
def lb_case(name, edit, must_fail=True):
    rs = copy.deepcopy(rows); edit(rs[ok_r])
    try:
        v = S.check_lookback(rs, base, 5)["rows"][ok_r]; results.append((name, must_fail, not v["ok"], v["problems"][:1]))
    except Exception as ex:
        results.append((name, must_fail, None, "CRASH " + repr(ex)))
lb_case("look back: deadline in for_reader", lambda r: r.__setitem__("for_reader", "Close 14 journals by March 2027."))
lb_case("look back: invented Q3 expectation", lambda r: r.__setitem__("expected", "Q3 expected 40% of journals to close by 2026."))
lb_case("look back: grades Q3", lambda r: r.__setitem__("for_reader", "The Q3 call looks prescient."))
lb_case("look back: 'challenges' with nothing against", lambda r: r.__setitem__("relation", "challenges"))
lb_case("look back: 'against' given as a list does not crash", lambda r: r.__setitem__("against", [r.get("against")] if r.get("against") else []), must_fail=False)

# The real thing: every recommendation and next step of the deck delivered to Wiley on 25 Nov. The ones that name a
# count of journals or a deadline (the customer's "arbitrary numbers and deadlines") must be rejected, checked against
# the titles and summaries their writer had. Built by evals/build_cases.py.
da = os.path.join(HERE, "evals/delivered_actions.json")
if os.path.exists(da):
    for x in json.load(open(da, encoding="utf8")):
        if x["names_count_or_deadline"]:
            bad = C.figures_missing(x["text"], C.CITE.sub(" ", C.norm(x["source"])), deadlines=True)
            results.append((f"delivered t{x['topic']} {x['where']}: {x['text'][:60]}", True, bool(bad), bad[:3]))

wrong = [x for x in results if x[2] is None or x[1] != x[2]]
for name, must_fail, failed, why in results:
    print(("ok   " if (name, must_fail, failed, why) not in wrong else "WRONG"), "rejected" if failed else "accepted", "|", name, "|", str(why)[:110])
print(f"\n{len(results) - len(wrong)} of {len(results)} cases behave as intended")
sys.exit(1 if wrong else 0)
