"""Editorial follow-up for the source-audited Q4 2026 publication."""

import re
from . import q4_2026_source_audit as source_audit
from .q4_report_evidence import READINGS

PUBLICATION_HASH = "7d2748baae87da9b07a6fd281c68042cc1ebbd07e3a694998777ee1db0395d5d"
LAYOUT_VERSION = "wiley-q4-2026-editorial-22"
SPRINGER_PROTOTYPE = "https://group.springernature.com/us/group/media/press-releases/research-partnership-with-googledeepmind-to-support-peer-review/53891572"
WINDOW = "21 September–9 November 2026"
EVIDENCE_BASE = (
    "https://wileytest.aunoo.ai/api/forecast/deliverables/q3-preview/Q4%202026/quarterly-report.html"
)
COLLINS_LETTER = (
    "https://www.appropriations.senate.gov/news/majority/"
    "sen-collins-warns-administration-not-to-proceed-with-nih-executive-order"
)
FEDERAL_REGISTER = "https://www.govinfo.gov/content/pkg/FR-2026-05-29/html/2026-10817.htm"
NIH_DRAFT_EVENTS = {23706, 23415, 16912}
NIH_RESPONSE_EVENTS = {17192, 23449, 23666}
NIH_RESPONSE_SOURCES = (
    "https://www.semafor.com/article/09/23/2026/trump-administration-backing-off-nih-grant-order-amid-pushback",
    "https://rollcall.com/2026/09/23/white-house-drops-executive-order-for-tighter-nih-purview/",
    "https://www.bostonglobe.com/2026/09/26/nation/donald-trump-susan-collins-nih/",
    "https://www.fastcompany.com/91619141/trump-administration-scientific-grants-terrible-idea",
)
FEDERAL_SCENARIO = "Political Centralization of Research Funding"
PRIVATE_CAPITAL_SCENARIO = "Private Capital Drives AI Innovation Leadership"
NEWSOM_SOURCE = (
    "https://www.universityofcalifornia.edu/press-room/"
    "uc-sponsored-legislation-invest-75-billion-california-research-signed-governor-newsom"
)

# These identities were checked against the saved source passages. Different
# product releases, reporting periods, and separately signed deals stay distinct.
EVENT_REPORT_GROUPS = (
    (23417, 16918),
    (26674, 2849, 30600),
    (24658, 28423),
    (10916, 11792),
    (11040, 28428),
    (10751, 10483),
    (8837, 8847, 8835, 8900),
    (28427, 11031, 19138),
    (25110, 25135),
    (12505, 12507, 25136),
    (21902, 29641, 12424),
    (29524, 29526, 29490),
    (29822, 29687),
    (21583, 29250, 24895),
    (29229, 29228),
    (25204, 25065),
    (12747, 12776),
    (12389, 29476),
    (21900, 12303, 29163, 21978, 12369),
    (22035, 12974),
    (23148, 16120),
    (13521, 13434, 25284),
    (24834, 27120, 30239),
    (27154, 30890),
    (19263, 23504, 30464, 19243, 23670, 23669, 19267),
    (30882, 23786),
    (29489, 29483, 12736),
)
EVENT_IDENTITIES = {event_id: group[0]
                    for group in (*EVENT_REPORT_GROUPS, *source_audit.GROUPS)
                    for event_id in group}
FTC_CONTEXT = (
    "The FTC statement concerns regulatory incident disclosure. It provides no measure of private "
    "funding, innovation output or leadership, so it is excluded from both directional totals."
)

