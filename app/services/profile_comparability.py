"""Shared SQL for comparing profile measurements and validating older events."""


def profile_series(alias: str) -> str:
    """Prefer provider identity to vanity URL. Missing identity stays unknown."""
    return f"""CASE
        WHEN NULLIF(BTRIM({alias}.data->>'company_id'), '') IS NOT NULL
            THEN 'id:' || BTRIM({alias}.data->>'company_id')
        WHEN NULLIF(BTRIM({alias}.data->>'url'), '') IS NOT NULL
            THEN 'url:' || LOWER(RTRIM(BTRIM({alias}.data->>'url'), '/'))
        END"""


def exact_profile_count(alias: str) -> str:
    return f"""(CASE WHEN {alias}.data->>'employee_count' ~ '^[0-9]+$'
                 THEN ( {alias}.data->>'employee_count')::numeric > 0
                 ELSE FALSE END
           AND COALESCE({alias}.data->>'employee_count_from_band', 'false') = 'false')"""


def sized_profile_count(alias: str) -> str:
    """A positive headcount, exact or the middle of a small LinkedIn size band.

    The collector stores a band's middle only for bands that top out at 50
    (brightdata_linkedin.band_midpoint) and flags it employee_count_from_band.
    It is good enough to say how big a ten-person company is, so the map's
    size reading takes it. It is not a measurement, so anything that compares
    two readings (headcount change, headcount events) keeps exact_profile_count.
    """
    return f"""(CASE WHEN {alias}.data->>'employee_count' ~ '^[0-9]+$'
                 THEN ({alias}.data->>'employee_count')::numeric > 0
                 ELSE FALSE END)"""


def linked_in_employee_series(alias: str) -> str:
    return f"""CASE WHEN {alias}.source = 'linkedin_company_profile'
                             AND {exact_profile_count(alias)}
                     THEN {profile_series(alias)} END"""


def comparable(a: str, b: str) -> str:
    return f"(({a}) IS NOT NULL AND ({a}) = ({b}))"


def invalid_profile_change(event: str) -> str:
    """Legacy events include both source observations. Reject incomparable pairs."""
    return f"""({event}.event_type = 'headcount_change'
       AND {event}.attributes->>'source' = 'linkedin_company_profile'
       AND NOT EXISTS (
           SELECT 1
             FROM bw_entity_event_evidence curr
             JOIN bw_entity_observations co ON co.id = curr.observation_id
             JOIN bw_vendor_snapshots cs ON cs.id = co.snapshot_id
             JOIN bw_entity_event_evidence prev ON prev.event_id = curr.event_id
             JOIN bw_entity_observations po ON po.id = prev.observation_id
             JOIN bw_vendor_snapshots ps ON ps.id = po.snapshot_id
            WHERE curr.event_id = {event}.id
              AND curr.relationship = 'supports' AND prev.relationship = 'context'
              AND co.brand_id = po.brand_id
              AND co.field_key = 'employee_count' AND po.field_key = co.field_key
              AND co.observed_at > po.observed_at
              AND co.value_number = CASE WHEN {event}.attributes->>'to' ~ '^[0-9]+$'
                  THEN ({event}.attributes->>'to')::numeric END
              AND po.value_number = CASE WHEN {event}.attributes->>'from' ~ '^[0-9]+$'
                  THEN ({event}.attributes->>'from')::numeric END
              AND {comparable(linked_in_employee_series("cs"), linked_in_employee_series("ps"))}
       )) IS TRUE"""
