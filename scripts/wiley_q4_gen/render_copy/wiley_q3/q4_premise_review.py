"""Quarterly evidence decisions for individually checked scenario premises."""

# One observation can have a different bearing on different forecasts.
DECISIONS = {
    "Regulatory Transparency Mandates": {
        "9186": ("context", "The prime minister initiated a review of incident response. No binding transparency requirement was announced."),
    },
    "Credibility Crisis from AI Operations & Security Gaps": {
        "editorial-pnas-reference-study": ("confirms", "The audit found suspect citations in earlier papers. It measures an integrity problem. Changes in reader trust and the origin of individual references remain unknown."),
    },
    "Hybrid Human-AI Validation Systems Emerge": {
        "editorial-review-prototype": ("confirms", "A publisher is testing an assistant with human reviewers. Accuracy, false positives and turnaround await pilot results."),
    },
    "Peer Review Systems Reaching Limits": {
        "editorial-arxiv-cap": ("context", "arXiv limited preprint submissions to manage moderation. Journal-specific submission volumes, reviewer invitations and turnaround remain unmeasured."),
    },
    "Open Infrastructure Transformation": {
        "9298": ("confirms", "Linking 43 graphs demonstrates interoperability within this network. Sustained usage and the cost of discovery remain unmeasured."),
    },
    "Legacy Publishing Model Under Pressure": {
        "24834": ("confirms", "The rule changes publication access for outputs from eligible awards made from January 2027. The revenue effect remains unmeasured."),
        "23379": ("confirms", "A named journal group announced a change in print distribution. Subscription renewals and revenue were outside the announcement."),
    },
    "AI-Powered Research Intelligence Emerging": {
        "editorial-wiley-scholar-gateway": ("confirms", "Wiley introduced an individual paid tier for research discovery. Cambridge offered institutional access. Paid uptake, renewal rates and revenue remain unknown."),
        "30125": ("confirms", "Elsevier reported subscriptions for its research platform. Institutional subscribers and people using features are different populations. Revenue and renewal rates remain undisclosed."),
        "26608": ("confirms", "A named publisher is piloting a way for researchers to retrieve scholarship through AI. Paid uptake remains unmeasured."),
        "23401": ("confirms", "CAS made its scientific retrieval integration available to Copilot customers. Renewal and revenue figures remain undisclosed."),
        "26586": ("context", "This pilot addresses journal peer review. It supplies no evidence of uptake of a research discovery product."),
        "16771": ("context", "The offer of free licences supplies no usage, paid adoption or renewal figures."),
        "16345": ("context", "The product serves clinicians. Licensing research articles for a clinical tool supplies no adoption measure for research discovery services."),
    },
    "Proprietary Inertia Persists": {
        "28993": ("confirms", "The developer withheld unrestricted access to its model weights and proposed sharing them with selected partners. This documents one access decision."),
        "21221": ("confirms", "The model licence restricts competing model-as-a-service provision, a documented limit on commercial reuse."),
        "24764": ("counters", "The European Commission expanded eligibility to publish fee-free through one public platform. Sector revenue and use of commercial platforms remain unmeasured."),
        "24834": ("counters", "The Canadian policy requires immediate access to papers from eligible awards made from January 2027. Its effect on subscriptions and fees remains unmeasured."),
        "26910": ("context", "This figure describes one publisher’s revenue mix at one point in time. It supplies no industry comparison or change following the Canadian rule."),
        "28357": ("context", "Access to this particular resource does not measure whether researchers or publishers reduced their dependence on proprietary systems."),
        "24668": ("context", "Access to this particular resource does not measure whether researchers or publishers reduced their dependence on proprietary systems."),
        "10734": ("context", "Access to this particular resource does not measure whether researchers or publishers reduced their dependence on proprietary systems."),
        "9298": ("context", "Access to this particular resource does not measure whether researchers or publishers reduced their dependence on proprietary systems."),
        "9175": ("context", "Access to this particular resource does not measure whether researchers or publishers reduced their dependence on proprietary systems."),
        "8936": ("context", "Access to this particular resource does not measure whether researchers or publishers reduced their dependence on proprietary systems."),
    },
    "Hybrid Models Gain Traction": {
        "29124": ("context", "Researchers from three affiliations collaborated on an open prototype. The paper provides no terms for an institutional agreement or access tier and no evidence of continuing use."),
        "24670": ("context", "The Deliverome team and a Coral Biosciences co-author produced an open resource. The publication gives no evidence of a formal institutional agreement, commercial access tier or continuing use."),
        "24701": ("confirms", "The partners announced plans to produce a shared dataset for licensing. Delivery, renewals and preferential access remain unverified."),
        "11766": ("confirms", "The released model is available under conditions that restrict commercial use. Those terms document selective access. Sustained use and renewals remain unknown."),
        "10734": ("confirms", "The released model is available under conditions that restrict commercial use. Those terms document selective access. Sustained use and renewals remain unknown."),
        "10916": ("confirms", "The research manuscripts were shared publicly while the underlying model remained internal. This is a concrete example of selective disclosure."),
        "28427": ("confirms", "The initiative combines a commitment to share research with embargoes for commercial funders. Usage and renewal outcomes remain unknown."),
        "8881": ("confirms", "Four companies founded AISB Bind. In the earlier Federated OpenFold3 project, five companies trained a model together while keeping their data private. Apheris reported the performance results for that earlier project."),
        "24668": ("confirms", "The named organisations joined a shared research effort. This documents collaboration at its announcement stage. Continued use, cost savings and agreement renewals remain unverified."),
        "24636": ("confirms", "The named organisations joined a shared research effort. This documents collaboration at its announcement stage. Continued use, cost savings and agreement renewals remain unverified."),
        "28352": ("context", "Circle's participation in EXIT-CVD was public by May. The October account described that existing membership."),
        "11685": ("confirms", "The named organisations joined a shared research effort. This documents collaboration at its announcement stage. Continued use, cost savings and agreement renewals remain unverified."),
        "11677": ("confirms", "The named organisations joined a shared research effort. This documents collaboration at its announcement stage. Continued use, cost savings and agreement renewals remain unverified."),
        "11503": ("confirms", "The named organisations joined a shared research effort. This documents collaboration at its announcement stage. Continued use, cost savings and agreement renewals remain unverified."),
        "10974": ("context", "OpenGrid brings partners together to develop electricity-grid software. The announcement gives no terms for access to shared research data or a publishing partnership."),
        "9626": ("context", "The alliance's July formation and its September move to the Linux Foundation both preceded this evidence window."),
        "9175": ("confirms", "Public and private partners delivered a shared structural biology resource. Its availability is documented. Sustained use remains unmeasured."),
        "28421": ("context", "A shared release is documented. The source provides no evidence of a hybrid access agreement, renewal or sustained use."),
        "28329": ("context", "A shared release is documented. The source provides no evidence of a hybrid access agreement, renewal or sustained use."),
        "28338": ("context", "The company joined a standards initiative. The announcement gives no evidence of an operating shared dataset or its access terms."),
    },
    "Revenue Concentration Risk": {
        "29395": ("confirms", "Keytruda and Keytruda Qlex together accounted for 47.6% of quarterly sales. This measures exposure to one product family. Post-expiry erosion remains unmeasured."),
        "12747": ("context", "The signed settlement grants future entry rights. The agreement provides no evidence of realised sales or an effect on originator revenue."),
        "25129": ("confirms", "Amgen reported a decline in originator Prolia sales and discussed pricing and sales deductions amid biosimilar entry. The result is specific to Prolia."),
        "29229": ("confirms", "Entresto sales fell amid generic competition. Other brands offset that decline at group level. The product and group results come from one earnings release."),
        "27012": ("confirms", "Management attributed a loss of share in Brazil to post-expiry competition. Its account differed for India and Canada."),
        "25142": ("confirms", "Biocon reported market share for a biosimilar competing with an originator in the U.S. This measures a competitive position, without a dollar estimate of lost originator sales."),
        "29332": ("confirms", "Two products accounted for 65.9% of quarterly revenue. This measures concentration at one company. Post-expiry erosion of these products remains unobserved."),
        "12651": ("confirms", "A competitor launched in the named market. This establishes market entry. The source gives no estimate of the effect on originator revenue."),
        "12618": ("confirms", "A competitor launched in the named market. This establishes market entry. The source gives no estimate of the effect on originator revenue."),
        "25020": ("confirms", "A competitor launched in the named market. This establishes market entry. The source gives no estimate of the effect on originator revenue."),
        "29822": ("context", "Sun Pharma sells generic lenalidomide. Its sales decline concerns competition between generic suppliers."),
        "25049": ("context", "Management gave a prospective assessment of exposure or protection. The statement supplies no realised post-expiry product result."),
        "29299": ("context", "Management gave a prospective assessment of exposure or protection. The statement supplies no realised post-expiry product result."),
    },
    "Biosimilar Partnership Models": {
        "12747": ("confirms", "Biocon secured contractual rights from Genentech to launch Pebrilzo on specified dates. Sales under the licence remain prospective."),
        "12651": ("confirms", "Two in-licensed products reached the Israeli market through Kamada. The single announcement documents two launches without disclosing sales."),
        "25155": ("context", "The partners announced this commercial agreement in January 2025. A 2026 account referred back to the existing arrangement."),
        "25110": ("confirms", "Two companies agreed to commercialise approved biosimilars. Payments dependent on milestones and future sales remain conditional."),
        "25083": ("confirms", "The partners signed a development agreement with options on candidates. The agreement establishes a collaboration. Exercised options, launches and sales require further evidence."),
        "12505": ("confirms", "A licensing and development agreement covers potential biosimilar candidates. This documents shared responsibilities at development stage."),
        "24947": ("confirms", "The agreement gives Biocon rights in additional markets. Local approvals and launches are separate milestones."),
    },
    "Ecosystem Business Models": {
        "12835": ("confirms", "An originator obtained a regulatory milestone for delivery of its treatment. Durable additional revenue from the formulation remains unmeasured."),
        "21902": ("confirms", "An originator licensed technology for long-acting delivery. The agreement documents a platform investment. Most potential payments depend on future milestones."),
        "29524": ("context", "An external provider investigated or offered a complementary treatment. The source does not document an originator-controlled service or revenue from an associated platform."),
        "22539": ("context", "An external provider investigated or offered a complementary treatment. The source does not document an originator-controlled service or revenue from an associated platform."),
        "21651": ("context", "An external provider investigated or offered a complementary treatment. The source does not document an originator-controlled service or revenue from an associated platform."),
    },
    "Geopolitical Portfolio Resilience": {
        "12583": ("confirms", "Sublicences place development options with manufacturers in nine countries. Actual production, deliveries and resilience to disruption remain unmeasured."),
        "25083": ("context", "A cross-border development agreement documents one sourcing relationship. Its effect on geographic diversification or disruption exposure remains unknown."),
    },
    "NISQ Limitations Sustain Classical Infrastructure": {
        "25489": ("confirms", "The bank reported the same stock selection in both test methods. The bank reported no production deployment. It gave no runtime or cost comparison and no reason for that decision."),
        "23111": ("confirms", "The preprint reviewed optimisation studies and identified a lack of convincing practical advantage in that corpus. This is a review finding."),
        "22910": ("context", "The September preprint documented the resolution limit before the window. October coverage described the same experiment. The study did not measure comparative cost or runtime."),
    },
    "Error Correction Unlocks Practical Applications": {
        "23346": ("confirms", "The vendor measured improved logical memory across tested code distances. This is evidence of better error correction in memory. Practical workload advantage remains untested."),
        "13433": ("confirms", "The vendor demonstrated entanglement using encoded qubits. A full computational workload with overhead and a matched classical result is still needed."),
        "29858": ("context", "The benchmark appeared in August and was revised on 3 September. The later company announcement repeated those results."),
        "26330": ("context", "IBM compared a published experimental baseline with the DOE competition target. The operation counts do not measure end-to-end performance on a practical workload."),
        "16144": ("counters", "The device team reported that its tested system had yet to reach threshold. This is a measured technical limitation on that hardware."),
        "editorial-20261016-qnu": ("context", "The agreement finances quantum communications and sensing. It reports no error-corrected computational workload or performance comparison."),
    },
    "Open Ecosystems vs. Proprietary Platforms": {
        "25267": ("confirms", "An open tool became available for the stated workflow. The release documents a software option. Comparative uptake and cross-vendor costs remain unknown."),
        "15601": ("confirms", "An open tool became available for the stated workflow. The release documents a software option. Comparative uptake and cross-vendor costs remain unknown."),
        "14447": ("confirms", "An open tool became available for the stated workflow. The release documents a software option. Comparative uptake and cross-vendor costs remain unknown."),
        "13429": ("context", "The open-source compiler was publicly downloadable on 2 September. Later coverage described the existing release."),
        "15492": ("context", "The compiler repository and its last September code update predate the evidence window. The exact day on which it was first made public is unverified."),
    },
    "Logical Qubit Transition Reshapes Roadmaps": {
        "23042": ("context", "The refrigeration equipment is compatible with up to 25 physical qubits. Its capacity supplies no evidence of an installed processor or a change in logical-qubit procurement."),
        "23346": ("confirms", "A vendor reported logical-memory fidelity across increasing code distances. This supplies a vendor measurement. A common cross-vendor comparison remains outstanding."),
        "13433": ("confirms", "The vendor gave logical and physical qubit counts in an entanglement experiment. Independent cost comparisons and procurement decisions remain undocumented."),
    },
    "Political Centralization of Research Funding": {
        "17192": ("counters", "Contemporaneous reporting described resistance to a specific draft NIH order. The formal disposition and the separate OMB rule are distinct questions."),
    },
    "Collapse of Traditional Federal Research Infrastructure": {
        "editorial-ahrq-finding": ("confirms", "GAO’s October finding documents an actual impairment of grant administration in fiscal 2025. The quarter’s new event was the finding."),
        "editorial-epa-settlement": ("counters", "The court granted preliminary approval to a settlement protecting named EPA awards already reinstated under an earlier injunction. The order documents a protective step. Final approval remained pending."),
        "editorial-hiv-renewals": ("confirms", "NIH reportedly asked four operating networks to defer a defined class of new studies. This restricted prospective study starts. Outcomes for enrolled trials, network continuity and manuscript submissions remained unmeasured."),
        "editorial-doe-open-call": ("context", "This DOE funding activity did not establish restoration of a named affected programme or continuity of the functions at risk."),
        "30882": ("context", "This DOE funding activity did not establish restoration of a named affected programme or continuity of the functions at risk."),
    },
    "International Bodies and Regional Clusters Fill U.S. Void": {
        "28427": ("context", "This international collaboration expanded its research commitments. The partners identified no transfer of a named U.S. federal research function."),
        "26674": ("context", "California placed a research bond before voters. Funding depends on approval in 2028. The bill identifies no cross-border transfer of a named federal research function."),
        "31041": ("context", "The partners signed a letter exploring standards cooperation. No named U.S. research function or dataset was transferred."),
        "30637": ("context", "A $39.9 million U.S. federal award funded plans to establish a regional manufacturing hub. The award supplies no evidence of another body taking over a federal function."),
        "editorial-climate-collection": ("context", "Scientific societies published research priorities for future U.S. climate assessments. The commentary did not transfer responsibility for a federal assessment."),
    },
}