CANADA = (
    "Canada finalized its Tri-Agency open-access policy in October. It covers peer-reviewed articles arising from eligible grants and Chair awards made on or "
    "after 1 January 2027. Articles must be immediately open through a trusted Canadian platform or a "
    "Canadian institutional repository. Charges for immediate open-access publication remain eligible. Model repository uptake and fee caps separately."
)
US = (
    "OMB published its proposed grants rule on 29 May 2026. The 2 September law temporarily barred "
    "issuance or finalization through 11 December 2026. On 22 September, Senator Susan Collins "
    "opposed a separate draft executive order on NIH grants."
)
BACKGROUND = (
    "A 2024 study estimated that 6.5–16.9% of review text at four AI conferences was substantially "
    "modified by LLMs. A May 2026 study projected about 147,000 nonexistent references across arXiv, "
    "bioRxiv, SSRN and PubMed Central in 2025, extrapolating from data through August. Q3 rounded the projection to 150,000."
)
BACKGROUND_LEDGER_NOTE = (
    "Directional totals exclude earlier studies, the May OMB proposal and the 2 September law. "
    "Where shown, earlier material is labelled as context. Repeated coverage counts once per scenario. "
    + source_audit.NOTE
)
PILOT = (
    "Q3 called for a citation-checking pilot in at least three high-volume Wiley journals by Q4 2026, with results to be published afterward. "
    "The reviewed evidence does not establish whether Wiley ran it. Request the participating titles and results."
)
ELSEVIER = (
    "RELX reported 6% underlying STM revenue growth for the first nine months of 2026. "
    "That figure covers Elsevier. Wiley’s own renewals and fee income will show how its business is faring."
)
SOURCES = (
    ("FDA safety communication on Zolgensma, 6 November", "https://www.fda.gov/vaccines-blood-biologics/safety-availability-biologics/fda-investigating-serious-risk-malignancy-linked-zolgensma-gene-therapy"),
    ("Indian Ministry of Science and Technology, 16 October", "https://www.pib.gov.in/PressReleasePage.aspx?PRID=2324307&lang=1&reg=3"),
    ("Sectigo survey of 500 security leaders, 28 October", "https://www.sectigo.com/resource-library/sectigo-2026-state-of-crypto-agility-report"),
    ("Canadian Tri-Agency policy and guidance",
     "https://science.gc.ca/site/science/en/interagency-research-funding/policies-and-guidelines/open-access/guidance-and-frequently-asked-questions-2026-tri-agency-open-access-policy-publications"),
    ("U.S. statute, §157", "https://www.govinfo.gov/content/pkg/PLAW-119publ103/pdf/PLAW-119publ103.pdf"),
    ("Sen. Collins’s 22 September letter", COLLINS_LETTER),
    ("2024 conference review study", "https://arxiv.org/abs/2403.07183"),
    ("May 2026 citation study", "https://arxiv.org/abs/2605.07723"),
    ("OMB proposal, 29 May 2026", FEDERAL_REGISTER),
    ("RELX trading update, 22 October 2026", source_audit.RELX),
    ("Quantinuum logical-memory preprint, 16 October 2026", "https://arxiv.org/abs/2610.24077"),
    ("IBM operation-count benchmark, 5 November 2026", source_audit.IBM),
    ("Lancet citation audit, May 2026 — background", source_audit.LANCET),
    ("Sandoz–Henlius announcement, 17 August 2026 — background", source_audit.SANDOZ),
    ("BMS–Hengrui announcement, 12 May 2026 — background", source_audit.BMS),
    ("Cascade licensable dataset announcement, 29 October 2026", source_audit.CASCADE),
    ("Amgen Q3 product results, 3 November 2026",
     "https://www.amgen.com/newsroom/press-releases/2026/11/amgen-reports-third-quarter-2026-financial-results"),
    ("Novartis Q3 product results, 27 October 2026",
     "https://www.novartis.com/news/media-releases/novartis-delivered-sales-growth-and-core-margin-expansion-q3-raised-fy-core-operating-income-guidance"),
    ("Teva–Samsung agreement, 3 November 2026",
     "https://ir.tevapharm.com/news-and-events/press-releases/press-release-details/2026/Teva-and-Samsung-Bioepis-Announce-Agreement-to-Commercialize-Two-FDA-Approved-Biosimilars-in-the-U-S-/default.aspx"),
    ("Springer Nature–DeepMind prototype announcement, 26 October 2026",
     SPRINGER_PROTOTYPE),
    ("arXiv submitter rate limit, 1 October 2026",
     "https://blog.arxiv.org/2026/10/01/updated-rate-limit-policy/"),
    ("Samsung Epis Holdings filing with the Korean regulator, 3 November 2026 — upfront and milestone payments",
     "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261103800583"),
    ("Bristol Myers Squibb Q3 results, 29 October 2026 — global and international Eliquis sales",
     "https://www.sec.gov/Archives/edgar/data/14272/000001427226000022/a2026q3ex991-filing.htm"),
    ("Wiley Analytical Lab terms for deposited and separately licensed data",
     "https://analyticallab.wiley.com/en/terms"),
    ("PNAS citation audit published on 26 October 2026",
     "https://pmc.ncbi.nlm.nih.gov/articles/PMC13732075/"),
    ("Teva SEC filing — upfront payment, milestones and U.S. profit share", source_audit.TEVA_FILING),
    ("Circuit packing on quantum hardware, 7 October 2026", source_audit.CIRCUIT_PACKING),
    ("Oxford University Press retrieval pilot, 3 November 2026",
     "https://corp.oup.com/news/new-pilot-launched-to-connect-trusted-scholarship-with-ai-powered-research/"),
    ("Bristol Myers Squibb SEC filing — November EU patent expiry",
     "https://www.sec.gov/Archives/edgar/data/14272/000001427226000024/bmy-20260930.htm"),
    ("NIH HIV network study starts, 7 October 2026",
     "https://www.bostonglobe.com/2026/10/07/nation/hiv-research-networks-face-uncertain-future-amid-funding-delays/"),
    ("Federal grant oversight order, August 2025",
     "https://www.whitehouse.gov/presidential-actions/2025/08/improving-oversight-of-federal-grantmaking/"),
    ("Veterans Affairs grant review instructions, 26 August 2025 (Appendix B)",
     "https://department.va.gov/financial-policy-documents/financial-document/chapter-01-general-grants-policy/"),
    ("Wiley Scholar Gateway introduced individual subscription tiers, 28 September 2026",
     "https://www.wiley.com/en-us/insights/wiley-scholar-gateway-what-societies-should-know"),
    ("Cambridge University Library offered Scholar Gateway access, 29 September 2026",
     "https://www.libraries.cam.ac.uk/news/connect-your-ai-tool-wiley-scholar-gateway"),
    ("Energy transfer without entropy transfer in a theoretical model",
     "https://journals.aps.org/prl/abstract/10.1103/12b6-hw2h"),
    ("Ordering three classes of pure three-qubit entanglement",
     "https://quantum-journal.org/papers/q-2026-10-22-2242/"),
    ("Quantum search in a small model of nuclear deformation",
     "https://arxiv.org/abs/2610.40320"),
    ("Oxford University Press survey of researchers on AI disclosure, 10 September 2026",
     "https://corp.oup.com/news/supporting-researchers-to-disclose-ai-use-with-confidence/"),
    ("OASE+ and Elsevier read-and-publish agreement, announced 26 October 2026",
     "https://www.elsevier.com/about/press-releases/oase-and-elsevier-agree-next-phase-read-and-publish-agreement-to-expand-open-access-publishing-in-japan"),
    ("Yang preprint on AI image policies at 100 journals, 30 September 2026",
     "https://doi.org/10.31222/osf.io/3x2zw_v1"),
)
CANADA_ANNOUNCEMENT = (
    "https://science.gc.ca/site/science/en/interagency-research-funding/policies-and-guidelines/"
    "open-access/government-canada-makes-research-more-accessible-canadians"
)

