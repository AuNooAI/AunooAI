"""Is this timeline event one we already hold, told again?

The daily extraction asks a model for the day's developments and tells it the
titles from the last 14 days so it can reuse one "verbatim". Two things got
past that. A report that arrives after 14 days has nothing to reuse: Mave's
Series A was on the SOC market's timeline on 25 October 2026 and went in again
as new on 12 November. And the model rewords: "Palo Alto Networks negotiates
to acquire Clutch Security for approximately $500 million" on 7 November,
"Palo Alto Networks in talks to acquire Clutch Security for $500 million" on
12 November, two rows.

So the match is made here, in code, against every extracted event the scope
holds from the last ``LOOKBACK_DAYS``. Two titles are one event when they
start with the same name and then:

- both report a funding round, and do not name different rounds;
- both report an acquisition, and share half their other words;
- or share most of their other words and all of their numbers.

Titles that start with the same name and are the same story by the article
rule (``story_identity``) match too.

Merging two different events is the worse mistake, because the second one
then never shows as new. Hence the same leading name is required, a Series A
never matches a Series B, and anything else needs most of its words in common.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

#: How far back an event can be and still be "the same one, again".
LOOKBACK_DAYS = 180

#: Two funding reports for one company with no round named in one of them are
#: the same round when this close. Companies do not raise twice in a quarter.
FUNDING_WINDOW_DAYS = 120

_WORD = re.compile(r"[a-z0-9][a-z0-9.&'+-]*")
_STOP = frozenset("""
a an the of for to in on at by with from and or as its it is are was be has have
into over amid after before new via that this their his her not but than
""".split())
#: A title that starts with one of these does not start with a name.
_GENERIC_LEAD = frozenset("""
ai us uk eu report study survey research analysts experts security cybersecurity
soc market vendors companies firms startups industry coverage sentiment global
""".split())

_ROUND = re.compile(r"\b(pre-?seed|seed|series\s+[a-k]|ipo|growth round|debt)\b", re.I)
_FUNDING = re.compile(
    r"\b(rais(?:es|ed|ing)?|secur(?:es|ed)|clos(?:es|ed)|complet(?:es|ed)|lands?|funding|"
    r"financing|round)\b", re.I)
#: A funding report names an amount or a round. "Raises 2026 sales forecast"
#: and "raising concerns" have the verb and neither.
_AMOUNT = re.compile(r"[$€£]\s?\d|\b\d+(?:\.\d+)?\s?(?:m|bn|b|million|billion)\b", re.I)
_ACQUISITION = re.compile(
    r"\b(acquir\w+|acquisition|takeover|merg\w+|to buy|buys|bought|to pay \$)\b", re.I)
_LAUNCH = re.compile(
    r"\b(launch\w*|unveil\w*|introduc\w+|releas\w+|debut\w*|rolls? out|ships?)\b", re.I)
_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def _tokens(title: str) -> List[str]:
    return _WORD.findall((title or "").lower().replace("’", "'"))


def event_class(title: str) -> str:
    t = title or ""
    if _ACQUISITION.search(t):
        return "acquisition"
    if _FUNDING.search(t) and (_ROUND.search(t) or _AMOUNT.search(t)):
        return "funding"
    if _LAUNCH.search(t):
        return "launch"
    return "other"


def _round(title: str) -> Optional[str]:
    m = _ROUND.search(title or "")
    return re.sub(r"[\s-]+", " ", m.group(1).lower()) if m else None


def _lead(a: List[str], b: List[str]) -> List[str]:
    """The words both titles start with."""
    out: List[str] = []
    for x, y in zip(a, b):
        if x != y:
            break
        out.append(x)
    return out


def _rest(tokens: List[str], lead: int) -> set:
    return {t for t in tokens[lead:] if t not in _STOP and not _NUMBER.fullmatch(t.rstrip("mbk%"))}


def _numbers(title: str) -> set:
    return set(_NUMBER.findall(title or ""))


def _days_apart(a: Any, b: Any) -> Optional[int]:
    if isinstance(a, date) and isinstance(b, date):
        return abs((a - b).days)
    return None


def same_event(title_a: str, title_b: str, day_a: Any = None, day_b: Any = None) -> Optional[str]:
    """Why two event titles are the same event, or None when they are not."""
    if not title_a or not title_b:
        return None
    ta, tb = _tokens(title_a), _tokens(title_b)
    if not ta or not tb:
        return None
    if ta == tb:
        return "same title"
    lead = _lead(ta, tb)
    # The shared start has to be a name, and the verb is not part of it:
    # "Mave raises" and "Mave raises" share the name "mave".
    while lead and (lead[-1] in _STOP or event_class(lead[-1]) != "other"):
        lead.pop()
    if not lead or lead[0] in _GENERIC_LEAD or len(lead[0]) < 3:
        return None
    # The article rule for "same story", but only between titles that start
    # with the same name: without that, "Torq named to Fortune Cyber 60" was
    # BlinkOps's listing too, and Iran proposing a plan was Trump rejecting it.
    try:
        from app.services.story_identity import same_story
        if same_story(title_a, title_b):
            return "same story"
    except Exception:  # noqa: BLE001 - the article rule is a bonus, not a need
        pass
    ca, cb = event_class(title_a), event_class(title_b)
    if ca != cb:
        return None
    ra, rb = _rest(ta, len(lead)), _rest(tb, len(lead))
    shared = len(ra & rb) / len(ra | rb) if (ra | rb) else 1.0
    if ca == "funding":
        la, lb = _round(title_a), _round(title_b)
        if la and lb:
            return "same company, same round" if la == lb else None
        apart = _days_apart(day_a, day_b)
        if apart is not None and apart <= FUNDING_WINDOW_DAYS:
            return "same company, a funding round within four months"
        return None
    if ca == "acquisition":
        return "same acquirer, same deal" if shared >= 0.5 else None
    if shared >= 0.6 and _numbers(title_a) == _numbers(title_b):
        return "same name, same wording"
    return None


def find_earlier(title: str, day: Any, earlier: Iterable[Dict[str, Any]]) -> Optional[Tuple[Dict[str, Any], str]]:
    """The earliest held event that ``title`` repeats, with the reason.

    ``earlier`` rows carry ``title`` and ``event_date``. Rows dated after
    ``day`` or more than ``LOOKBACK_DAYS`` before it are not considered.
    """
    best: Optional[Tuple[Dict[str, Any], str]] = None
    for row in earlier:
        d = row.get("event_date")
        if isinstance(day, date) and isinstance(d, date):
            if d > day or d < day - timedelta(days=LOOKBACK_DAYS):
                continue
        why = same_event(title, row.get("title") or "", day, d)
        if why and (best is None or (isinstance(d, date) and isinstance(best[0].get("event_date"), date)
                                     and d < best[0]["event_date"])):
            best = (row, why)
    return best
