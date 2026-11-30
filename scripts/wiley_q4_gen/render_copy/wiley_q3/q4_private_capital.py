"""Decisions on the 18 distinct observations in the frozen private-capital ledger."""

SCENARIO = "Private Capital Drives AI Innovation Leadership"
WHITE_HOUSE = "https://www.whitehouse.gov/fact-sheets/2026/10/fact-sheet-trump-administration-announces-the-most-ambitious-set-of-science-initiatives-this-century/"
NSF = "https://www.nsf.gov/news/nsf-lays-foundation-next-generation-technologies-support"
PATCHES = {
    27154: dict(actor="AE Studio", action="invited proposals", subject="for CRUCIBLE research sprints on AI alignment, funded by IARPA", source="https://forum.effectivealtruism.org/posts/7uYGs2yEhMpLJddnb/crucible-iarpa-funded-ai-alignment-research-call-for"),
    20181: dict(actor="Rutgers University", action="reported", subject="a five-year, $7.5 million U.S. Army Research Office award for the Rutgers-led SOLIR research collaboration", event_date="2026-10-15", source="https://ece.rutgers.edu/news/ece-faculty-salim-el-rouayheb-received-muri-award-army-research-office"),
    23693: dict(actor="The White House", action="announced", subject="a joint NSF and DOE investment of over $100 million in scientific instrumentation and autonomous laboratories", event_date="2026-10-08", source=WHITE_HOUSE),
    30882: dict(actor="The U.S. Department of Energy", action="announced", subject="12 Phase II Genesis Mission project awards totalling $159 million", event_date="2026-10-08", source="https://www.energy.gov/articles/energy-department-announces-new-genesis-mission-awards-advance-super-intelligence-science"),
    23782: dict(actor="SLAC National Accelerator Laboratory", action="announced", subject="that it would lead SPIRE, a DOE-selected robotics and automation testbed for scientific instruments", event_date="2026-10-08", source="https://www6.slac.stanford.edu/news/2026-10-08-slac-leads-new-project-build-self-driving-laboratory-future"),
    23698: dict(actor="The National Science Foundation", action="announced", subject="an X-Labs consortium with over $300 million in partner commitments, including space, instrument access and direct support", source=NSF),
    18313: dict(actor="Clark Atlanta University", action="announced", subject="a five-year $9.78 million federal defence grant for its SPARC in STEM programme, including artificial intelligence research", event_date="2026-09-29", source="https://www.cau.edu/news/clark-atlanta-university-awarded-978-million-department-war-grant-expand-ai-stem-research"),
    19669: dict(actor="CU Boulder", action="reported", subject="$726 million in total research funding for fiscal 2025–26, including $454 million from federal agencies", source="https://www.colorado.edu/research/report/research-creative-work-2025-26/research-funding-highlights-fy25-26"),
}
# These five observations establish public sponsorship, without a comparison
# of public and private investment shares or innovation outcomes.
DECISIONS = {
    30762: ("context", "A company's request for more public funding records its preference. The request establishes neither an appropriation nor leadership."),
    27154: ("context", "An open call for IARPA-funded research sprints documents continuing federal sponsorship of AI alignment research. Comparative leadership and the eventual results are unknown."),
    20181: ("context", "A named federal award funds five years of AI research at universities. The source gives no public or private funding trend or comparison of innovation output."),
    30432: ("context", "The senators requested security action. The letter records no funded research, private investment or innovation outcome."),
    19674: ("context", "The share of one university’s federal funding attributable to defense gives no comparison of public and private AI research outcomes."),
    23783: ("context", "The December 2025 announcement concerns federal investment. It gives no comparison with private AI research leadership."),
    19344: ("context", "The joint statement concerns incident disclosure. It supplies no evidence about financing or leadership of AI research."),
    23668: ("context", "The summit total includes public, philanthropic and private commitments documented in other entries. It supplies no independent leadership comparison."),
    23693: ("context", "This joint announcement includes planned instrumentation investments. The ledger counts a named federal testbed selection separately. The combined announcement gives no additional evidence of who delivered the research."),
    30882: ("context", "DOE selected 12 projects and identified the federal awards. This demonstrates federal programme selection but gives no measure of private investment or comparative research output."),
    19263: ("context", "NVIDIA's $1 billion pledge is included in the $2.4 billion industry commitment for tools and compute in a federal programme. The announcement identifies neither realised research output nor displacement of federal leadership."),
    23782: ("context", "DOE selected a federal laboratory to lead the SPIRE testbed. It gives no private-sector comparison. The national programme total is not an award to SLAC."),
    23698: ("context", "The announced commitments come from a mix of research, philanthropic and industry partners and include access to space and equipment. They do not establish who finances or leads a resulting AI innovation."),
    28427: ("context", "The Biohub initiative pools federal, nonprofit and industry resources. The announcement supplies no outcome attributing innovation leadership to any one partner."),
    18313: ("context", "A federal grant supports AI and STEM research at this institution. No comparison with private financing or sector leadership is given."),
    23433: ("context", "The report describes an earlier NIH budget decision. It does not identify a new in-window funding decision for AI or compare public and private contributions."),
    23792: ("context", "CGI, a federal agency and a university signed a joint applied-research agreement. The announcement gives no comparative funding shares, transfer of leadership or demonstrated outcome."),
    30982: ("context", "A proposed federal approval requirement concerns regulation. It supplies no realised funding or research outcome."),
}