# These are editorial comparisons to named Q3 forecasts, not equivalences.
TOPICS = (
    ("Peer review · Q3 slide 40", "In 2028–33, publishers introduce automated reference checks before publication.",
     "The PNAS audit found a rising share of papers with untraceable citations. Journal adoption remains unmeasured.",
     "Dated journal policies showing when checks began and which submissions they cover."),
    ("Open science · Q3 slide 75", "Conflicting rules on disclosing AI use confuse authors in 2026–29.",
     "A preprint found that 27 of 100 journals gave AI image instructions that conflicted with or lagged behind publisher policy.",
     "Author queries or returned submissions that editors can trace to a specific conflict in the rules."),
    ("Patent cliffs · Q3 slide 114", "European Eliquis sales fall sharply as its patents expire in 2026–27.",
     "Worldwide Eliquis sales rose 25% year on year in July–September. Those results predate the November EU expiry.",
     "Eliquis sales and generic share in the same EU markets before and after expiry."),
    ("Quantum · Q3 slide 153", "In 2028–33, combining quantum and classical processors pays off on specific tasks.",
     "On a model grid, packing circuits used a third of the processor time of the unpacked quantum run, with slightly lower accuracy.",
     "Total time and cost to reach the same accuracy on that grid with the best classical method."),
    ("Publishing · Q3 slide 188", "By 2030, universities cancel major journal subscriptions or renegotiate their terms.",
     "Japan’s OASE+ agreed 2027–29 Cell Press terms with Elsevier, including uncapped eligible open-access publishing.",
     "A participating library’s old and new prices and title coverage would show whether it secured a better deal."),
    ("U.S. federal R&D · Q3 slide 224", "Grant cuts reduce submissions in clinical medicine, oceanography and climate science in 2026–27.",
     "NIH reportedly asked four HIV networks to defer some unstarted studies. The review had no submission figures for those programmes.",
     "Submissions from the affected programmes when their studies would ordinarily have yielded papers."),
)
COMPARISON_SOURCES = (
    "PNAS citation audit", "Yang preprint", "Bristol Myers Squibb SEC filing",
    "Circuit packing on quantum hardware", "OASE+ and Elsevier", "NIH HIV network study starts",
)

