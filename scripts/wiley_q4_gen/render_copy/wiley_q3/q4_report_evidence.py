"""Source decisions that reconcile the narrative, scenario definitions and ledgers."""

HYBRID = "Hybrid Models Gain Traction"
REGULATORY = "Regulatory Transparency Mandates"
REGIONAL = "International Bodies and Regional Clusters Fill U.S. Void"
COLLAPSE = "Collapse of Traditional Federal Research Infrastructure"
QUANTUM = "NISQ Limitations Sustain Classical Infrastructure"
LIMITS = "Peer Review Systems Reaching Limits"
PUBLISHING = "Scientific Publishing"
PEER = "Attacks on Expertise & Peer Review"
FEDERAL = "U.S. Federal R&D Pullback"

READINGS = {
    "Credibility Crisis from AI Operations & Security Gaps": "Suspect references reached print in all five fields sampled by the October audit. A loss of confidence in the journals themselves would require evidence from readers.",
    "Hybrid Human-AI Validation Systems Emerge": "Springer Nature is testing an assistant for human referees. A comparison with unaided reviews could establish what it catches and how much time it saves.",
    "Decentralized Verification Networks Challenge Centralized Authority": "For this to affect Wiley, independent publishers would have to rely on a shared verification network and agree who resolves a disputed finding.",
    "Integrated Intelligence Networks Replace Traditional Peer Review": "A journal adopting a network in place of conventional review would provide a first test. Its decisions and appeals would show how authors can challenge a mistake.",
    "Quantum Verification & Predictive Expertise Markets": "This forecast has little bearing on Wiley’s procurement until a working service can verify scholarly claims in an independent test.",
    "Proprietary Inertia Persists": "Restricted licences and open releases coexist. Their relative use and effect on publishing revenue remain open.",
    HYBRID: "Research partnerships combine shared resources with conditions on access. Publisher co-governance and renewal outcomes remain untested.",
    REGULATORY: "The European Commission reported information requests and Australia opened a review of its response to AI incidents. Neither established a new disclosure obligation.",
    "Open Infrastructure Transformation": "At launch, NSF reported participation by more than 12 federal agencies and over 90 cross-sector partnerships. Sustained use and the effect on research costs remain unmeasured.",
    "Reputation Economy Emerges": "The reviewed evidence provides no hiring, promotion or funding decision based on a new reputation measure.",
    "Revenue Concentration Risk": "Amgen and Novartis reported sales declines for two exposed products. Merck derived 47.6% of quarterly sales from the Keytruda family. Its post-expiry sales impact remains open.",
    "Biosimilar Partnership Models": "Kamada launched two in-licensed biosimilars in Israel. Biocon secured future launch rights for Pebrilzo. Revenue from these arrangements remains undisclosed.",
    "Ecosystem Business Models": "Trials and licensing show work on complementary therapies and delivery technologies. Recurring ecosystem revenue is unverified.",
    "Geopolitical Portfolio Resilience": "Cross-border agreements create options for development and supply. Their effect on geographic revenue exposure is unmeasured.",
    QUANTUM: "Workload-specific studies identify continuing classical strengths. Hardware benchmarks alone cannot establish commercial advantage.",
    "Error Correction Unlocks Practical Applications": "Technical results advance error correction. The reviewed evidence does not establish a practical, end-to-end advantage.",
    "Open Ecosystems vs. Proprietary Platforms": "Open-source tools are available. Comparative adoption and vendor switching costs remain unmeasured.",
    "Logical Qubit Transition Reshapes Roadmaps": "Vendors reported encoded memory and entanglement milestones. Customer procurement decisions remain unverified.",
    "Quantum-Native Models Disrupt Industries": "The reviewed evidence supplies no recurring production result with gains against a matched classical alternative.",
    "Legacy Publishing Model Under Pressure": "Access obligations and a named move to digital-only publishing affect distribution. Wiley’s subscription impact is unknown.",
    LIMITS: "arXiv limited submissions to manage moderation. Wiley’s reviewer workload and the Q3 forecast of paper-mill authorship sales need separate evidence.",
    "Hybrid Open Access Models Fragmenting Market": "A fee-free journal provides another publishing route. The ledger supplies no comparative hybrid market-share result.",
    "AI-Powered Research Intelligence Emerging": "Wiley introduced a paid Scholar Gateway tier. Elsevier reported institutional subscriptions. Uptake of Wiley’s paid tier, renewals and product profitability remain unknown.",
    "Decentralized Validation and DAOs Disrupting Control": "The reviewed evidence provides no example of a decentralised organisation taking control of a journal.",
    "Political Centralization of Research Funding": "Opposition preceded the reported retreat from the NIH draft. The separate OMB rule faced a temporary statutory bar.",
    COLLAPSE: "Some grant functions were impaired while other funding routes continued. The evidence supports a mixed assessment across programmes.",
    "Private Capital Drives AI Innovation Leadership": "Public sponsors and private partners remain active. None of the 18 observations measures their relative innovation leadership.",
    REGIONAL: "Regions and scientific societies took specific steps. The evidence leaves broader replacement of federal functions unproven.",
    "Open-Source and Multi-Stakeholder Governance Emerges": "Mixed funding is observable. The reviewed announcements do not identify a transfer of governing authority.",
}

