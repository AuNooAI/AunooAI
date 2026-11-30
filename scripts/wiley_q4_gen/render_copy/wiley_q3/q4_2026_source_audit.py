"""17 November review of the saved Q4 source passages and primary headline sources.

This is a publication correction layer, scoped by the caller to one frozen hash.
It does not alter the original extraction, link judgments or forecast definitions.
Context remains inspectable but contributes to neither directional total.
"""

from . import q4_private_capital
from . import q4_report_evidence
from . import q4_reviewed_sources

REVIEW_DATE = "2026-11-17"
NOTE = (
    "Initial source review 17 November 2026. Evidence classifications reviewed 20 November 2026. Topic briefings edited 23 November 2026. Directional counts describe distinct observations "
    "bearing on a specified part of a forecast; they are not votes, probabilities or "
    "independent replications. Proposals, company reports and research results are "
    "identified as such. Earlier material, uncertain event dates and adjacent evidence "
    "remain context and are excluded from directional totals. Where the event date "
    "is unverified, the context date is the article date. All 29 assessments remain provisional."
)

# A release and its features, or a programme and its announced contributions,
# are one observation per scenario. Separate periods and independently signed
# agreements are not combined merely because they share an actor.
GROUPS = (
    (19506, 30765),
    (24701, 24703),
    (30125, 27126),
    (16771, 16723),
    (27097, 30147),
    (28427, 11031, 19138, 19194, 19140, 19141, 28871, 11030, 11040, 28428),
    (17488, 30775),
    (29858, 13185),
    (23346, 23294, 26334, 23297),
    (13540, 13512),
    (23111, 23112),
    (13433, 13527, 13521, 13434, 25284),
    (12747, 12776, 12777),
    (12618, 12613),
    (12505, 12507, 25136, 12508),
    (22539, 29612, 29637),
    (21900, 12303, 29163, 21978, 12369, 29167),
    (12301, 29400),
    (28357, 28848, 28849),
    (9175, 9177),
    (30654, 10563, 10729, 10675),
    (8881, 8882, 8883),
    (8976, 8977),
    (28334, 11750),
    (30882, 23786, 30879),
)

CONTEXT = {}


def _context(ids, reason):
    for event_id in ids:
        if event_id in CONTEXT:
            raise ValueError(f"Duplicate review decision {event_id}")
        CONTEXT[event_id] = reason


_context((20369,),
         "The authors' Lancet citation audit was published in May 2026. October coverage "
         "does not make its 4,046 fabricated references a new Q4 finding.")
_context((5813,), "The article recalls the earlier Hindawi retraction crisis; it identifies no new in-window retraction action.")
_context((27413,), "The September fleet report measures Q2 disk failures. Disk reliability provides no evidence about the credibility of research or public trust.")
_context((20372,), "The September account totals retractions across 2026, most in August. It provides no separate count for the evidence window.")
_context((27055,), "IBM’s 5 November update cites a target for the Department of Energy’s Q Competition, launched on 17 September. The target is a programme objective. The measured 438 operations are recorded separately.")
_context((9631, 20474), "The companies describe voluntary security engineering. The source identifies no regulator requiring disclosure and no new obligation to provide access to research.")
_context((12263,), "The developers date the initial open release to July 2025 and version 2.0 to May 2026. October coverage of the research supplied no new open release.")
_context((26303,), "The co-design platform integrates classical and quantum hardware. Its launch gives no comparison showing that noisy quantum limitations drove continued reliance on classical computing.")
_context((23706, 23415, 16912), "The draft NIH order was publicly reported by 20 September, before the evidence window. The subsequent congressional response and reported reversal are separate developments.")
_context((20852,), "The authors reported unusual patterns among papers with features of suspected paper-mill output in their 26 May preprint. The estimate is earlier research, and does not verify fabricated citations in each flagged paper.")
_context((20814,), "An EHR connection demonstrates access to a tool, not a tested human–AI validation process, its accuracy or its review outcomes.")
_context((28161, 20383), "The article describes an existing review policy without establishing a new in-window adoption date. It is background policy, not a new Q4 intervention.")
_context((6727,), "The removal of influence accounts concerns state-linked propaganda; the passage does not establish an attack on corporate research communications or a change in trust in expertise.")
_context((27107, 27106), "The article recalls earlier funder fee policies. No new in-window policy decision is established by the cited passage.")
_context((30297,), "Withdrawal of faulty preprints is an integrity incident, not a measurement of journal submission volume, reviewer capacity or turnaround.")
_context((23411,), "Planned open-review software features do not establish a capacity limit or the outcome of a deployed review system.")
_context((23379,), "Ending print delivery says nothing about subscription retention or revenue. It cannot counter the publishing business-model pressure claim.")
_context((16462,), "The July amended complaint records allegations. A court finding on those allegations or a new filing during the evidence window would be a separate event.")
_context((30819,), "The source explicitly dates the AI Action Plan to July 2025. October coverage is historical context.")
_context((30370, 19232, 23417, 16918, 23433),
         "This report recalls legal or congressional resistance but does not establish a distinct action in the 21 September–9 November window. Earlier decisions are not new Q4 counter-events.")
_context((19674,), "This institution's defence-funding increase is not a measure of private AI investment, innovation output or leadership.")
_context((30432, 30982), "A proposed federal AI regulatory measure is neither enacted policy nor evidence of public or private AI innovation leadership.")
_context((30762,), "A request to fund a safety institute is lobbying, not an awarded research budget or an innovation outcome.")
_context((19344,), "The FTC statement concerns incident disclosure and provides no measure of private funding, innovation output or leadership.")
_context((17488, 30775, 31075), "The statement concerns international AI governance or incident notification. It does not show another body taking over a U.S. research function.")
_context((19092, 17822), "State AI regulation does not demonstrate replacement research funding, a new research cluster or transfer of a federal research function.")
_context((30765, 19506), "An announced federal AI governance initiative does not establish an international or regional takeover of U.S. research capacity.")
_context((23668,), "This aggregate summit package overlaps separately recorded programme and award announcements. It remains context rather than an additional independent funding observation.")
_context((23783,), "This December 2025 federal investment announcement predates the window. It identifies no transfer of an existing U.S. research function.")
_context((15583,), "The source describes a proposed architecture and a decoder proof of concept using synthetic measurement data. It does not report an implemented 100-logical-qubit computer or demonstrated practical advantage.")
_context((14409,), "The vendor's 'digital qubit' count is not a verified count of fault-tolerant encoded logical qubits. No such equivalence or practical advantage is established.")
_context((30041,), "The retrospective account does not establish when the grant was awarded or demonstrate a practical fault-tolerant workload.")
_context((13970,), "The report recalls earlier RNA-modelling work without establishing a new in-window result or practical quantum advantage.")
_context((25929, 15416), "The stated commercialisation horizon is a forward-looking opinion, not a measured deployment result or a newly observed delay.")
_context((22658, 15332), "Hardware portability or vendor neutrality alone does not establish an open-source licence or displacement of proprietary platforms.")
_context((13141,), "The partners announced plans for device-specific modelling. Adoption and comparative performance of the estimator remain unknown.")
_context((23042,), "An educational physical-qubit installation does not counter an industry transition toward logical-qubit benchmarks.")
_context((29144, 29130, 29156, 29155, 29154, 21583, 29250, 24895, 21985,
          12349, 12350, 29746, 24897),
         "The cited passage reports an earlier reporting period or repeats an earlier loss-of-exclusivity outlook. It is historical background, not a new Q4 disclosure.")