# Each entry records the closest Three Horizons title, where one exists, and
# a concrete observation that would change the provisional Q4 assessment.
SCENARIOS = {
    "Credibility Crisis from AI Operations & Security Gaps": (
        "Citation Pollution Reaches Threshold Detection Levels",
        "A multi-journal audit measures fabricated citations and tracks whether readers’ trust changes."),
    "Hybrid Human-AI Validation Systems Emerge": (
        "Hybrid Verification Ecosystems Emerge",
        "A named pilot publishes screening precision, false positives and turnaround under human oversight."),
    "Decentralized Verification Networks Challenge Centralized Authority": (
        "Hybrid Verification Ecosystems Emerge",
        "Independent publishers use a shared verification network with audited adoption and governance."),
    "Integrated Intelligence Networks Replace Traditional Peer Review": (
        "Peer Review Reform Movements Gain Institutional Support",
        "Multiple journals replace conventional review and publish quality and appeal outcomes."),
    "Quantum Verification & Predictive Expertise Markets": (
        None, "An operating scholarly validation platform independently demonstrates quantum or market-based verification."),
    "Proprietary Inertia Persists": (
        "Regional licensing models replace global open access mandates",
        "Comparable publisher results quantify changes in subscription and APC revenue after policy implementation."),
    "Hybrid Models Gain Traction": (
        "Discipline-publisher co-governance emerges as dominant model",
        "Partners document sustained use of shared assets, access terms for restricted resources and renewals of research or publishing agreements."),
    "Regulatory Transparency Mandates": (
        "Fragmented disciplinary AI policies create submission confusion",
        "Binding disclosure or data-sharing requirements come into force and enforcement outcomes are reported."),
    "Open Infrastructure Transformation": (
        "Open-source AI ecosystems mature into credible research platforms",
        "Funders and researchers publish sustained uptake, financing and interoperability results for open infrastructure."),
    "Reputation Economy Emerges": (
        None, "Funders or universities use verifiable open contributions in actual awards, promotions or appointments."),
    "Revenue Concentration Risk": (
        "Eliquis revenue collapse accelerates as EU patents expire",
        "Product-level filings distinguish post-expiry volume erosion from rebates, competition and list-price cuts."),
    "Biosimilar Partnership Models": (
        "Indian and Chinese manufacturers build global biosimilar export capacity",
        "Signed partnerships yield approved launches, procurement awards or measurable market share."),
    "Ecosystem Business Models": (
        "Post-cliff winners emerge from precision manufacturing and formulation IP",
        "Originator filings quantify durable revenue from associated services, formulations or delivery platforms."),
    "Geopolitical Portfolio Resilience": (
        "China biotech partnerships reshape Western pharma R&D geography",
        "Supply and portfolio disclosures show whether diversified partners reduced disruption exposure."),
    "NISQ Limitations Sustain Classical Infrastructure": (
        "Hybrid quantum-HPC systems emerge as near-term compromise",
        "A replicated end-to-end comparison shows a noisy quantum workflow beating the best classical baseline on cost or time."),
    "Error Correction Unlocks Practical Applications": (
        "Fault-tolerant systems reach commercial scale",
        "A fault-tolerant workload reproduces a practical advantage with full error-correction overhead included."),
    "Open Ecosystems vs. Proprietary Platforms": (
        "Error correction advances fragment across competing hardware platforms",
        "An independent team runs the same workload across vendors and publishes the cost and portability results."),
    "Logical Qubit Transition Reshapes Roadmaps": (
        "Standardization efforts consolidate around logical qubit benchmarks",
        "Vendors report logical error rates, resource overhead and repeated scaling against a common benchmark."),
    "Quantum-Native Models Disrupt Industries": (
        None, "A customer documents recurring production use and measurable gains against a matched classical approach."),
    "Legacy Publishing Model Under Pressure": (
        "Universities terminate or renegotiate major subscription contracts",
        "Multiple publishers disclose subscription renewal, cancellation and comparable revenue trends."),
    "Peer Review Systems Reaching Limits": (
        "Paper mills commoditize authorship at industrial scale",
        "Journal records track submissions, invitations per completed review and screening turnaround over time."),
    "Hybrid Open Access Models Fragmenting Market": (
        "Open-access mandates force hybrid revenue models",
        "Comparable uptake, fees and author participation show how different funder rules affect hybrid contracts."),
    "AI-Powered Research Intelligence Emerging": (
        "AI integration in textbooks and workflows becomes standard",
        "Publishers report research-intelligence renewals, paid uptake and revenue separately from licensing."),
    "Decentralized Validation and DAOs Disrupting Control": (
        None, "A DAO or comparable network handles a material scholarly workload and publishes governance and integrity outcomes."),
    "Political Centralization of Research Funding": (
        "Legal and Congressional Pushback Restores Selective Funding but Not Trust",
        "Agency instructions or decisions show who exercised grant-review powers under existing orders or new rules."),
    "Collapse of Traditional Federal Research Infrastructure": (
        "Immediate Grant Terminations Disrupt Clinical and Environmental Research Pipelines",
        "Enacted appropriations, closures or restored awards show whether affected datasets and research programs can continue."),
    "Private Capital Drives AI Innovation Leadership": (
        "Private and State Funding Partially Replace Federal Grants in Select Disciplines",
        "Private compute pledges turn into funded projects and sustained access, with outcomes across disciplines."),
    "International Bodies and Regional Clusters Fill U.S. Void": (
        "China and India Emerge as Primary Sources of Climate and Ocean Science",
        "New cross-border programs take over a named research function or dataset previously sustained by U.S. agencies."),
    "Open-Source and Multi-Stakeholder Governance Emerges": (
        "Decentralized, Non-Federal Research Networks Replace Centralized U.S. Infrastructure",
        "A consortium takes durable responsibility for a public research resource and documents financing and accountability."),
}

PEER_RISK = "Peer Review System Collapse Through AI Submission Flooding"
CRYPTO_RISK = "Cryptographic Collapse Triggers Global Financial Quantum Ceasefire"
FRAGMENT_RISK = "Geopolitical Balkanization of Scientific Literature and Consensus"
Q3_CRYPTO_RISK = "Quantum Error Correction Breakthrough Triggers Global Digital Security Crisis"

def briefing_wildcards(records):
    """Carry the four risks actually discussed in the briefing onto its detail slides."""
    descriptions = {
        FRAGMENT_RISK: "If restrictions on sharing research fragment the literature across jurisdictions, editors may have less access to relevant evidence. Track documented exclusions from databases and changes to cross-border access. This carries the highest original Q4 impact rating.",
        PEER_RISK: "A sustained surge in submissions could overwhelm screening and delay review. arXiv's new submission limit concerns preprint moderation. Wiley can test its exposure using journal-level turnaround, completed reviews per invitation and citation-check error rates.",
        CRYPTO_RISK: "A future cryptographically relevant quantum computer could expose systems using vulnerable public-key cryptography. Improved logical memory is a technical milestone. Watch independently reproduced results on relevant workloads and evidence of migration to post-quantum systems.",
        "Curative Gene Therapy Creates Pre-Patent Obsolescence": "A durable cure could reduce demand for an existing therapy before patent expiry. For commissioning decisions, follow long-term safety, durability, reimbursement and uptake. The FDA's 6 November Zolgensma safety communication illustrates the importance of long-term monitoring.",
    }
    selected = {}
    for topic, items in records.items():
        for item in items:
            if item.get("title") in descriptions:
                selected.setdefault(topic, []).append(dict(item, description=descriptions[item["title"]]))
    assert sum(map(len, selected.values())) == len(descriptions)
    return selected


