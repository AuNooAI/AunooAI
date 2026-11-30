"""Identify the Q4 evidence and editorial inputs on which the review was performed."""
import hashlib
import json


def digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def review_input_digest(snapshot):
    # Themes are independently screened below. The review replaces the commentary
    # and watchlist. All other inputs used to build the quarterly view are bound.
    items = []
    for item in snapshot["items"]:
        assessment = {k: v for k, v in item["assessment"].items() if k != "surprises"}
        items.append(dict(item, assessment=assessment))
    changes = {k: v for k, v in snapshot["bundle"]["whats_changed"].items() if k != "emerging"}
    bundle = {k: v for k, v in snapshot["bundle"].items() if k != "expert_commentary"}
    bundle["whats_changed"] = changes
    keys = ("schema", "cadence", "period_label", "scenarios", "scenario_rows", "eos_per_topic",
            "source_key", "evidence_hash", "data_quality_note", "assessment_version")
    return digest(dict({k: snapshot[k] for k in keys}, items=items, bundle=bundle))


def matches(snapshot):
    return (snapshot.get("period_label") == "Q4 2026" and snapshot.get("cadence") == "quarterly"
            and review_input_digest(snapshot) == REVIEWED_INPUTS)


def screened_themes(topic, themes):
    approved = REVIEWED_THEMES.get(topic, {})
    reviewed = []
    for theme in themes:
        label = theme.get("label")
        if label not in approved or digest(theme) != approved[label]:
            continue
        # The digest also binds sample ordering. Preserve the tracker's full
        # coverage count while showing distinct, on-topic examples from it.
        if label in SAMPLE_POSITIONS:
            theme = dict(theme, sample_articles=[theme["sample_articles"][i] for i in SAMPLE_POSITIONS[label]])
        if label == "Quantum Hardware and Processor Advances":
            pasqal, *others = theme["sample_articles"]
            theme = dict(theme, sample_articles=[dict(pasqal, revision_label="Preprint 7 August · coverage 29 October"), *others])
        if label == "Quantum Computing Research Advances":
            # The verified tracker digest above fixes the order of these three articles.
            descriptions = (
                ("Researchers modelled conditions for energy transfer without entropy transfer",
                 "https://journals.aps.org/prl/abstract/10.1103/12b6-hw2h"),
                ("A study ordered three classes of pure three-qubit entanglement",
                 "https://quantum-journal.org/papers/q-2026-10-22-2242/"),
                ("A Grover-based search found the minimum in a small model of nuclear deformation",
                 "https://arxiv.org/abs/2610.40320"),
            )
            theme = dict(theme, sample_articles=[
                dict(article, title=description, uri=url)
                for article, (description, url) in zip(theme["sample_articles"], descriptions, strict=True)
            ])
        if label == "IonQ Quantum Error Correction Milestone":
            theme = dict(theme, sample_articles=[
                dict(article, revision_label="Decoder preprint 25 August · market coverage 23 September")
                for article in theme["sample_articles"]
            ])
        if label == "Quantum Simulation Algorithms For Materials":
            theme = dict(theme, sample_articles=[
                dict(article, revision_label=ARXIV_REVISIONS[article["title"].split("]", 1)[0][1:]])
                for article in theme["sample_articles"]
            ])
        samples = [dict(article, uri=ARTICLE_SOURCES.get(article["title"], article["uri"]))
                   for article in theme["sample_articles"]]
        reviewed.append(dict(theme, sample_articles=samples, _editorial_cluster=True))
    return reviewed