# Excluded observations remain in the frozen audit record with their source IDs.
EXCLUSIONS = {
    "27413": "Hard-drive reliability is unrelated to confidence in scholarly peer review.",
    "11784": "The product release supplies no evidence about a transparency rule or its enforcement.",
    "29492": "Promotional or exploratory commentary gives no verifiable research or market outcome.",
    "21878": "Promotional or exploratory commentary gives no verifiable research or market outcome.",
    "21586": "Market opinion or a projection lacks a sufficiently specific, sourced product outcome.",
    "25204": "Market opinion or a projection lacks a sufficiently specific, sourced product outcome.",
    "29387": "Market opinion or a projection lacks a sufficiently specific, sourced product outcome.",
    "29553": "Market opinion or a projection lacks a sufficiently specific, sourced product outcome.",
    "21643": "Market opinion or a projection lacks a sufficiently specific, sourced product outcome.",
    "29392": "Market opinion or a projection lacks a sufficiently specific, sourced product outcome.",
    "12350": "Market opinion or a projection lacks a sufficiently specific, sourced product outcome.",
    "12371": "Market opinion or a projection lacks a sufficiently specific, sourced product outcome.",
    "24998": "Market opinion or a projection lacks a sufficiently specific, sourced product outcome.",
    "12791": "Market opinion or a projection lacks a sufficiently specific, sourced product outcome.",
    "24897": "Market opinion or a projection lacks a sufficiently specific, sourced product outcome.",
    "29299": "Market opinion or a projection lacks a sufficiently specific, sourced product outcome.",
    "23148": "Undated service descriptions, vendor aspirations or third-party projections give no verifiable performance milestone.",
    "16116": "Undated service descriptions, vendor aspirations or third-party projections give no verifiable performance milestone.",
    "29876": "Undated service descriptions, vendor aspirations or third-party projections give no verifiable performance milestone.",
    "15332": "Undated service descriptions, vendor aspirations or third-party projections give no verifiable performance milestone.",
    "26153": "Undated service descriptions, vendor aspirations or third-party projections give no verifiable performance milestone.",
    "13746": "Undated service descriptions, vendor aspirations or third-party projections give no verifiable performance milestone.",
    "15416": "Undated service descriptions, vendor aspirations or third-party projections give no verifiable performance milestone.",
    "25929": "Undated service descriptions, vendor aspirations or third-party projections give no verifiable performance milestone.",
    "23278": "Undated service descriptions, vendor aspirations or third-party projections give no verifiable performance milestone.",
}