_context((29553,), "This is an analyst's prospective exposure estimate rather than a new realised product-sales or patent-expiry event.")
_context((12768,), "The passage describes an existing reformulation strategy without establishing a new dated development or approval milestone.")
_context((25155,), "This is an existing Teva–Samsung arrangement, not a new Q4 agreement. The Soliris biosimilar is EPYSQLI, not the hepatitis C drug Epclusa.")
_context((29489, 29483, 12736), "The FYB206 licensing agreement was signed in December 2025; these October reports concern the existing agreement.")
_context((25018,), "Sandoz and Henlius announced this agreement on 17 August 2026, before the evidence window. Later coverage is background.")
_context((27001,), "BMS and Hengrui announced their 13-programme agreement on 12 May 2026. November coverage does not make it a new Q4 agreement.")
_context((29497,), "The account says the prescription study was conducted earlier in the year; a new in-window study result is not established.")
_context((29561,), "The article recalls the SOLAR patient-preference finding without establishing a new in-window study. Preference is also not measured ecosystem revenue.")
_context((29492,), "This commercial promotional account supplies no inspectable study methods supporting a market-growth finding.")
_context((21878,), "Exploring a hair-loss market does not establish a GLP-1-associated service ecosystem or realised ancillary revenue.")
_context((12301, 29400, 12791), "A pipeline or growth plan is a prospective response; it does not establish reduced revenue concentration or realised diversification.")
_context((12331, 12332), "These remarks describe existing patent exposure or existing off-patent markets, not a newly observed expiry or sales outcome.")
_context((29392, 21643), "The passage describes accumulated share-price pressure or general competitive conditions without identifying a distinct new in-window operating result.")
_context((29387,), "The cited passage describes competitive background without establishing the date or terms of a distinct analyst rating change.")
_context((21586,), "The commentary gives no reporting period for its new-product growth claim. It cannot establish a new Q4 diversification result.")
_context((29564,), "The regulator approved the product before the evidence window. October financial coverage referred back to that approval.")
_context((24850,), "Absence of a mandatory assessment reform is not evidence that a proprietary publishing model is dominant or that prestige-based assessment increased.")
_context((24866,), "The article recalls cancellation of an earlier AI policy without identifying a new action inside this evidence window.")
_context((10728,), "The December 2025 enactment predates the evidence window. The record supplies no in-window enforcement result.")
_context((9186,), "The passage predicts pressure for tougher privacy rules; it does not document a government vow, enacted rule or enforcement action.")
_context((21424,), "An analyst's opinion about governments' incentives is not an observed policy or research-access outcome.")
_context((11784,), "A vendor's closed-source release is not evidence of an enacted transparency mandate or its enforcement.")
_context((21440,), "A voluntary third-party assessment framework is not a binding government transparency requirement or a reported independent assessment result.")
_context((21054,), "Free academic access to a proprietary service does not establish open licensing of the software, data or model.")
_context((28932,), "This passage describes software developed over the preceding year without establishing a new in-window release.")
_context((12102,), "The passage describes existing open-weight product availability without identifying a distinct new release in the window.")
_context((30654, 10563, 10729, 10675), "These accounts describe the same voluntary White House industry framework. It is neither a binding transparency mandate nor proof of open research governance.")
_context((22985,), "HSBC announced the 34% bond-trading trial result on 25 September 2025. October 2026 coverage is background; it is also a comparative quantum result, not evidence of a failed quantum trial.")
_context((13743,), "Quantinuum announced Helios and its 48 error-corrected logical qubits on 5 November 2025. The September 2026 article repeats that earlier milestone.")
_context((13344,), "This half-year-results passage recaps an existing bank partnership without dating a new agreement. It does not demonstrate an error-corrected practical application.")
_context((24998, 12371), "The passage describes an existing competitive or patent-exposure position rather than a newly dated change. It remains background to product concentration.")
_context((13746,), "This is an analyst's forward-looking commercialisation opinion, not a measured workload or deployment result.")
_context((22035, 12974), "QuEra's primary release is posted 22 September but its announcement is datelined 17 September, before this window. A newly made in-window agreement is not established.")
_context((13335,), "Pasqal's differential-equation result was publicly reported in May 2026. The 24 September half-year-results account is a recap, not a new Q4 experiment.")
_context((23073,), "The 8% retention and 40-fold error-reduction results were already public in the 15 December 2025 preprint. The October 2026 journal publication is identified as later publication of earlier research, not a new Q4 experimental finding.")
_context((23271,), "IBM announced the Starling and later logical-qubit roadmap in June 2025. This October account does not establish a revised target.")
_context((13718,), "IonQ introduced Superion and its 2027-delivery plan on 8 September 2026, before this evidence window. The later article recalls that plan.")
_context((13568,), "QuEra announced Libra and its planned 2028 availability on 15 June 2026. September coverage is background.")
_context((23278, 29876, 23148, 16120, 16116),
         "The source describes a prospective hardware target or existing architecture but does not date a new in-window target change or implemented milestone. It remains roadmap context.")

# Evidence that is relevant to one forecast can be adjacent to another.
SCENARIO_CONTEXT = {
    "NISQ Limitations Sustain Classical Infrastructure": (
        (26320, 25405, 23294, 23346, 26334, 23036, 25946, 26105, 25830,
         15744, 25841, 30020, 13528, 13345, 29921, 15745, 22268, 13540,
         13512, 13335, 13108, 29858, 13185, 25320, 25304, 14435, 13891,
         25797, 13743),
        "A hardware improvement, benchmark, partnership or decoder result does not by itself "
        "establish or refute sustained classical dominance on a matched practical workload."
    ),
    "Error Correction Unlocks Practical Applications": (
        (15734, 22844, 14729, 15922, 26153, 29921, 26378, 26394, 25304),
        "The passage describes an application experiment, product, partnership or estimate "
        "without demonstrating an error-corrected practical workload and its overhead."
    ),
    "Open-Source and Multi-Stakeholder Governance Emerges": (
        (30882, 23786, 19140, 19194, 23441, 28427, 11031, 19138, 19141,
         28871, 11030, 11040, 28428),
        "A funding or consortium announcement does not establish shared decision rights, "
        "open governance or replacement of a federal research resource."
    ),
}