def review_data(snapshot, items):
    scenarios = snapshot["scenarios"]
    if set(SCENARIOS) != {entry["scenario"] for entry in scenarios}:
        raise ValueError("Q4 forecast comparison does not cover the saved scenarios")
    if set(READINGS) != set(SCENARIOS):
        raise ValueError("Q4 scenario readings do not match the reviewed forecast set")
    if any(entry["state"] != "qualified" for entry in scenarios):
        raise ValueError("Q4 forecast comparison expects qualified assessments")
    window = snapshot["bundle"]["whats_changed"]["coverage_shifts_auto"]["window"]
    if window != ["2026-09-21", "2026-11-09"]:
        raise ValueError("Q4 evidence window has changed")
    ratings = {entry["title"]: int(entry["impact_rating"])
               for entries in snapshot["eos_per_topic"].values() for entry in entries}
    note = (snapshot.get("data_quality_note") or "").replace("approved articles", "articles")
    read = re.search(r"The evidence read covered ([\d,]+) articles\.", note)
    if not read:
        raise ValueError("The reviewed Q4 publication is missing the evidence read total")
    candidates = sum(int(assessment["evidence_count"]) for assessment, _run, _prior in items)
    read_count = int(read[1].replace(",", ""))
    watch_items = list(snapshot["bundle"]["whats_changed"]["emerging"])
    if snapshot["hash"] != PUBLICATION_HASH:
        # The lead theme in each topic with screened clusters. Topic chapters
        # display the wider set; a removed theme is never revived by name.
        watch_items = [f"{a['topic']}: {a['surprises'][0]['label']}" for a, _, _ in items
                       if a.get("surprises")]
    watchlist = len(watch_items)
    named_clusters = sum(len(assessment.get("surprises") or []) for assessment, _run, _prior in items)
    coverage = (
        f"The six tracker assessment windows contained {candidates:,} candidate article–topic records. "
        "All six began on 21 September. Peer review counted 13,432 candidates through 31 October. "
        "The other five counted 79,603 through 9 November. "
        f"The brief’s evidence extraction read {read_count:,} article–topic records. Both counts sum "
        f"by topic. The editorial watchlist names {watchlist} themes. The companion deck profiles "
        f"{named_clusters} labeled tracker clusters."
    )
    return {
        "window": WINDOW, "topics": TOPICS, "sources": SOURCES, "background": BACKGROUND,
        "comparison_sources": {
            row[0]: next(url for title, url in SOURCES if title.startswith(prefix))
            for row, prefix in zip(TOPICS, COMPARISON_SOURCES)
        },
        "editorial_revision": "2026-11-23",
        "background_ledger_note": BACKGROUND_LEDGER_NOTE,
        "source_review_date": "2026-11-20",
        "us_policy_context": US + " The May proposal and September statute preceded the evidence window.",
        "scenario_map": SCENARIOS, "scenario_total": len(scenarios),
        "wildcard_total": len(ratings),
        "coverage": coverage, "candidates": candidates, "read_count": read_count, "watchlist": watchlist,
        "source_updates": (
            ("Long-term safety of gene therapy",
             "On 6 November the FDA reported product-related malignancy after Zolgensma. It continued to judge the benefits greater than the risks for approved uses. Long-term safety belongs in the assessment of curative therapies displacing existing treatments.", SOURCES[0][1]),
            ("Government financing for quantum technology",
             "India’s Technology Development Board agreed to provide ₹150 crore in optionally convertible debt to QNu Labs for secure communications and sensing. This is evidence of development financing. Commercial performance remains to be demonstrated.", SOURCES[1][1]),
            ("Preparation for post-quantum cryptography",
             "In Sectigo’s survey of 500 IT and security leaders, 78% expected major changes to public key infrastructure. This measures expectations about migration. It provides no estimate of when a quantum computer could break encryption.", SOURCES[2][1]),
        ),
        "watch_items": watch_items,
        "data_quality_note": "",
        "evidence_url": f"{EVIDENCE_BASE}?publication_hash={snapshot['hash']}&inline=true#evidence-sources",
        "risk_rows": (
            ("Q3 topic deck, slide 144", Q3_CRYPTO_RISK, 9),
            ("Q4", CRYPTO_RISK, ratings[CRYPTO_RISK]),
            ("Q4", PEER_RISK, ratings[PEER_RISK]),
            ("Q4 highest", FRAGMENT_RISK, ratings[FRAGMENT_RISK]),
        ),
    }


def update_event(event):
    """Return whether the copied ledger entry describes an in-window event."""
    if event.get("id") in (19661, 20078, 28158, 28159):
        return False
    if event.get("id") == 26586:
        event["source_urls"] = [SPRINGER_PROTOTYPE]
    if (
        event.get("actor") == "Congress"
        and "OMB" in (event.get("subject") or "")
        and event.get("action") in ("voted down", "temporarily blocked", "temporarily blocked from going into effect")
    ):
        return False
    if event.get("id") in (24834, 30239):
        event.update(
            action="finalized",
            subject="immediate access to peer-reviewed articles arising from eligible grants and Chair awards made on or after 1 January 2027",
        )
    if event.get("id") in (24834, 24850, 27120, 30239):
        event.update(
            event_date="2026-10-05",
            date_basis="stated",
            source_urls=list(dict.fromkeys([CANADA_ANNOUNCEMENT, *(event.get("source_urls") or [])])),
        )
    return True


