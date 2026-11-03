"""Cyberfuturists registry: matching keys, tags, excerpts and form validation."""
import pytest
from fastapi import HTTPException

from app.routes.market_registry_routes import _validate_submission
from app.services import registry as reg

TAGS = {
    "security-operations": {"id": 1, "facet": "capability", "slug": "security-operations", "label": "Security Operations",
                            "parent_id": None, "match_terms": [], "sort_order": 1},
    "dfir": {"id": 2, "facet": "capability", "slug": "dfir", "label": "Digital Forensics and Incident Response",
             "parent_id": 1, "match_terms": ["DFIR", "incident response", "digital forensics"], "sort_order": 2},
    "attack-surface-management": {"id": 3, "facet": "capability", "slug": "attack-surface-management",
                                  "label": "Attack Surface Management", "parent_id": 9,
                                  "match_terms": ["attack surface", "EASM", "ASM"], "sort_order": 3},
    "managed-service": {"id": 4, "facet": "offering", "slug": "managed-service", "label": "Managed Service",
                        "parent_id": None, "match_terms": ["managed service", "24/7"], "sort_order": 4},
}


def test_country_spellings_and_codes():
    assert reg.normalize_country("The Netherlands") == "Netherlands"
    assert reg.normalize_country("Slovakia (Slovak Republic)") == "Slovakia"
    assert reg.normalize_country("CZ") == "Czech Republic"
    assert reg.normalize_country("Atlantis") is None
    assert reg.region_of("United Kingdom") == "Europe"
    assert reg.region_of("Türkiye") == "Other"
    assert reg.region_of("Israel") == "Israel"


def test_identifier_keys():
    assert reg.domain_of("https://www.Sekoia.io/en") == "sekoia.io"
    assert reg.linkedin_key("https://www.linkedin.com/company/avast/?trk=x") == "linkedin.com/company/avast"
    assert reg.name_key("Greenbone AG") == reg.name_key("Greenbone")
    assert reg.crunchbase_url("https://www.crunchbase.com/organization/avast?utm_source=x") == \
        "https://www.crunchbase.com/organization/avast"


def test_excerpt_two_sentences_and_cut():
    assert reg.excerpt("One. Two. Three.") == "One. Two."
    long = "word " * 100
    out = reg.excerpt(long)
    assert len(out) <= reg.DESCRIPTION_MAX + 1 and out.endswith("…")


def test_keyword_tags_need_two_terms_or_the_label():
    # One term alone is not enough; ASM inside CASM must not count.
    assert reg.keyword_tags("We do CASM and attack surface work.", TAGS) == []
    hits = dict(reg.keyword_tags("DFIR and incident response, 24/7 as a managed service", TAGS))
    assert "dfir" in hits and "managed-service" in hits
    # The exact label once is enough; area tags are never matched.
    assert [s for s, _ in reg.keyword_tags("Attack Surface Management platform", TAGS)] == ["attack-surface-management"]
    assert "security-operations" not in dict(reg.keyword_tags("Security Operations", TAGS))


def test_blocked_vendors():
    assert reg.is_blocked("Darktrace", None)
    assert reg.is_blocked("Acme", "https://www.qualys.com")
    assert not reg.is_blocked("Sekoia", "https://sekoia.io")


BASE = {"company": "Acme", "website": "https://acme.example", "email": "a@acme.example", "consent": "on"}


def test_new_listing_needs_the_full_set():
    with pytest.raises(HTTPException) as e:
        _validate_submission(dict(BASE), TAGS)
    assert "LinkedIn" in e.value.detail and "hq_country" in e.value.detail


def test_new_listing_valid():
    out = _validate_submission({**BASE, "linkedin_url": "https://www.linkedin.com/company/acme",
                                "hq_country": "UK", "capability_tags": ["dfir"], "description": "Forensics."}, TAGS)
    assert out["payload"]["hq_country"] == "United Kingdom"
    assert out["payload"]["primary_tag"] == "dfir" and out["payload"]["kind"] == "new"


def test_correction_needs_only_the_basics():
    out = _validate_submission({**BASE, "note": "Our HQ moved to Berlin"}, TAGS)
    assert out["payload"]["kind"] == "correction"


def test_rejects_unknown_tags_bad_primary_and_excluded_country():
    with pytest.raises(HTTPException) as e:
        _validate_submission({**BASE, "linkedin_url": "https://www.linkedin.com/company/acme", "hq_country": "Russia",
                              "capability_tags": ["dfir", "nope"], "primary_tag": "managed-service",
                              "description": "x"}, TAGS)
    d = e.value.detail
    assert "unknown capability tags: nope" in d and "primary_tag" in d and "not listed" in d


def test_consent_required():
    with pytest.raises(HTTPException) as e:
        _validate_submission({**BASE, "consent": "", "note": "x"}, TAGS)
    assert "consent" in e.value.detail