# Each connection is deliberately limited to a testable part of the compound
# forecast. No event count establishes the complete forecast or a causal effect.
COMPONENTS = {
    "Credibility Crisis from AI Operations & Security Gaps": (
        "a reported integrity failure in the research record, not a measured decline in public trust",
        "the specific failure or reliability claim, not a measurement of trust in peer review"),
    "Hybrid Human-AI Validation Systems Emerge": (
        "an observed attempt to combine AI with expert work, not validated accuracy or adoption at scale",
        "a documented limitation of AI-assisted expert work, not proof that every hybrid system fails"),
    "Decentralized Verification Networks Challenge Centralized Authority": (
        "a distributed validation experiment, not replacement of established authority",
        "a specific limit on distributed validation, not a general rejection of it"),
    "Integrated Intelligence Networks Replace Traditional Peer Review": (
        "a continuous validation experiment, not replacement of conventional peer review",
        "continued use of conventional review, not proof against all future integrated systems"),
    "Quantum Verification & Predictive Expertise Markets": (
        "a named verification experiment, not an operating scholarly verification market",
        "a specific obstacle to the proposed verification mechanism"),
    "Proprietary Inertia Persists": (
        "a specified proprietary access or revenue arrangement, not market-wide dominance",
        "a specified open release or access rule, not demonstrated market displacement"),
    "Hybrid Models Gain Traction": (
        "a specified shared research asset, research-use licence or research collaboration in the selective-openness part of this compound forecast, not demonstrated commercial returns or shared governance",
        "a specified restriction on sharing, not the failure of all hybrid models"),
    "Regulatory Transparency Mandates": (
        "a specific disclosure demand or security-accountability mechanism; voluntary industry work is not a government mandate",
        "a specified limit on independent scrutiny, not a measured change in all research regulation"),
    "Open Infrastructure Transformation": (
        "a specified open resource or collaborative infrastructure launch, not sustained adoption or a complete transformation",
        "a specified restriction on open infrastructure; observational associations do not establish causation"),
    "Reputation Economy Emerges": (
        "a named evaluation experiment, not adoption in hiring or funding decisions",
        "a specified obstacle to reputation-based evaluation"),
    "Revenue Concentration Risk": (
        "a named product's reported exposure or performance, not evidence of an industry-wide revenue collapse",
        "reported diversification or continuing product protection, not elimination of patent-cliff risk"),
    "Biosimilar Partnership Models": (
        "a specified licensing, supply or development agreement, not realised sales or proof that partnerships caused uptake",
        "a separate price or policy driver of uptake, not proof that partnerships have no role"),
    "Ecosystem Business Models": (
        "a specified formulation, delivery, trial or service development, not demonstrated durable ecosystem revenue",
        "a specific alternative to the injectable or service component, not rejection of the entire business model"),
    "Geopolitical Portfolio Resilience": (
        "a specified cross-border licensing or manufacturing development, not demonstrated supply resilience",
        "a specified geographic exposure or concentration, not a complete portfolio risk assessment"),
    "NISQ Limitations Sustain Classical Infrastructure": (
        "a specific overhead, scaling limit or classical comparison, not a universal claim about every quantum workload",
        "a reported practical quantum use; annealing results do not establish gate-based NISQ advantage"),
    "Error Correction Unlocks Practical Applications": (
        "a measured error-correction milestone or explicitly announced enabling collaboration, not proven practical commercial advantage",
        "a measured error, resource overhead or classical comparison limiting a specified approach, not all error-correction architectures"),
    "Open Ecosystems vs. Proprietary Platforms": (
        "a specified open-source or open-resource release, not proven ecosystem dominance",
        "a specified proprietary restriction, not an industry-wide loss of portability"),
    "Logical Qubit Transition Reshapes Roadmaps": (
        "a reported logical-qubit result or an explicitly future vendor roadmap, not an independently verified commercial outcome",
        "a specified obstacle to encoded logical-qubit scaling, not a direct comparison of all vendors"),
    "Quantum-Native Models Disrupt Industries": (
        "a named quantum application experiment, not recurring commercial advantage",
        "a specified limitation on production use"),
    "Legacy Publishing Model Under Pressure": (
        "a specified access policy affecting publishing, not measured subscription losses",
        "Elsevier's own reported results, not Wiley or the publishing market as a whole"),
    "Peer Review Systems Reaching Limits": (
        "a specific review workload or moderation pressure, not proof that the entire peer-review system has failed",
        "a specific capacity response, not a measured recovery of the whole system"),
    "Hybrid Open Access Models Fragmenting Market": (
        "a named publishing route or policy difference, not measured market fragmentation",
        "a specified constraint on hybrid access, not the failure of all such models"),
    "AI-Powered Research Intelligence Emerging": (
        "an announced tool, integration or company-reported adoption update, not independently verified renewal, revenue or quality gains",
        "a specified limit on a research-intelligence product"),
    "Decentralized Validation and DAOs Disrupting Control": (
        "a named distributed validation experiment, not widespread DAO control",
        "a specific obstacle to distributed scholarly validation"),
    "Political Centralization of Research Funding": (
        "a specified proposed political-control mechanism, not a signed or implemented order",
        "a specified resistance or reversal, not restoration of every affected grant"),
    "Collapse of Traditional Federal Research Infrastructure": (
        "a specified institution or programme's loss, not a national infrastructure collapse",
        "continued funding of a named federal research function, not restoration of the entire system"),
    "Private Capital Drives AI Innovation Leadership": (
        "a specified private funding commitment, not measured private-sector innovation leadership",
        "continued public AI research activity, not proof that private funding is unimportant"),
    "International Bodies and Regional Clusters Fill U.S. Void": (
        "a specified regional response or standards initiative, not demonstrated takeover of a U.S. research function",
        "continued federal research support, not proof that all regional gaps are filled"),
    "Open-Source and Multi-Stakeholder Governance Emerges": (
        "a specified shared-governance mechanism, not merely the presence of several funders",
        "a specified governance restriction, not rejection of collaborative research"),
}

LANCET = "https://www.maxtopaz.com/citadel/original-study"
RELX = "https://www.relx.com/media/press-releases/year-2026/trading-update-oct"
RELX_SEMINAR = "https://www.relx.com/~/media/Files/R/RELX-Group/documents/investors/stm-seminar-2026-transcript-final.pdf"
IBM = "https://www.ibm.com/quantum/blog/ornl-amd-error-correction-co-design-platform"
QUANTINUUM = "https://www.quantinuum.com/blog/quantinuum-closes-in-on-one-million-error-free-operations"
CASCADE = "https://www.parsebiosciences.com/news/parse-biosciences-and-nomic-announce-100-million-cell-multimodal-ai-ready-dataset-for-immune-biology/"
BMS = "https://investors.bms.com/iframes/press-releases/press-release-details/2026/Bristol-Myers-Squibb-and-Hengrui-Pharma-Announce-Strategic-Agreements-to-Advance-Innovative-Medicines-Across-Oncology-Hematology-and-Immunology-2026-vNsoGgwkDc/default.aspx"
SANDOZ = "https://www.sandoz.com/sandoz-announces-strategic-collaboration-henlius-10-biosimilars-further-expanding-industry-leading/"