def ledger_event(event, scenario, direction):
    """Project the checked event and its saved directional reasoning together."""
    links = [
        link for link in event.get("scenario_relevance") or []
        if link.get("scenario") == scenario and link.get("direction") == direction
        and not link.get("rejected") and not link.get("candidate") and link.get("rationale")
    ]
    if not links:
        raise ValueError(f"Missing evidence-link rationale for {scenario}, event {event['id']}")
    selected = links[-1]
    view = {key: event[key] for key in (
        "id", "actor", "action", "subject", "event_date", "date_basis", "confidence",
        "source_urls", "magnitude_value", "magnitude_unit", "show_corroboration",
    ) if key in event}
    view["event_key"] = str(EVENT_IDENTITIES.get(event["id"], event["id"]))
    view["source_event_ids"] = [event["id"]]
    view["classification_rationale"] = selected["rationale"]
    view["rationale_basis"] = "Saved source-audit rationale" if selected.get("hand") else "Saved link-judge rationale"
    if event["id"] == 19344 and scenario == PRIVATE_CAPITAL_SCENARIO:
        direction = "context"
        view["classification_rationale"] = FTC_CONTEXT
        view["rationale_basis"] = "Source review"
    if event["id"] in (29489, 29483, 12736):
        direction = "context"
        view["classification_rationale"] = (
            "The licensing agreement was executed in December 2025. These October reports describe "
            "the existing FYB206 partnership and count as one background item."
        )
        view["rationale_basis"] = "Source review"
    if scenario == FEDERAL_SCENARIO and event["id"] in NIH_DRAFT_EVENTS | NIH_RESPONSE_EVENTS:
        view["classification_rationale"] = (
            "The reported draft would add political review after NIH merit review, supporting the "
            "proposed-control part of the scenario. Implementation remains unverified."
            if direction == "confirms" else
            "The reported decision to drop the NIH draft weakens the proposed grant-veto mechanism."
        )
        view["rationale_basis"] = "Source review"
    if view["event_key"] == "26674":
        view.update(
            actor="Governor Gavin Newsom", action="signed",
            subject="SB 895 placing a $7.5 billion science and health research bond on the March 2028 ballot",
            event_date="2026-09-30", date_basis="stated", magnitude_value=None, magnitude_unit=None,
            source_urls=[NEWSOM_SOURCE, *(event.get("source_urls") or [])],
            classification_rationale=(
                "The bill proposes state research funding in response to federal cuts, supporting the "
                "regional-response part of the scenario. Bond funding depends on voter approval."
            ),
            rationale_basis="Source review",
        )
    return source_audit.review_event(view, scenario, direction)


def unique_ledger_events(events):
    """Merge verified report identities within a scenario before totals are computed."""
    result = {}
    for event in events:
        link, = event["scenario_relevance"]
        key = (link["scenario"], event["event_key"], link["direction"])
        if key not in result:
            result[key] = event
            continue
        previous = result[key]
        merged = event if str(event["id"]) == event["event_key"] else previous
        merged["source_event_ids"] = sorted(set(previous["source_event_ids"] + event["source_event_ids"]))
        merged["source_urls"] = list(dict.fromkeys([*previous["source_urls"], *event["source_urls"]]))
        merged["show_corroboration"] = True
        result[key] = merged
    # A single observation can address opposing components of a compound
    # scenario. Preserve both rationales and count that observation as context.
    grouped = {}
    for event in result.values():
        scenario = event["scenario_relevance"][0]["scenario"]
        grouped.setdefault((scenario, event["event_key"]), []).append(event)
    output = []
    for (scenario, _identity), records in grouped.items():
        directions = {event["scenario_relevance"][0]["direction"] for event in records}
        if len(directions) > 1:
            event = records[0]
            reasons = {record["scenario_relevance"][0]["direction"]: record["classification_rationale"]
                       for record in records}
            event["scenario_relevance"] = [{"scenario": scenario, "direction": "context"}]
            event["classification_rationale"] = (
                "This single observation has mixed or insufficiently distinct connections: "
                + " ".join(f"{label}: {reason}" for label, reason in reasons.items())
                + " It is counted once as context and excluded from directional totals."
            )
            event["rationale_basis"] = f"Source passage review, {source_audit.REVIEW_DATE}"
            event["source_event_ids"] = sorted({source_id for record in records for source_id in record["source_event_ids"]})
            event["source_urls"] = list(dict.fromkeys(url for record in records for url in record["source_urls"]))
            output.append(event)
        else:
            output.extend(records)
    return output


def merge_nih_reports(events, direction):
    """Count the September draft and the reported reversal once each."""
    confirming = direction == "confirms"
    ids = NIH_DRAFT_EVENTS if confirming else NIH_RESPONSE_EVENTS
    reports = [event for event in events if event.get("id") in ids]
    if not reports:
        return events
    sources = (["https://www.nytimes.com/2026/09/20/science/nih-omb-grants-bhattacharya-vought.html", COLLINS_LETTER,
                *(url for event in reports for url in event.get("source_urls") or [])]
               if confirming else NIH_RESPONSE_SOURCES)
    merged = {
        **reports[0],
        "actor": "Trump administration",
        "action": "reportedly drafted" if confirming else "reportedly backed away from",
        "subject": ("a separate executive order adding political review of NIH grants"
                    if confirming else "the separate draft NIH executive order"),
        "event_date": "2026-09-20" if confirming else "2026-09-23",
        "source_urls": list(dict.fromkeys(sources)),
        "show_corroboration": True,
    }
    return [
        merged if event is reports[0] else event for event in events
        if event is reports[0] or event.get("id") not in ids
    ]


