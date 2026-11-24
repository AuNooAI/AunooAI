from app.services.entity_event_extractors import profile
from app.services.entity_observations import _map_linkedin_profile


def employee_change(previous_series, series):
    return profile._describe({
        "field_key": "employee_count",
        "source": "linkedin_company_profile",
        "prev_number": 330392,
        "value_number": 825,
        "prev_series": previous_series,
        "series": series,
    }, threshold=.1)


def test_a_new_provider_company_starts_a_new_headcount_baseline():
    assert employee_change("id:1441", "id:18451491") is None
    assert employee_change("id:1441", None) is None
    assert employee_change("id:1441", "id:1441")["to"] == 825


def test_observation_preserves_measurement_identity_and_estimate_flag():
    data = {"company_id": 123, "url": "https://example.test/company",
            "employee_count": 6, "employee_count_from_band": True}
    employee = next(row for row in _map_linkedin_profile(data)
                    if row["field_key"] == "employee_count")
    assert employee["metadata"] == {
        "company_id": 123, "profile_url": data["url"], "from_band": True}