TEVA_FILING = "https://www.sec.gov/Archives/edgar/data/818686/000081868626000006/teva-20260930.htm"
CIRCUIT_PACKING = "https://arxiv.org/abs/2610.10772"
PATCHES = {
    25320: dict(actor="Bull and Alice & Bob", action="announced the signing of",
                subject="a memorandum to extend their collaboration on quantum computing and HPC integration",
                event_date="2026-06-24", source="https://www.bull.com/en/press-releases/bull-and-alice-bob-partner-up-to-bring-quantum-computers-into-hpc?hs_amp=true"),
    25946: dict(action="reported in a preprint that",
                subject="packing circuits cut quantum-hardware execution time by about a factor of three in their hybrid optimisation experiment",
                event_date="2026-10-07", source=CIRCUIT_PACKING),
    29439: dict(actor="Cipla", action="announced", subject="an exclusive U.S. licensing and supply partnership with Qilu for a proposed pembrolizumab biosimilar", event_date="2026-09-03", source="https://www.prnewswire.com/news-releases/cipla-announces-exclusive-partnership-with-qilu-pharmaceutical-for-the-licensing-and-supply-of-biosimilar-to-keytruda-pembrolizumab-in-the-us-302869221.html"),
    29442: dict(actor="GSK", action="set", subject="a target of £1.9 billion in annual savings to be fully realised by 2029", event_date="2026-07-28", source="https://www.sec.gov/Archives/edgar/data/1131399/000165495426006949/a1493o.htm"),
    28329: dict(actor="OpenAI", action="introduced", subject="MentalHealthBench, a public evaluation dataset developed with more than 80 licensed mental health experts across 22 countries", source="https://openai.com/index/introducing-mentalhealthbench/"),
    30637: dict(actor="Penn State", action="announced", subject="a $39.9 million U.S. Economic Development Administration award to establish the DuBois regional manufacturing hub", event_date="2026-10-26", source="https://dubois.psu.edu/story/25291/2026/10/26/penn-state-lead-dubois-center-innovation-regional-manufacturing-hub"),
    31041: dict(actor="ETSI, TTC and TTA", action="announced", subject="a letter of intent to explore a global partnership for AI standards", event_date="2026-11-02", source="https://www.etsi.org/newsroom/press-releases/etsi-ttc-and-tta-explore-new-global-partnership-for-standardisation-in-artificial-intelligence/"),
    25110: dict(actor="Teva and Samsung Bioepis", action="announced",
                subject="a U.S. agreement for two approved biosimilars with up to $420 million in upfront and milestone payments, plus a share of U.S. commercial profits",
                event_date="2026-11-03", source=TEVA_FILING),
    23379: dict(actor="The American Association of Neurological Surgeons", action="announced", subject="that its neurosurgery journals would move to digital-only publication from January 2027, with print ending after December 2026", event_date="2026-10-05", source="https://www.newswise.com/articles/aans-announces-publishing-partnership-with-oxford-university-press-for-journal-of-neurosurgery-publishing-group"),
    19263: dict(actor="The White House", action="announced",
                subject="$2.4 billion in industry commitments of computing resources and tools for the federal Genesis Mission, including a $1 billion NVIDIA pledge",
                event_date="2026-10-08", source="https://www.whitehouse.gov/fact-sheets/2026/10/fact-sheet-trump-administration-announces-the-most-ambitious-set-of-science-initiatives-this-century/"),
    29214: dict(actor="Australia’s Therapeutic Goods Administration", action="registered",
                subject="oral Wegovy tablets, adding a delivery option for semaglutide", event_date="2026-11-03",
                source="https://www.tga.gov.au/resources/artg/522753"),
    29640: dict(actor="Novo Nordisk", action="reported",
                subject="a mean 4.1% weight reduction after three months among patients who switched from injections to oral Wegovy in an observational study",
                event_date="2026-09-30", source="https://www.novonordisk.com/news-and-media/news-and-ir-materials/news-details.html?id=917136"),
    19506: dict(actor="President Trump", action="announced",
                subject="the Super Intelligence Force to coordinate federal activity on AI",
                event_date="2026-10-04",
                source="https://abcnews.com/Politics/president-donald-trump-announces-creation-super-intelligence-force/story?id=136986122"),
    30819: dict(actor="The White House", action="released",
                subject="America’s AI Action Plan, identifying more than 90 federal policy actions",
                event_date="2025-07-23",
                source="https://www.whitehouse.gov/releases/2025/07/white-house-unveils-americas-ai-action-plan/"),
    30370: dict(actor="Public Law 119–103", action="temporarily barred",
                subject="issuance or finalization of the specified OMB grant rules through 11 December 2026",
                event_date="2026-09-02",
                source="https://www.govinfo.gov/content/pkg/PLAW-119publ103/pdf/PLAW-119publ103.pdf"),
    27973: dict(source="https://www.theguardian.com/australia-news/2026/oct/26/deloitte-report-wa-university-mergers-260m-discrepancy-ai"),
    20369: dict(actor="Topaz and colleagues", action="published a May 2026 audit",
                subject="of 2.5 million biomedical papers, identifying 4,046 fabricated references",
                event_date="2026-05-09", source=LANCET),
    15583: dict(actor="Alice & Bob", action="reported a decoder proof of concept using synthetic measurements",
                subject="for its earlier architecture projected to support 100 logical qubits using 758 cat qubits"),
    26330: dict(actor="IBM", action="reported",
                subject="438 hard logical operations versus a late-2028 target of 100,000; the roughly 230-fold gap is an operation count",
                source=IBM),
    26303: dict(source=IBM),
    23346: dict(actor="Quantinuum", action="reported",
                subject="99.9995% logical memory fidelity on Helios; memory errors fell by an average factor of 12 per tested increase in code distance",
                event_date="2026-10-19", source=QUANTINUUM),
    23294: dict(event_date="2026-10-19", source=QUANTINUUM),
    26334: dict(event_date="2026-10-19", source=QUANTINUUM),
    30125: dict(actor="Elsevier", action="reported at its 3 November investor seminar",
                subject="roughly 1,000 institutional LeapSpace subscribers. Separately, more than one million users had engaged with a feature through product-awareness activities",
                event_date="2026-11-03", source=RELX_SEMINAR),
    27126: dict(event_date="2026-11-03", source=RELX_SEMINAR),
    16771: dict(actor="Elsevier", action="offered",
                subject="1,000 complimentary LeapSpace licences within a 4,000-licence European science commitment",
                event_date="2026-10-15"),
    16315: dict(actor="Sage", action="announced the journal Disinformation",
                subject="using its existing Community Open Access route with no author or reader fees"),
    12747: dict(actor="Biocon Biologics", action="announced a patent settlement allowing",
                subject="planned Pebrilza launches from Q1 2027 in Europe and the UK and Q3 2028 in the U.S.; these are future licensed dates"),
    12777: dict(actor="Biocon Biologics", action="received licensed future launch dates for",
                subject="Pebrilza: Q1 2027 in Europe and the UK, Q3 2028 in the U.S.; no completed launch is reported"),
    25155: dict(subject="an existing partnership including the Soliris biosimilar EPYSQLI"),
    25018: dict(event_date="2026-08-17", source=SANDOZ),
    27001: dict(event_date="2026-05-12", source=BMS),
    12443: dict(event_date="2026-09-23"),
    22268: dict(action="published a substantially revised study",
                subject="including new experiments comparing repeated-measurement methods on quantum hardware",
                event_date="2026-09-29", source="https://arxiv.org/abs/2310.06706"),
    14466: dict(actor="Yuan and colleagues", action="reported in their original portfolio-optimisation preprint",
                subject="that realistic thermal relaxation prevented an advantage in their numerical study. The October 2026 revision retained this conclusion",
                event_date="2024-10-21", source="https://arxiv.org/abs/2410.16265v1"),
    22103: dict(actor="D-Wave and NTT DOCOMO", action="reported a second production application",
                subject="that reduced peak location-registration signals by 65.3% in the evaluated network area",
                event_date="2026-08-18", source="https://ir.dwavequantum.com/news/news-details/2026/D-Wave-Technology-Drives-NTT-DOCOMOs-Second-Production-Quantum-Application-in-Network-Operations/default.aspx"),
    27097: dict(actor="IEEE", action="announced the IEEE Xplore AI Research Suite",
                subject="after alpha and beta testing involving more than 3,000 participants",
                event_date="2026-09-10", source="https://www.prnewswire.com/news-releases/ieee-unveils-the-ieee-xplore-ai-research-suite-a-new-ai-assistant-built-on-verified-expert-vetted-research-302874617.html"),
    25140: dict(actor="Biocon", action="announced a ten-year agreement with Bahiafarma and Bionovis",
                subject="to supply pertuzumab in Brazil", event_date="2026-09-08",
                source="https://www.biocon.com/biocon-secures-10-year-supply-contract-for-pertuzumab-in-brazil/"),
    12263: dict(actor="Penn Medicine", action="described", subject="the existing open-source Percival model for CT scans. The developers first released it in July 2025",
                event_date="2026-10-16", source="https://github.com/cams2b/percival"),
    25083: dict(actor="Fresenius and WuXi Biologics", action="signed a development agreement",
                subject="giving Fresenius exclusive option rights for up to 37 biosimilar candidates over the next decade",
                event_date="2026-11-02", source="https://www.fresenius.com/Biopharma_Development_Agreement"),
    28932: dict(actor="NVIDIA", action="announced the OpenShell runtime", subject="as part of its open agent toolkit",
                event_date="2026-03-16", source="https://nvidianews.nvidia.com/news/nvidia-announces-nemoclaw"),
    24764: dict(actor="European Commission", action="announced expanded eligibility for fee-free publication",
                subject="in Open Research Europe for affiliated researchers in 11 countries under the previously announced funding model",
                event_date="2026-11-03", source="https://research-and-innovation.ec.europa.eu/news/all-research-and-innovation-news/eligibility-publish-open-research-europe-without-fees-expands-researchers-11-countries-2026-11-03_en"),
    9186: dict(actor="An Australian news commentary", action="predicted",
               subject="that a breach would increase pressure for tougher privacy rules; no enacted rule is documented"),
    24703: dict(actor="Parse Biosciences and Nomic", action="announced a licensable dataset partnership",
                subject="with founding biopharma partners; the primary announcement does not specify preferential access rights",
                event_date="2026-10-29", source=CASCADE),
    24701: dict(event_date="2026-10-29", source=CASCADE),
    8976: dict(actor="Researchers", action="reported an observational association",
               subject="between industry cloud-credit acknowledgements and lower use of open-weight models; causation is unproven",
               event_date="2026-09-21", source="https://arxiv.org/abs/2609.25347"),
    8977: dict(actor="Researchers", action="reported an observational association",
               subject="between research funding and use of open versus closed AI models; causation is unproven",
               event_date="2026-09-21", source="https://arxiv.org/abs/2609.25347"),
    26909: dict(actor="RELX", action="reported on 22 October",
                subject="6% underlying STM revenue growth for the first nine months of 2026",
                event_date="2026-10-22", source=RELX),
    26910: dict(event_date="2026-11-03", source=RELX_SEMINAR),
    24713: dict(source=RELX),
    28427: dict(actor="Biohub and its partners", action="announced",
                subject="a Virtual Biology Initiative with combined funding and resource commitments; commercial-funder embargoes qualify the planned open access",
                event_date="2026-10-07"),
    8881: dict(actor="AISB Network", action="announced AISB Bind and reported earlier federated-training results",
               subject="for a four-company collaboration using proprietary drug-discovery data; performance was company-reported",
               event_date="2026-09-22"),
    13743: dict(event_date="2025-11-05", source="https://www.quantinuum.com/press-releases/quantinuum-announces-commercial-launch-of-new-helios-quantum-computer-that-offers-unprecedented-accuracy-to-enable-generative-quantum-ai-genqai"),
    22985: dict(event_date="2025-09-25", source="https://www.hsbc.com/news-and-views/news/media-releases/2025/hsbc-demonstrates-worlds-first-known-quantum-enabled-algorithmic-trading-with-ibm"),
    12583: dict(actor="Medicines Patent Pool", action="signed sublicences with eleven manufacturers in nine countries",
                subject="to develop baloxavir marboxil under its existing May 2026 Roche licence",
                event_date="2026-09-25",
                source="https://medicinespatentpool.org/news-publications-post/mpp-signs-sublicence-agreements-with-generic-manufacturers-to-expand-access-to-influenza-treatment-and-strengthen-pandemic-preparedness"),
    24658: dict(subject="an open multilingual speech dataset; source accounts give conflicting hour totals"),
    28357: dict(actor="Tencent", action="announced an open protein-model release",
                subject="including HyPLM-Flash and HyInv, with publicly released code and weights"),
    27413: dict(actor="Backblaze", action="reported a 1.73% annualized drive failure rate",
                subject="for Q2 2026 across its storage fleet", event_date="2026-09-29",
                source="https://www.backblaze.com/blog/backblaze-drive-stats-for-q2-2026/"),
    20372: dict(actor="Retraction Watch", action="reported 165 retractions during 2026",
                subject="at Science of the Total Environment, most in August", event_date="2026-09-22",
                source="https://retractionwatch.com/2026/09/22/elsevier-journal-retracts-100-papers-for-authorship-issues-editor-conflicts-of-interest/"),
    27055: dict(actor="IBM", action="cited a Department of Energy Q Competition target",
                subject="of 100 logical qubits and 100,000 hard operations by late 2028", event_date="2026-11-05",
                source="https://www.ibm.com/quantum/blog/ornl-amd-error-correction-co-design-platform"),
    29858: dict(event_date="2026-09-22",
                source="https://www.ionq.com/news/ionq-demonstrates-industrys-first-end-to-end-real-time-quantum-error-decoder"),
    13433: dict(actor="Infleqtion", action="reported",
                subject="30 entangled logical qubits using 80 physical qubits on Sqale, and three logical-circuit customers; practical advantage was not established",
                event_date="2026-09-24",
                source="https://ir.infleqtion.com/sec-filings/all-sec-filings/content/0001628280-26-063328/infq-20260924xexx991.htm"),
    13335: dict(event_date="2026-05-20", source="https://arxiv.org/abs/2605.21276"),
    22035: dict(event_date="2026-09-17",
                source="https://www.quera.com/press-releases/quera-computing-collaborates-with-hpe-to-bring-fault-tolerant-quantum-computing-to-on-premises-hpc-environments"),
    23271: dict(event_date="2025-06-10",
                source="https://newsroom.ibm.com/2025-06-10-IBM-Sets-the-Course-to-Build-Worlds-First-Large-Scale%2C-Fault-Tolerant-Quantum-Computer-at-New-IBM-Quantum-Data-Center"),
    13718: dict(event_date="2026-09-08",
                source="https://www.ionq.com/news/ionq-launches-superion-product-line-industry-leading-upgradeable-platform-designed-to-scale-manufacturable-fault-tolerant-quantum-computing"),
    13568: dict(event_date="2026-06-15",
                source="https://www.quera.com/press-releases/quera-announces-2028-fault-tolerant-quantum-computer-and-expanded-multi-year-strategic-collaboration-with-aws"),
    23073: dict(actor="Google Quantum AI researchers", action="reported in a December 2025 preprint, later published in October 2026",
                subject="a magic-state experiment retaining 8% of attempts in its specified configuration; this was not a newly disclosed Q4 result",
                event_date="2025-12-15", source="https://arxiv.org/abs/2512.13908"),
    23111: dict(source="https://arxiv.org/abs/2610.11759"),
    15564: dict(source="https://www.science.org/doi/10.1126/sciadv.aef8431"),
}