def update_verdict(name, verdict):
    verdict["_wiley_source_reviewed"] = True
    verdict["_wiley_editorial_read"] = "Provisional. " + READINGS[name]
    info = (verdict.get("top_articles") or {}).get("deck_info") or {}
    # Test conditions are displayed as hypotheses; old generated assertions
    # must not masquerade as observations in an audited current-quarter ledger.
    info["primary_signal"] = SCENARIOS[name][1]
    if name == "Revenue Concentration Risk":
        signals = verdict["synthesis"]["key_signals"]
        verdict["synthesis"]["key_signals"] = [
            signal.replace("biosimilar entry cited", "generic or biosimilar competition cited") for signal in signals
        ]
    if name == "Credibility Crisis from AI Operations & Security Gaps":
        verdict["synthesis"].update(key_signals=["Documented citation errors and measured changes in reader trust",
            "Pilot results from at least three high-volume Wiley journals"],
            strategic_imperative="Before adopting automated checks, measure missed references, false alarms and time spent per manuscript.")
    if name == "Proprietary Inertia Persists":
        verdict["synthesis"].update(key_signals=["A named publisher reports a like-for-like decline in subscription revenue or share",
            "Repository usage changes following implementation of an access policy"],
            strategic_imperative="Model subscriber renewals, repository use and processing fees separately.")
    if name == FEDERAL_SCENARIO:
        verdict["synthesis"].update(
            key_signals=[
                "Publication of a final OMB grants rule",
                "A signed executive order creating an NIH grant review board",
                "An agency implements senior-appointee review for a named grant programme",
            ],
            strategic_imperative="Update author guidance if OMB issues a final rule or NIH grant review changes.",
        )


def update_bundle(bundle, review):
    """Revise editorial prose in the render copy of the audited snapshot."""
    bundle["_quarter_review"] = review
    bundle["exec_summary"]["letter"] = "\n\n".join((
        "More readers may reach a Wiley paper without visiting its journal. Canada’s new Tri-Agency rules allow authors with eligible awards to make a manuscript immediately available through a repository. Scholar Gateway already lets researchers find licensed papers from inside an AI assistant. If readers come to rely on either route, journal-site visits will tell Wiley less about how widely its work is used.",
        "That changes the evidence Wiley needs when it prices a service. If researchers buy and renew Scholar Gateway themselves, discovery can earn a fee of its own. If most use comes through libraries, the same service may help retain an institutional contract without raising its price. Japan’s OASE+ agreement with Elsevier illustrates a further option for libraries. They can negotiate how much their researchers may publish alongside what they can read.",
        "Wherever readers find a paper, its journal remains responsible for the published record. In an October PNAS audit of peer-reviewed papers, researchers found references to titles they could not locate. Software could flag doubtful titles at submission, leaving referees more time to judge whether the sources support the author’s conclusions. Routine screening is worth extending where authors can fix errors early. If clearing false alarms consumes the time saved, targeted checks make more sense.",
    ))
    bundle["strategic_overview"] = (
        "For Wiley’s medicines journals, the most valuable work after a patent expires may come from prescription and payment records. A manufacturer sees revenue fall as soon as its prices or volumes drop. A clinician needs to know which patients switched, when coverage began and what patients paid. A launch gives researchers a date from which to follow that change.\n\n"
        "Power-systems editors face a similar choice about which claims deserve an applied paper. Running a step faster on a quantum processor gives an engineer a method to investigate. Buying processing time becomes plausible only when the whole calculation competes with the best classical alternative at the accuracy the grid operator needs.\n\n"
        "For U.S. health research, commissioning decisions may precede any visible fall in submissions. An HIV journal can still receive papers from completed studies while fewer new trials enrol patients. Editors planning a future issue have more to learn from which cohorts have started than from this month’s manuscript total."
    )
    themes = bundle["cross_cutting_themes"]
    themes[0]["lead"] = "Earlier research on AI in review reports and reference lists"
    themes[0]["body"] = BACKGROUND
    themes[1]["lead"] = "The same paper can appear in a repository and earn a publication fee."
    themes[1]["body"] = ("Canada permits both routes. Open Research Europe, by contrast, offers eligible researchers fee-free publication. "
                         "When an author chooses another journal, ask which route they used before attributing the choice to price.")
    priorities = bundle["executive_decision_framework"]
    priorities[0]["headline"] = "Model repository uptake and publishing fee exposure"
    priorities[0]["body"] = (
        "Estimate how many authors with eligible Canadian awards might deposit in a repository. "
        "Use Wiley’s subscription renewals and publication-fee income to model the effect by title. "
        "Run a separate estimate for a hypothetical fee cap."
    )
    priorities[1]["headline"] = "Decide whether to expand citation checks"
    priorities[1]["body"] = ("Establish whether any journals ran the proposed pilot. If they did, compare the "
                             "errors caught, false positives and time spent per manuscript before adding titles.")
    priorities[2]["headline"] = "Choose which data partnerships to pursue"
    priorities[2]["body"] = ("Wiley can offer hosting and discovery services for openly deposited data in its Analytical Lab. "
                             "For separately licensed content, verify the rights Wiley holds before negotiating access. "
                             "Compare service uptake, licensing income and support costs when choosing partnerships.")
    bundle["expert_commentary"] = (
        "For a journal editor commissioning a dataset, a promise of open access leaves one important question unanswered. "
        "Can a reader obtain the data when the paper appears and repeat the analysis? Biohub’s initiative includes reported embargoes for commercial funders. "
        "Parse and Nomic plan to generate Cascade for licensing. Their October announcement leaves any preferential rights for the named partners unspecified. "
        "Before commissioning a methods paper on either resource, ask the authors which data a reader can obtain, on what date and under which licence. "
        "If the data carry an embargo, give its end date in the paper. If reuse requires a licence, tell readers how to obtain it."
    )
    themes[2].update(
        lead="Quantum performance depends on the task being timed.",
        body="Logical-memory fidelity, proposed architectures and practical workload advantage are "
             "different claims. Require reproducible comparisons with the best classical method "
             "and include the cost of error correction.",
    )
    themes[3]["lead"] = "A funding announcement tells a lab little about when work can start."
    themes[3]["body"] = (
        "Public awards, private compute pledges and controlled data partnerships coexist. "
        "Commitments are not disbursements, and a consortium's membership does not establish its governance rights."
    )
    changed = bundle["whats_changed"]
    # The comparison supplies Q4 dates but no dates or matched screening
    # definition for the older 968-story denominator.
    changed["coverage_shifts"] = []
    if "coverage_shifts_auto" in changed:
        changed["coverage_shifts_auto"] = dict(changed["coverage_shifts_auto"], lines=[])
    changed["emerging"] = review["watch_items"]
    changed["events"] = [
        "Canada finalized its Tri-Agency immediate-open-access policy — 5 October 2026; eligible awards start 1 January 2027.",
        "Springer Nature and Google DeepMind announced a reviewer-assistant prototype under test — 26 October 2026.",
        "Amgen reported Prolia Q3 sales down 45% year on year — 3 November 2026.",
        "Novartis reported Entresto Q3 sales down 38% in U.S. dollars — 27 October 2026.",
        "Teva and Samsung Bioepis agreed on up to $420 million in upfront and milestone payments plus a share of U.S. commercial profits — 3 November 2026.",
        "In a 16 October preprint, Quantinuum reported a best estimated logical-memory fidelity of 99.9995% per syndrome-extraction cycle. A commercial workload comparison remains open.",
        "RELX reported 6% underlying STM revenue growth for the first nine months of 2026 — 22 October 2026.",
    ]
    changed["event_ids"] = [24834, 26586, 25129, 29229, 25110, 23346, 26909]
    # Unchecked search leads remain in the frozen audit record. A final reader
    # brief should not present their assertions as additional news.
    changed["unchecked_events"] = []
    for key in ("unchecked_total", "unchecked_event_ids", "events_total"):
        changed.pop(key, None)


