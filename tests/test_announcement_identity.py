"""The rule that folds a vendor's repeated posts into one announcement."""
from app.services import announcement_identity as ai


def _n(rows, vendor):
    return len(ai.fold([{"headline": h, "date": d} for d, h in rows], [vendor]))


def test_same_launch_said_five_times_is_one():
    rows = [("2026-11-16", "Exaforce launches ExaU, personal AI agent teams for security practitioners"),
            ("2026-11-16", "Exaforce launches ExaU, always-on AI agent team"),
            ("2026-11-16", "Exaforce launches ExaU, customizable AI security agents with persistent memory"),
            ("2026-11-17", "Exaforce launches ExaU, user-built AI security agents")]
    assert _n(rows, "Exaforce") == 1


def test_shared_family_name_is_two_products():
    rows = [("2026-09-07", "Imperum launches Virtus Cerebrum, a private SOC AI brain"),
            ("2026-09-17", "Imperum introduces Virtus Sentinel for AI security")]
    assert _n(rows, "Imperum") == 2


def test_version_numbers_keep_releases_apart():
    rows = [("2026-10-20", "Binalyze ships AIR 5.29 with new triage rules"),
            ("2026-11-10", "Binalyze ships AIR 5.30 with Automations"),
            ("2026-10-27", "Binalyze ships AIR 5.29 with new triage rules")]
    assert _n(rows, "Binalyze") == 2


def test_recap_within_a_week_folds_and_later_mention_does_not():
    recap = [("2026-11-11", "Kai Security extends platform to external attack surface with EASM"),
             ("2026-11-18", "Kai Security extends Autonomous Defense Platform with EASM for external attack surface")]
    assert _n(recap, "Kai Security") == 1
    later = [("2026-10-01", "Spharaka launches Sphere On-Premises with local SAGE reasoning"),
             ("2026-10-13", "Spharaka launches SAGE cybersecurity AI model")]
    assert _n(later, "Spharaka") == 2


def test_same_names_months_apart_are_two_announcements():
    rows = [("2026-08-01", "Andesite partners with Booz Allen Hamilton on government SOC modernization"),
            ("2026-10-10", "Andesite partners with Booz Allen Hamilton for government SOC operations")]
    assert _n(rows, "Andesite") == 2


def test_headline_naming_nothing_stands_alone():
    rows = [("2026-11-01", "Vendor launches a new platform capability"),
            ("2026-11-01", "Vendor launches a new platform capability"),
            ("2026-11-01", None)]
    assert _n(rows, "Vendor") == 3


# --- Across stages: rows as the review wrote them, counted as the map counts ---

#: Exaforce's 18 launch and partnership rows on the AI SOC market, 15 Sep to
#: 17 Nov 2026, exactly as bw_market_articles held them on 23 Nov 2026:
#: (date, review_headline, review_reason). The reasons are the ones the second
#: look wrote. The fold used to read them, and "Confirmed, matches post
#: content" names nothing, which is how it went quiet.
EXAFORCE_ROWS = [
    ("2026-09-15", "Exaforce announced Agentless AI Security for runtime AI agent visibility", "Product announcement made today with specific capabilities described."),
    ("2026-09-15", "Exaforce launches AI Agents Security at Runtime", "New named capability introduced within the platform"),
    ("2026-09-15", "Exaforce launches Exaforce AI Security platform capability", "Confirmed: named new product capability launched."),
    ("2026-09-17", "Exaforce introduced Agentless AI Security for AI agent visibility and control", "Product introduction announced on Tuesday, features described."),
    ("2026-09-23", "Exaforce partners with KDDI America and KDDI Europe", "Confirmed: named partners, go-to-market partnership."),
    ("2026-09-23", "Exaforce partners with KDDI America and KDDI Europe", "Post announces partnership between two named companies"),
    ("2026-09-24", "Exaforce launches ExaGo mobile app on App Store and Google Play", "Post announces ExaGo is now available on mobile stores"),
    ("2026-09-24", "Exaforce launches ExaGo mobile app on App Store and Google Play", "Post announces ExaGo is now available on mobile stores"),
    ("2026-10-01", "Exaforce partners with ITOCHU Techno-Solutions to launch CTC-MSS AI SOC Service", "Confirmed; named partnership and launch combined."),
    ("2026-10-22", "Exaforce releases ExaPHP2Shell tool for PHP2Shell vulnerability", "Tool named and released; summary matches post facts"),
    ("2026-11-11", "Exaforce adds Cloudflare Zero Wire as threat-hunting source", "Confirmed, new capability added to platform"),
    ("2026-11-11", "Exaforce adds Cloudflare Zero Wire feed to threat hunting service", "Post announces new feed integration into Exaforce product."),
    ("2026-11-14", "Exaforce launches Force ER emergency incident response service", "New named service introduced with specific capabilities"),
    ("2026-11-16", "Exaforce launches ExaU, always-on AI agents for security teams", "Confirmed, matches post content"),
    ("2026-11-16", "Exaforce launches ExaU, always-on AI agent team", "Confirmed; names ExaU launch with features."),
    ("2026-11-16", "Exaforce launches ExaU, customizable AI security agents with persistent memory", "New named product launch with described functionality"),
    ("2026-11-16", "Exaforce launches ExaU, personal AI agent teams for security practitioners", "Post announces new named product launch with details."),
    ("2026-11-17", "Exaforce launches ExaU, user-built AI security agents", "Confirmed; details specific agent roles and behavior."),
]


class _Conn:
    """Stands in for the database: answers the brand-name query only."""

    def execute(self, *_args, **_kwargs):
        return self

    def fetchall(self):
        return [(107, "Exaforce", "exaforce")]


def test_map_counts_real_review_rows_as_announcements():
    from app.services import market_horizon as mh
    posts = {107: [{"uri": f"u{i}", "customer": None, "headline": h, "date": d}
                   for i, (d, h, _reason) in enumerate(EXAFORCE_ROWS)]}
    assert mh._announcements(_Conn(), 2, posts) == {107: 10}


def test_fold_does_not_depend_on_the_reviewers_reason():
    """Whatever the second look writes as its reason, the count holds."""
    rows = [{"headline": h, "date": d, "reason": "Confirmed, matches post"}
            for d, h, _reason in EXAFORCE_ROWS]
    assert len(ai.fold(rows, ["Exaforce"])) == 10


def test_health_is_quiet_on_real_rows():
    posts = {107: [{"headline": h, "date": d} for d, h, _ in EXAFORCE_ROWS] * 3}
    result = ai.health(posts, {107: ["Exaforce"]})
    assert result["problems"] == []
    assert result["figures"]["posts"] == 54


def test_health_reports_headlines_that_stop_naming_things():
    """What 17 Nov 2026 would have looked like had the headline gone the way
    the reason did."""
    posts = {107: [{"headline": "Vendor launches a new capability", "date": "2026-11-16"}] * 50}
    problems = ai.health(posts, {107: ["Exaforce"]})["problems"]
    assert len(problems) == 2
    assert "0 of 50" in problems[0] and "0 of 50" in problems[1]


def test_health_says_nothing_on_a_handful_of_posts():
    posts = {107: [{"headline": "Vendor launches a new capability", "date": "2026-11-16"}] * 5}
    assert ai.health(posts, {107: ["Exaforce"]})["problems"] == []