def review_event(view, scenario, direction):
    """Apply an explicit timing/type decision and scope the remaining connection."""
    event_id = view["id"]
    identity = int(view["event_key"])
    patch = dict(PATCHES.get(identity, {}))
    patch.update(PATCHES.get(event_id, {}))
    patch.update(q4_private_capital.PATCHES.get(identity, {}))
    patch.update(q4_reviewed_sources.PATCHES.get(identity, {}))
    if source := patch.pop("source", None):
        view["source_urls"] = list(dict.fromkeys([source, *view.get("source_urls", [])]))
    if patch:
        view.update(patch, magnitude_value=None, magnitude_unit=None)
    if "event_date" in patch:
        view["date_basis"] = "stated"
    # A date inherited from a secondary account may date the coverage rather
    # than the underlying event. Preserve the raw date without implying either.
    view["date_caption"] = "" if "event_date" in patch else "Date in source record"
    reason = CONTEXT.get(event_id)
    if patch.get("event_date") and not "2026-09-21" <= patch["event_date"] <= "2026-11-09":
        reason = reason or f"The original source dates this observation to {patch['event_date']}, outside the evidence window."
    if scenario in SCENARIO_CONTEXT:
        ids, scoped_reason = SCENARIO_CONTEXT[scenario]
        if event_id in ids:
            reason = reason or scoped_reason
    if event_id == 24703:
        # The primary announcement verifies a licensable dataset, not a
        # preferential-access entitlement inferred in the secondary article.
        reason = ("The primary announcement establishes a licensable data partnership, "
                  "but gives no preferential-access rights or demonstrated publishing-market effect.")
    checked_context = {
        27973: "The government sought reimbursement for errors in a consultancy report. The account does not describe a test of a hybrid validation system.",
        28029: "Research Ireland described a grant-review decision. The speaker supplied no workload measurement or evidence about trust in published research.",
        27986: "The panel speaker identified pressure on peer-review capacity. The source records his judgement and gives no measured deterioration in credibility.",
    }
    reason = checked_context.get(identity, reason)
    if identity in (29214, 29640) and scenario == "Ecosystem Business Models":
        reason = ("The source describes an oral formulation or patient outcomes after switching. It does not "
                  "establish whether a complementary product or service extended revenue beyond a patent cycle.")
    if identity in (19263, 28427) and scenario == "Private Capital Drives AI Innovation Leadership":
        reason = ("Public and private partners contributed to the same federal research effort. A pledge or "
                  "partnership establishes participation; it does not identify who led innovation or received the resulting benefits.")
    if reason:
        direction = "context"
        view["classification_rationale"] = reason
    else:
        component = COMPONENTS[scenario][0 if direction == "confirms" else 1]
        fact = " ".join(str(view.get(key) or "").strip() for key in ("actor", "action", "subject")).strip()
        view["classification_rationale"] = (
            f"Source observation: {fact}. Classified as {direction}. The connection concerns "
            f"{component}. The complete scenario remains provisional."
        )
    view["rationale_basis"] = f"Source passage review, {REVIEW_DATE}"
    if event_id in (27413, 20372, 27055, 9631, 20474, 23706, 23415, 16912, 24764, 12263, 26303, 25083) or identity in (14466, 22103, 27097, 25140, 28932):
        view["rationale_basis"] = "Original report checked, 18 November 2026"
    view["scenario_relevance"] = [{"scenario": scenario, "direction": direction}]
    if identity in (19506, 30370, 30819, 19263, 29214, 29640, *checked_context) or (
            identity == 28427 and scenario == "Private Capital Drives AI Innovation Leadership"):
        view["rationale_basis"] = "Source and scenario connection reviewed, 20 November 2026"
    if identity == 19669:
        view["scenario_relevance"] = [{"scenario": scenario, "direction": "context"}]
        view["classification_rationale"] = "The university reported funding from all sponsors for the fiscal year ended in June. Its total does not identify an in-window loss of a federal research function."
    if scenario == q4_private_capital.SCENARIO:
        reviewed_direction, explanation = q4_private_capital.DECISIONS[identity]
        view["scenario_relevance"] = [{"scenario": scenario, "direction": reviewed_direction}]
        view["classification_rationale"] = explanation
        view["rationale_basis"] = "Source and scenario connection reviewed, 20 November 2026"
    if reviewed := q4_report_evidence.decide(scenario, identity):
        label, explanation = reviewed
        view["scenario_relevance"] = [{"scenario": scenario, "direction": label}]
        view["classification_rationale"] = explanation
        view["rationale_basis"] = "Source and scenario connection reviewed, 20 November 2026"
    return view