# Use the publisher or DOI where the frozen tracker stored a news redirect or a session URL.
ARTICLE_SOURCES = {
    "Pasqal’s 256-Qubit Processor Finds Unexpected Quantum Magnet Behavior - The Quantum Insider":
        "https://thequantuminsider.com/2026/10/29/pasqal-processor-unexpected-quantum-magnet-behavior/",
    "FirstQFM Model Cuts Single-Qubit Gate Times by 33% on QuantWare Processor - The Quantum Insider":
        "https://thequantuminsider.com/2026/10/15/firstqfm-model-cuts-single-qubit-gate-times-33-percent-quantware/",
    "Majorana qubits explained: The Quantum Kid goes inside Microsoft’s quantum lab - The Quantum Insider":
        "https://thequantuminsider.com/2026/11/05/majorana-qubits-explained-the-quantum-kid-goes-inside-microsofts-quantum-lab/",
    "Quantum network test checks entanglement without having to trust detectors - Phys.org":
        "https://phys.org/news/2026-10-quantum-network-entanglement-detectors.html",
    "Scientists teleport quantum states across 100 parallel optical channels - Phys.org":
        "https://phys.org/news/2026-09-scientists-teleport-quantum-states-parallel.html",
    "Quantum communication protocol enables three users to establish a shared secure key - phys.org":
        "https://phys.org/news/2026-09-quantum-communication-protocol-enables-users.html",
    "Silicon qubits surpass 99.99% gate fidelity while operating three at once - Phys.org":
        "https://phys.org/news/2026-10-silicon-qubits-surpass-gate-fidelity.html",
    "A multi-metric characterization of quantum convolutional neural networks: expressibility, trainability, and noise sensitivity":
        "https://doi.org/10.1038/s41598-026-73013-9",
    "A novel cost-effective layout-aware quantum circuit synthesis of symmetric functions on triangular, square, and heavy-hex layouts":
        "https://doi.org/10.1038/s41598-026-79762-x",
    "University probe leads to retraction of four neural tube studies - The Transmitter":
        "https://www.thetransmitter.org/academia/university-probe-leads-to-retraction-of-four-neural-tube-studies/",
    "Computing journal retracts 13 papers, including four from past EIC - Retraction Watch":
        "https://retractionwatch.com/2026/11/02/computing-journal-retracts-13-papers-including-four-from-past-eic/",
}


SAMPLE_POSITIONS = {
    "Quantum Hardware and Processor Advances": (0, 1, 2),
    "IonQ Quantum Error Correction Milestone": (0,),
    "Quantum Hardware Benchmarking and Partnerships": (0, 1, 3),
    "Quantum Simulation Algorithms For Materials": (0, 1, 2),
    "Quantum Computing Research Advances": (1, 2, 3),
    "Quantum Applications In Energy And Sensing": (0, 1),
    "Quantum Communication Network Advances": (0, 1, 2),
    "Quantum Hardware and Software Infrastructure Expansion": (2, 4),
    "India Quantum Communication Infrastructure": (0, 3),
    "Quantum Hardware Fidelity Breakthroughs": (0, 3),
    "Quantum Neural Networks and Circuit Design": (1, 2),
    "Journal Retraction Wave For Research Misconduct": (0, 1, 2, 3),
}

ARXIV_REVISIONS = {
    "2311.10402": "First posted 2023 · revised 5 October 2026",
    "2409.03747": "First posted 2024 · revised 5 November 2026",
    "2506.15784": "First posted 2025 · revised 5 November 2026",
}


# Computed from the saved editorial evidence and the 20 November theme decisions.
REVIEWED_INPUTS = '88f293e8309279e9411d4b8a0d8f048854dddc29b97ba03b2bc67639aad8946c'
REVIEWED_THEMES = {'Quantum Advantage': {'India Quantum Communication Infrastructure': 'e7c7a2de90650ef3170e0250376cdea87a705f142b8477b1b1997819b4429404',
                       'IonQ Quantum Error Correction Milestone': 'c44c3776b4720444290db802d04d77f09041e0d13050aa65777045583f4fa0c8',
                       'Quantum Applications In Energy And Sensing': '7574a5cf26a300d7566fb19883fff890f17f92873731141f2cc629286373ffee',
                       'Quantum Communication Network Advances': 'f916c84d928cccfaa4a491eaaea886364fec3c968b49688a45a7683692faab0b',
                       'Quantum Computing Research Advances': 'b36221ce65b9374df77da3dae5193175d228e05cf7f4f647126c01cdd75232d7',
                       'Quantum Hardware Benchmarking and Partnerships': '0ebe860960f612e38753088164a3456076a69ce91d65e58a418b9560381212b8',
                       'Quantum Hardware Fidelity Breakthroughs': '3c3665fec15409076d5ed59e800dfc0219fd27ca7ba85bbf2507528abae3defd',
                       'Quantum Hardware and Processor Advances': '88ad02b38fc2a2666de383109bec57d2c905994b66ea9e9aad90723f5b85aff0',
                       'Quantum Hardware and Software Infrastructure Expansion': '55935f9732c43e2799269625e3a5f53903b9264b0650ae4d8bdf2b5cf3c23682',
                       'Quantum Neural Networks and Circuit Design': '490e7658ef28bb62df4240b56b46b95543f18a2ebd8d0f624b09d4bccb19a136',
                       'Quantum Simulation Algorithms For Materials': '7d1fc0b837639f22da654ced3256767e16af71d0d11cbc032aea27f8c38d1cd5'},
 'Scientific Publishing': {'Journal Retraction Wave For Research Misconduct': '45d3ff269db1b133d9fac54e6551ebec8ff41e9124a5da6e87b9b11374c8d285'}}
