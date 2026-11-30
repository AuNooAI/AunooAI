"""Federal funding observations checked against the recovered articles and their sources."""
SCENARIO = "Collapse of Traditional Federal Research Infrastructure"
TOPIC = "U.S. Federal R&D Pullback"
OBSERVATIONS = (
    ("ahrq-finding", "2026-10-07", "The U.S. Government Accountability Office", "concluded",
     "that HHS unlawfully withheld over $78 million of AHRQ's fiscal 2025 appropriation after staffing reductions affected grant administration",
     "confirms", "GAO's October decision documents an agency's impaired grant administration. The withholding occurred in fiscal 2025.",
     ["https://www.gao.gov/products/b-337872"]),
    ("doe-open-call", "2026-10-01", "The U.S. Department of Energy", "opened",
     "its annual basic-research funding opportunity, with up to $400 million available",
     "counters", "Publication of the annual solicitation documents a continuing federal research funding function. The ceiling describes the call and gives no amount paid.",
     ["https://www.energy.gov/articles/energy-department-announces-400-million-basic-research-advance-frontiers-science"]),
    ("hiv-renewals", "2026-10-07", "The Boston Globe", "reported",
     "that NIH asked four HIV research networks to defer starting studies that had enrolled nobody and could not finish by 30 November 2027. AVAC warned on 20 October that the renewal notice was overdue",
     "confirms", "The reported instruction restricted prospective study starts. Network closures and effects on manuscript submissions remained unverified.",
     ["https://www.bostonglobe.com/2026/10/07/nation/hiv-research-networks-face-uncertain-future-amid-funding-delays/",
      "https://avac.org/press-release/organizations-urge-congress-act-three-imminent-threats-hiv-research-midterms/"]),
    ("epa-settlement", "2026-10-01", "The federal district court in Thakur v. Trump", "preliminarily approved",
     "a settlement concerning terminated EPA research grants at the University of California; plaintiffs’ counsel valued the affected grants at $19 million",
     "counters", "The preliminary order provided a route to protect a named set of research grants. Final settlement approval was a separate step.",
     ["https://www.govinfo.gov/content/pkg/USCOURTS-cand-3_25-cv-04737/pdf/USCOURTS-cand-3_25-cv-04737-7.pdf",
      "https://www.fbm.com/kyle-a-mclorg/news/thakur-vs-trump-update-epa-permanently-restores-19-million-in-uc-research-grants/"]),
    ("semiconductor-intent", "2026-10-22", "The U.S. Department of Commerce", "announced",
     "four letters of intent for up to $389 million in semiconductor R&D awards, including up to $85 million for Commonwealth Fusion Systems",
     "context", "The letters set out prospective support for energy semiconductor research. They establish neither disbursement nor continuity of an existing research facility.",
     ["https://www.nist.gov/news-events/news/2026/10/department-commerce-announces-letters-intent-4-companies-389-million-rd",
      "https://techcrunch.com/2026/10/23/commonwealth-fusion-systems-gets-85m-to-build-better-fusion-ready-semiconductors/"]),
    ("nsf-carryover", "2026-10-19", "Chemical & Engineering News", "reported",
     "that over $1 billion in NSF accounts was unused at the fiscal year end; estimates of the final carryover varied",
     "context", "A year-end balance concerns the timing of obligations. It cannot establish a permanent loss of funding or research capacity.",
     ["https://cen.acs.org/policy/research-funding/nsf-witholds-one-billion-dollars/104/web/2026/10"]),
)


def events():
    result = []
    for key, date, actor, action, subject, direction, rationale, urls in OBSERVATIONS:
        identity = "editorial-" + key
        result.append(dict(id=identity, event_key=identity, actor=actor, action=action, subject=subject,
                           event_date=date, date_basis="stated", source_event_ids=[], source_urls=urls,
                           scenario_relevance=[dict(scenario=SCENARIO, direction=direction)],
                           classification_rationale=rationale, rationale_basis="Original source review, 20 November 2026"))
    return result