def review_summary(topic, summary, *, canada, us, pilot, elsevier):
    """Use source-scoped findings throughout a topic, including detailed tensions."""
    texts = {
        "Attacks on Expertise & Peer Review": (
            "Reference checks could move to submission while referees retain scientific judgment",
            "A missing paper and a real paper cited for the wrong reason pose different problems. Software can flag a title it cannot locate when a manuscript arrives. The second problem still needs someone who knows the field. Over the next few years Wiley journals have a stronger reason to screen references at submission while leaving judgments about the science with referees and editors.",
            (
                ("What a flag means", "The PNAS researchers screened 500,000 papers in five fields and flagged 1,135 references in 619 papers. In 2023 about one paper in 1,600 had an untraceable reference, rising to one in 435 in January–March 2026. Experts upheld 85.8% of 400 sampled flags. The researchers did not measure missed errors."),
                ("Where editorial time goes", "arXiv capped submissions to ease the burden on moderators. At a journal, screening incoming manuscripts and finding referees use different resources. If most of the delay comes after invitations go out, a faster reference check will do little to shorten it."),
                ("What another publisher tried", "Springer Nature and Google DeepMind announced a prototype to help referees navigate a manuscript and identify passages needing attention. Its October announcement gave no results for citation accuracy or reviewer time."),
            ),
            "Routine screening makes sense where authors can correct most errors before a referee is invited. Where editors spend longer clearing false alarms than they save on corrections, selective checks may persist. Both paths leave the journal responsible for disputes. A move to external verification would become more plausible if independent journals began accepting another organisation’s rulings.",
            "Test whether earlier checks release editor time",
            "Q3 recommended a trial in at least three high-volume journals. Its status was unknown on 9 November. Compare routine screening with targeted checks. Count early corrections, have specialists inspect cleared manuscripts for missed errors, and record editor minutes per submission. Expand where the extra corrections justify the time.",
        ),
        "Open Science Transition": (
            "Canada’s immediate-access deadline changes the choice at subscription journals",
            "Canadian grantees could already meet the access requirement through a repository. The new deadline moves access to publication. At a Wiley journal with a subscription route, eligible authors can deposit the accepted manuscript under an open licence without paying an open-access fee. Authors may also pay to open the journal’s version. They still need a qualifying Canadian platform or repository.",
            (
                ("Which papers qualify", "The Tri-Agency policy covers peer-reviewed articles from eligible grants and Chair awards made on or after 1 January 2027. Authors must secure immediate access under an open licence through a trusted Canadian platform or deposit the accepted manuscript or published version in a Canadian institutional repository."),
                ("Who pays to publish", "The agencies still allow charges for immediate open-access publication. An author may pay a journal and deposit the same paper. Counting every deposit as a lost fee would overstate Wiley’s exposure."),
                ("Who can reuse the data", "Access to a paper does not confer rights to its underlying data. Parse and Nomic announced plans to generate Cascade for licensing. Their announcement names biopharma partners and leaves any preferential access terms unspecified."),
            ),
            "Q3 expected conflicting journal rules to confuse authors. In a September preprint on AI images, 27 of 100 journals gave instructions that conflicted with or lagged behind publisher policy. In a separate Oxford disclosure survey published before the window, 74% of respondents were unsure what to disclose. Neither study linked an author’s difficulty to a particular rule.",
            "Keep Wiley journals open to authors who choose repository deposit",
            "For titles publishing Tri-Agency work, give authors rights-retention and deposit terms at submission. Identify eligible awards, then match each paper’s DOI to its deposit and any fee paid. A switch by previously paying authors to deposit alone would justify revising those titles’ fee forecasts. Model a future fee cap separately.",
        ),
        "Patent Cliffs": (
            "Do patients switch when a biosimilar launches or when coverage changes?",
            "A patent expiry gives a rival the opportunity to enter. Whether patients switch depends on the product reaching pharmacies, payers offering coverage and prescribers choosing it. Those decisions can fall months apart. A Wiley medicines journal could establish where the delay occurs by following prescriptions from the first local launch through the first change in coverage.",
            (
                ("What competing drugs did to sales", "Amgen’s quarterly Prolia revenue fell 45% year on year. It sold 23% less by volume as biosimilars reached the market. A lower net price and revised sales deductions also reduced revenue. For Novartis’s heart-failure medicine Entresto, U.S. generic competition drove a 38% fall in worldwide sales in dollars, even as sales outside the U.S. grew."),
                ("What a deal is worth", "Teva and Samsung Bioepis agreed to market two approved biosimilars in the U.S. The agreement provides for up to $420 million in upfront and milestone payments, plus a share of U.S. commercial profits. Actual receipts depend in part on future milestones and sales."),
                ("From licence to pharmacy", "A separate Israeli case offers two defined comparisons. On 6 October Kamada announced the launch of biosimilars to Stelara and Clexane. Prescriptions for those medicines can be followed from that date. Biocon’s settlement sets future licensed launch dates for Pebrilzo, subject to regulatory approval."),
            ),
            "Q3 expected European Eliquis sales to fall sharply after patent expiry. Generics were already on sale in Poland. Before the November EU expiry, July–September Eliquis revenue grew 25% year on year worldwide and fell 7% outside the U.S. EU sales after expiry will test Q3’s timing. Its separate forecast of Indian and Chinese export capacity depends on plants winning approval and product shipping to overseas buyers.",
            "Commission a study of what changes after a biosimilar launches",
            "Kamada’s October launches in Israel give Wiley a separate study of biosimilar uptake. Record when coverage began for each rival to Stelara or Clexane. Distinguish new prescriptions from switches and track payer reimbursement per dose and patient costs. The timing would show whether switching coincided with launch or a later coverage change.",
        ),
        "Quantum Advantage": (
            "The first market for hybrid quantum computing may be one calculation at a time",
            "A grid operator could buy quantum processing for one difficult calculation and keep the rest of its software. That is the commercial path Q3 envisaged for 2028–33. For Wiley, it puts power-systems and computing journals in a position to assess early applications. Their readers can judge whether a faster step changes the cost or quality of the result they actually need.",
            (
                ("Keeping information intact", "Quantinuum reported a best estimated logical-memory fidelity of 99.9995% per syndrome-extraction cycle. The experiment measured how well encoded information survived a round of error checking. It did not time a complete application."),
                ("How much work a machine can do", "IBM compared 438 hard logical operations with a DOE competition target of 100,000 by late 2028. In October Alice & Bob tested a decoder on synthetic data for its earlier design for 100 logical qubits."),
                ("What ran faster", "On a model power grid, packing circuits cut quantum processor time by about a factor of three. The packed run stopped after 17 rounds against 20 without packing and returned a slightly less accurate answer. The classical tests did not establish a cost advantage at equal accuracy."),
            ),
            "If hybrid computing beats the best classical method on the whole job, engineers have a reason to try it on a second grid. If the classical method matches or beats it at the same accuracy, the faster quantum step still merits a methods paper. Security editors face a different timetable because replacing vulnerable encryption takes planning before a machine can break it.",
            "Commission a benchmark that an operator can reproduce",
            "Pair a quantum researcher with a power-systems specialist. Run the same grid problem to the same accuracy using the best classical method available. Include preparation, readout, classical processing and any error correction in the hybrid cost and runtime. Use that result to decide whether the work supports an engineering application.",
        ),
        "Scientific Publishing": (
            "Who pays for discovery when the reader starts in an AI assistant?",
            "If researchers find and consult papers inside an AI assistant, the publisher may supply the scholarship while someone else owns the daily relationship with the reader. Scholar Gateway gives Wiley two ways to participate. Researchers may pay for a connection they use regularly, or libraries may expect that connection as part of an institutional agreement. The choice affects where Wiley can earn additional revenue.",
            (
                ("Who received access", "Wiley introduced free and paid individual tiers on 28 September. The next day Cambridge offered access to an initial 700 university members. A library invitation establishes eligibility. Purchases and repeat use would reveal demand from individual researchers."),
                ("What Elsevier disclosed", "Elsevier reported roughly 1,000 institutional LeapSpace subscribers on 3 November. RELX reported 6% underlying STM revenue growth for the first nine months of 2026. Neither disclosure isolates the revenue from LeapSpace."),
                ("What publishers have licensed", "Oxford University Press is testing retrieval of licensed scholarship through ChatGPT Edu at three universities from October to December. The pilot provides no evidence of a model-training licence or what it would earn. Q3’s 2034–40 forecast for training income was conditional on a legal framework for those licences."),
            ),
            "Q3 expected universities to renegotiate subscriptions by 2030. On 26 October Elsevier announced the 2027–29 terms it had agreed with Japan’s OASE+ for Cell Press journals. Eligible authors at participating institutions can publish open access in covered journals without an annual limit. The announcement gives no price that an individual library will pay.",
            "Decide whether to sell discovery to readers or through libraries",
            "If individual readers upgrade and renew at a price that covers the cost of serving them, expand the paid tier. If libraries expect the connection in their existing subscription, it may help retain the contract without earning a separate fee. Test that distinction in the next renewal negotiation.",
        ),
        "U.S. Federal R&D Pullback": (
            "HIV journals could receive fewer new trial reports even if total submissions hold",
            "A lab with a completed dataset can still submit a paper after new enrolment stalls. A postponed trial may report later. Wiley could therefore see steady submissions to an HIV journal even as the next group of trial reports thins. No change in manuscript mix had been measured by 9 November. The early warning for editors is which studies are able to start.",
            (
                ("Which studies were affected", "On 7 October the Boston Globe reported that NIH asked four HIV networks to defer unstarted studies that could not finish by 30 November 2027. Some grants fared differently. A court gave preliminary approval to a settlement covering named University of California EPA grants already reinstated under an earlier injunction."),
                ("Who may review a grant", us + " An August 2025 executive order already directed senior-appointee or designee review of discretionary grants. Veterans Affairs issued implementing instructions that month."),
                ("What can replace federal support", "California’s SB 895 puts a $7.5 billion science and health research bond before voters in March 2028. Its availability depends on the vote. A lab deciding whether to recruit participants this year still needs a funded award."),
            ),
            "On 7 October GAO documented over $78 million in fiscal 2025 AHRQ funding withheld after staffing cuts impaired grant administration. DOE, meanwhile, invited proposals for up to $400 million on 1 October. Track the awards that follow that invitation before counting any replacement funding.",
            "Plan commissioning around the studies that can still produce results",
            "If a deferred study opens to participants, revise its expected reporting date. If deferrals persist, commission from active cohorts elsewhere. When results would normally appear, compare trial papers from the four networks with all submissions to the same HIV journals. After the EPA settlement’s final-approval hearing scheduled for 10 December, check the court’s order.",
        ),
    }
    # The left column reports the quarter's observations. The right column and
    # the second recommendation identify the decision specific to each topic.
    topic_headings = {
        "Attacks on Expertise & Peer Review": ("Checking manuscripts", "Checking references at submission", "Compare errors caught with editor time"),
        "Open Science Transition": ("Access and reuse", "Author guidance", "Check whether the AI rules confuse authors"),
        "Patent Cliffs": ("After exclusivity", "Research worth commissioning", "Track biosimilar export capacity in India and China"),
        "Quantum Advantage": ("The hardware results", "The commercial test", "Cover the timetable for cryptography migration"),
        "Scientific Publishing": ("Discovery and licensing", "The renewal decision", "Track renewals by type of subscriber"),
        "U.S. Federal R&D Pullback": ("Decisions affecting labs", "The outlook for manuscripts", "Trace federal funding to the lab"),
    }
    left, right, follow_up = topic_headings[topic]
    follow_up_actions = {
        "Attacks on Expertise & Peer Review": "For any journal testing the tool, compare corrections after acceptance and editor time with a similar title using manual checks. Use those results to decide whether to extend screening.",
        "Open Science Transition": "Compare AI disclosure instructions across related Wiley journals. Ask editors to record which requirements prompt author queries or resubmissions, then revise the instructions that repeatedly cause confusion.",
        "Patent Cliffs": "Follow manufacturers with new export licences through plant approval and first commercial shipment. Record the destination and volume shipped so that a licence and the exports it permits are counted separately.",
        "Quantum Advantage": "India committed ₹150 crore in development financing for QNu Labs’ secure networks and sensing. In Sectigo’s survey, 78% of 500 IT and security leaders expected major changes to public key infrastructure. Commission migration studies that show which systems must change first and how long replacement takes.",
        "Scientific Publishing": "For each library renewal, record the price, titles covered and any cancellation. Keep these journal-contract figures separate from individual Scholar Gateway subscriptions and from fees for AI training rights.",
        "U.S. Federal R&D Pullback": "Follow DOE’s annual competition through to signed awards. Record the recipient, funded work, amount and start date. Count an award as replacement funding only if it supports research or a lab function that lost funding.",
    }
    headline, lede, tensions, intelligence, action, rationale = texts[topic]
    summary["topic_briefing"] = {
        "headline": headline, "lede": lede, "intelligence_view": intelligence,
        "panel_headings": (left, right),
        "tensions": [{"name": name, "body": body, "display": body} for name, body in tensions],
    }
    summary["strategic_recommendations"] = [
        {"horizon": "0–6 months", "headline": action, "rationale": rationale},
        {"horizon": "6–18 months", "headline": follow_up,
         "rationale": follow_up_actions[topic]},
    ]
    summary["next_steps"] = []