# These editorial clarifications preserve the recorded source checks and classifications.
CONTEXT_WORDING = {
    "Hybrid Models Gain Traction": {
        "8837": "Xiaomi made training materials and code available. The release gives no evidence of a proprietary companion service or partnership.",
        "10751": "Only the first platform component had been released. The planned additions supply no evidence of continuing uptake or joint governance.",
        "24658": "The team shared some labels and tools from the audio project. The announcement gives no evidence of a continuing agreement with users of the dataset.",
        "26874": "The two releases make code and weights available. They give no terms for an institutional partnership or a paid access tier.",
        "28334": "The model announcement identifies a software release. It does not document terms for shared research or institutional access.",
        "28357": "Tencent published code and weights for its protein models. The release gives no measure of joint use by research partners.",
    },
    "Revenue Concentration Risk": {
        "12349": "These are second-quarter Entresto sales. The register counts the separately reported third-quarter decline among this quarter’s observations.",
        "21583": "Bristol Myers Squibb reported legacy-portfolio sales for the first half and second quarter. Both periods precede this review window.",
        "21985": "This product share measures Novo Nordisk’s concentration in 2025. An in-window change would require later sales figures.",
        "29130": "Ingrezza’s sales growth was a second-quarter result. It is a baseline for later product performance.",
        "29144": "Lilly’s figure covers company revenue in the second quarter. It gives no breakdown of patent exposure.",
        "29154": "Merck’s first-quarter sales provide an earlier comparison for the Keytruda family.",
        "29155": "The two products’ share of AbbVie sales measures concentration in the second quarter, before this evidence window.",
        "29156": "The Keytruda family sales figure covers Merck’s second quarter. The separate third-quarter release supplies the current exposure measure.",
        "29746": "Roche repeated its existing full-year outlook. A revised forecast or a realised sales figure would change the assessment.",
    },
    "NISQ Limitations Sustain Classical Infrastructure": {
        "13891": "RBC announced a research appointment, partnerships and a roadmap. It reported no performance results for a banking workload.",
        "15744": "ORCA compared the designability of generated proteins with a classical baseline. The result leaves the relative cost and runtime of the full workflow open.",
        "22268": "The experiments compared repeated measurements with a quantum method that omitted them. A classical forecast of the same series would provide the comparison this scenario needs.",
        "23036": "Shorter single-qubit gates preserved fidelity in this test. How much time that saves on a complete task remains unknown.",
        "23346": "The memory experiment measures errors in stored quantum information. It offers no comparison of production costs or application runtime.",
        "25797": "The partners signed a nonbinding agreement to evaluate annealing. The announcement reports no deployment outcome.",
        "25830": "IQM measured operation errors on its processor. The release gives no application-level speed or cost comparison.",
        "25946": "Packing circuits reduced time on the quantum hardware. The classical comparison concerned solution quality. The study did not establish a threefold speedup for the entire optimisation against a classical implementation.",
        "26105": "Toyota described funding it hopes to provide. The partners have yet to report the cost or runtime of a mobility application in this announcement.",
        "26320": "The result measures the accuracy of gates on one qubit. It gives no runtime for a complete application.",
        "29921": "The forecasters used the same test dates and features, but anonymisation left possible overlap with the model’s training data unresolved.",
        "30020": "SEEQC compared two decoding measures in a simulation against NVIDIA Ising alone. It did not time a complete workload on a physical processor.",
    },
    "Error Correction Unlocks Practical Applications": {
        "14729": "AgenticOS helps prepare experiments. Its release does not demonstrate how an error-corrected processor performs the experiment.",
        "15734": "The partners intend to explore further uses for XPro. They report no completed drug-research calculation using error-corrected qubits.",
        "15922": "The collaboration in Peru sets out research plans. No result from an error-corrected application accompanies the announcement.",
        "22844": "The Japanese partnership aims to encourage enterprise use. It identifies no operating workload that depends on error correction.",
        "26378": "Oracle invited registrations for a preview. Customer workload results and the cost of error correction are still open.",
        "29921": "The pilot tested financial forecasts. It did not isolate the contribution of quantum error correction to their accuracy.",
    },
}


def apply_decisions(events):
    for rows in events.values():
        rows[:] = [event for event in rows if event["event_key"] not in EXCLUSIONS]
        for event in rows:
            link, = event["scenario_relevance"]
            decision = DECISIONS.get(link["scenario"], {}).get(event["event_key"])
            if decision is None:
                if link["direction"] != "context":
                    raise ValueError(f"Unreviewed directional observation: {link['scenario']} / {event['event_key']}")
                wording = CONTEXT_WORDING.get(link["scenario"], {}).get(event["event_key"])
                if wording:
                    event["classification_rationale"] = wording
                continue
            direction, rationale = decision
            if direction != "context" and not "2026-09-21" <= event["event_date"] <= "2026-11-09":
                raise ValueError(f"Directional observation outside the quarter: {event['event_key']}")
            link["direction"] = direction
            event["classification_rationale"] = rationale
            event["rationale_basis"] = "Source and forecast premise reviewed, 20 November 2026"