def update_summary(topic, summary):
    briefing = summary.get("topic_briefing") or {}
    if not briefing:
        return
    tension = (briefing.get("tensions") or [{}])[0]
    recommendation = (summary.get("strategic_recommendations") or [{}])[0]
    if topic == "Attacks on Expertise & Peer Review":
        briefing["headline"] = "Submission pressure makes screening and reviewer capacity an editorial priority"
        briefing["lede"] = (
            "arXiv capped submissions and Springer Nature and Google DeepMind announced a prototype "
            f"AI reviewer assistant. {PILOT}"
        )
        tension.update(body="Research Ireland reported difficulty handling AI-generated reviews. "
                       "The Springer Nature and Google DeepMind prototype leaves experts responsible for review.",
                       display="AI review tools increase the need to measure screening and reviewer workload.")
        briefing["intelligence_view"] = (
            f"Earlier research provides context. {BACKGROUND} Collect named pilot results, quality "
            "benchmarks and turnaround data. Scenario coverage remains incomplete."
        )
        recommendation.update(headline="Check the three-journal citation verification pilot",
                              rationale=PILOT)
    elif topic == "Open Science Transition":
        briefing["headline"] = "Immediate open access expands and Elsevier reports growth"
        briefing["lede"] = f"{CANADA} {ELSEVIER}"
        tension.update(body=f"{CANADA} {ELSEVIER}",
                       display="Immediate repository access and limits on author fees are separate policy levers.")
        briefing["intelligence_view"] = (
            "Track Canadian repository deposit and compliance, binding assessment-reform requirements, "
            "and any separately adopted restrictions on publishing fees. Search coverage remains incomplete."
        )
        recommendation.update(headline="Model repository uptake and fee caps separately", rationale=CANADA)
        if summary.get("next_steps"):
            summary["next_steps"][0]["action"] = (
                "Estimate repository uptake and Wiley revenue effects. Model potential limits on "
                "article processing charges as a separate change."
            )
    elif topic == "Scientific Publishing":
        briefing["headline"] = "Funder fee pressure grows as Elsevier reports STM growth"
        briefing["lede"] = f"{CANADA} {ELSEVIER} All five scenario assessments remain provisional."
        tension.update(body="Canada requires immediate access to peer-reviewed articles from eligible grants and Chair awards made on or after 1 January 2027. "
                       "Article processing charges remain eligible. Elsevier reported 6% STM growth.",
                       display="Access policy is changing. Elsevier’s results describe Elsevier.")
        recommendation.update(headline="Separate repository substitution from the impact of potential APC caps",
                              rationale=CANADA)
        if summary.get("next_steps"):
            summary["next_steps"][0]["action"] = (
                "Model immediate repository access and potential caps on article processing charges in separate scenarios."
            )
    elif topic == "U.S. Federal R&D Pullback":
        briefing["lede"] = f"{US} Track the implementation of both measures and agency appropriations."
        tension.update(body=US, display="The temporary OMB bar and the NIH draft order are separate measures.")
        briefing["intelligence_view"] = (
            "Watch for action on the OMB rule after the temporary bar, any signed NIH order, "
            "enacted FY2027 appropriations and continuity of research grants. Scenario coverage remains incomplete."
        )
        recommendation.update(headline="Track both grant-governance measures before updating guidance", rationale=US)
    source_audit.review_summary(topic, summary, canada=CANADA, us=US, pilot=PILOT, elsevier=ELSEVIER)
