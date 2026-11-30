"""Adapters for the data shapes consumed by the Q3 templates."""
import re


def _prior_period_label(period_label: str) -> str:
    match = re.fullmatch(r"Q([1-4]) (\d{4})", period_label)
    if not match:
        raise ValueError("Expected a quarterly period such as Q4 2026")
    quarter, year = (int(s) for s in match.groups())
    return f"Q{quarter - 1 if quarter > 1 else 4} {year if quarter > 1 else year - 1} baseline"


def events_for_scenario(events: list, scenario_name: str) -> tuple[list, list]:
    """Read only the two previously frozen lists. Keep their evidence order."""
    confirming, countering = [], []
    key = scenario_name.strip().casefold()
    for event in events:
        link, = event["scenario_relevance"]
        if link["scenario"].strip().casefold() == key:
            if link["direction"] == "confirms":
                confirming.append(event)
            elif link["direction"] == "counters":
                countering.append(event)
    return confirming, countering