def decide(scenario, identity):
    if identity == 24834 and scenario in {"Proprietary Inertia Persists", "Legacy Publishing Model Under Pressure"}:
        label = "counters" if scenario == "Proprietary Inertia Persists" else "confirms"
        return label, "The policy requires immediate access for papers arising from eligible grants and Chair awards made on or after 1 January 2027. This changes access obligations. Wiley's own subscription and fee income remain unmeasured."
    if identity == 9175 and scenario in {"Proprietary Inertia Persists", HYBRID}:
        label = "counters" if scenario == "Proprietary Inertia Persists" else "confirms"
        return label, "The partners released a shared public research asset in the AlphaFold Database. The release establishes access and cross-sector participation. Sustained uptake and commercial returns remain unknown."
    if scenario == HYBRID and identity == 8976:
        return "context", "The authors examined model choices in papers acknowledging cloud credits. The analysis does not measure adoption or withdrawal from a hybrid platform or collaboration."
    if scenario == "Proprietary Inertia Persists" and identity == 28427:
        return "context", "The expanded partnership promises shared data with time-limited restrictions. The funding announcement does not establish how widely researchers can access the resulting data."
    if scenario == REGULATORY and identity == 11716:
        return "context", "The October speech reported earlier information requests. It did not announce a new request to the two named firms, a new mandate or a finding of noncompliance."
    if scenario == "Proprietary Inertia Persists" and identity == 29124:
        return "context", "An open specification for verifying model identity was released. It does not establish a change in access to a proprietary research platform or dataset."
    if scenario == "Open Infrastructure Transformation" and identity == 8976:
        return "context", "The study associates cloud-credit acknowledgements with model choice. It gives no measurement of interoperability, research-infrastructure performance or the cost of discovery."
    if scenario == REGULATORY and identity == 21355:
        return "context", "The president opposed additional regulation in a speech. The source identifies no transparency obligation withdrawn or blocked during the window."
    if scenario == "Hybrid Open Access Models Fragmenting Market" and identity == 16315:
        return "context", "Sage announced a fee-free journal under its existing community programme. This does not establish growth in hybrid journals' market share or integration of global infrastructure."
    if scenario == "Revenue Concentration Risk" and identity in {21576, 12714, 12382, 25204, 12747, 12466}:
        return "context", "A regulatory step or an analyst's expectation documents prospective competition. No commercial launch, reimbursement change or realised effect on the originator's revenue is reported."
    if scenario == HYBRID and identity in {26874, 29124, 24658, 24670, 28334, 10751, 8837, 28357}:
        return "context", "An openly released research asset is documented. The source supplies no companion proprietary tier, joint research agreement or change in research hiring that would establish a hybrid model."
    if scenario == REGULATORY and identity == 21362:
        return "context", "Access limits affected a specific investigation. The account establishes neither the adoption nor withdrawal of a transparency mandate."
    if scenario == REGIONAL and identity in {27154, 19263, 23698, 28427, 30882, 23441}:
        return "context", "The source documents domestic research activity. It identifies no international transfer of a federal research function and gives no comparison of regional or international leadership."
    if scenario == REGIONAL and identity == 30637:
        return "confirms", "A federal award funds a university-led regional manufacturing hub. It supports formation of a regional cluster. Federal sponsorship limits the inference that it replaces the federal role."
    if scenario == COLLAPSE and identity in {30583, 30467, 28427}:
        return "context", "The source describes partnerships or plans for new programmes. It does not document continued operation of a named existing federal research function, restoration of a grant or reversal of a loss."
    if scenario == QUANTUM and identity == 26330:
        return "context", "IBM compared two operation counts in an error-correction roadmap. This supplies no matched practical classical workload comparison."
    if scenario == "Error Correction Unlocks Practical Applications" and identity == 23111:
        return "context", "The review assesses quantum-assisted AI on current hardware. It gives no demonstration that error correction failed on a matched practical workload."
    if scenario == "Legacy Publishing Model Under Pressure" and identity == 23379:
        return "confirms", "The publisher announced a transition to digital-only publication. This directly supports the forecast's print-distribution component. Subscription income was not reported."
    if scenario == "Revenue Concentration Risk" and identity in {29395, 21900}:
        return "context", "An individual product's sales or a share-price movement alone gives no denominator for revenue concentration and no attribution of lost sales to patent expiry."
    if scenario == "Ecosystem Business Models" and identity == 12443:
        return "context", "Approval of a once-weekly insulin establishes a dosing option. The source does not report replacement of oral treatment, ancillary demand or an ecosystem revenue stream."
    return None

EXTRA = (
    (PUBLISHING, "AI-Powered Research Intelligence Emerging", "wiley-scholar-gateway", "2026-09-28", "Wiley", "introduced",
     "free and paid individual tiers for Scholar Gateway after its free pilot. On 29 September Cambridge offered access to an initial 700 members",
     "confirms", "Wiley made a paid research-discovery product available. Cambridge corroborates institutional access.",
     "https://www.wiley.com/en-us/insights/wiley-scholar-gateway-what-societies-should-know",
     "https://www.libraries.cam.ac.uk/news/connect-your-ai-tool-wiley-scholar-gateway"),
    (PEER, "Credibility Crisis from AI Operations & Security Gaps", "pnas-reference-study", "2026-10-26", "Topaz and colleagues", "published", "a PNAS audit of 500,000 papers in which 1,135 references from 619 papers were flagged as potentially fabricated; blinded expert review estimated 85.8% precision", "confirms",
     "The publication documents suspected integrity problems in the research record through March 2026. It does not establish AI authorship of individual references or measure readers’ trust.",
     "https://doi.org/10.1073/pnas.2623869123"),
    (PEER, "Hybrid Human-AI Validation Systems Emerge", "review-prototype", "2026-10-26", "Springer Nature and Google DeepMind", "announced", "a research partnership to test a peer-review assistant with human reviewers", "confirms",
     "A publisher is testing AI inside a human peer-review workflow. Results for accuracy, turnaround and adoption remain unreported.",
     "https://group.springernature.com/gp/group/media/press-releases/research-partnership-with-googledeepmind-to-support-peer-review/53891572"),
    (PUBLISHING, LIMITS, "arxiv-cap", "2026-10-01", "arXiv", "limited", "each submitting account to two new submissions per calendar month, alongside the existing limit of three active submissions", "confirms",
     "The cap is a concrete response to preprint moderation workload. It supplies evidence about one publishing workflow and gives no measurement of journal reviewer capacity.",
     "https://blog.arxiv.org/2026/10/01/updated-rate-limit-policy/"),
    (FEDERAL, REGIONAL, "climate-collection", "2026-09-22", "The American Meteorological Society and American Geophysical Union", "published", "the first U.S. Climate Collection commentary, identifying research priorities for future U.S. climate assessments", "confirms",
     "Two scientific societies delivered an assessment resource through their journals. This is a partial nonfederal response. It has no status as an official National Climate Assessment.",
     "https://www.ametsoc.org/ams/about-ams/news/news-releases/u-s-climate-collection-publishes-first-paper/"),
)

def add_events(events):
    patent_rows = events["Patent Cliffs"]
    for key in ("12651", "12747"):
        original = next(row for row in patent_rows if row["event_key"] == key)
        patent_rows.append(dict(original, scenario_relevance=[
            dict(scenario="Biosimilar Partnership Models", direction="confirms")
        ]))
    open_topic = "Open Science Transition"
    source = next(row for row in events[open_topic] if row["event_key"] == "9298")
    events[open_topic].append(dict(source,
        scenario_relevance=[dict(scenario="Open Infrastructure Transformation", direction="confirms")],
        classification_rationale="NSF linked 43 knowledge graphs across research domains through one open platform. This demonstrates technical interoperability within this network. Global uptake and discovery costs remain unknown.",
        rationale_basis="NSF platform announcement and scenario checked, 20 November 2026",
        source_urls=["https://www.nsf.gov/tip/updates/nsf-launches-open-knowledge-network-national-open-data", *source["source_urls"]]))
    for topic, scenario, slug, date, actor, action, subject, direction, reason, *urls in EXTRA:
        identity = "editorial-" + slug
        events[topic].append(dict(id=identity, event_key=identity, event_date=date, date_basis="stated",
                                  actor=actor, action=action, subject=subject, source_event_ids=[], source_urls=urls,
                                  scenario_relevance=[dict(scenario=scenario, direction=direction)],
                                  classification_rationale=reason, rationale_basis="Original source and scenario checked, 20 November 2026"))
