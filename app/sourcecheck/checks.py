"""The checks, one class each, in a registry the docs generator reads.

Page checks (identity, liveness, quality) read a :class:`PageRecord` under
construction. Citation checks (title, passage, datapoints) read a citation
and a page record. Every check is deterministic text and HTTP work; no
check calls a model. Each check has a name, a version, a
``describe()`` the docs are built from, and a ``run()`` that returns one
:class:`Finding`. A check that cannot run returns outcome ``unchecked``
with the reason in ``why``; it never returns nothing.

Bump a check's VERSION when its rule changes. The version is stored on
every finding and hashed into every citation row, so a verdict from before
the change stays recognisable and the replay command shows the difference.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List, Optional, Type

from app.sourcecheck import extract as ex
from app.sourcecheck import methods as me
from app.sourcecheck import textmatch as tm
from app.sourcecheck.types import Capture, Citation, Finding, PageRecord, USABLE_QUALITIES
from app.sourcecheck.urls import path_changed, registered_domain, host_of

REGISTRY: Dict[str, Type["Check"]] = {}


class Check:
    NAME = ""
    VERSION = "1"
    LAYER = "page"            # page | citation
    OUTCOMES: Dict[str, str] = {}
    DESCRIPTION = ""

    def __init_subclass__(cls, **kw):
        super().__init_subclass__(**kw)
        if cls.NAME:
            REGISTRY[cls.NAME] = cls

    @classmethod
    def version(cls) -> str:
        return f"{cls.NAME}/{cls.VERSION}"

    @classmethod
    def describe(cls) -> Dict[str, Any]:
        return {"name": cls.NAME, "version": cls.version(), "layer": cls.LAYER,
                "description": " ".join((cls.DESCRIPTION or cls.__doc__ or "").split()),
                "outcomes": dict(cls.OUTCOMES)}

    def finding(self, outcome: str, why: str, **evidence: Any) -> Finding:
        return Finding(check=self.NAME, version=self.version(), outcome=outcome, why=why, evidence=evidence)

    def unchecked(self, why: str, **evidence: Any) -> Finding:
        return self.finding("unchecked", why, **evidence)


#: The rules in ``citations.verdict_for``. Part of the reuse key, so a rule change
#: never reuses a verdict made under the old rule.
#: 2: the quote is judged against the stored copy whatever the link does now; the
#:    link is reported and held on separately (``Policy.hold_on_liveness``), 25 Oct 2026.
#: 3: a name the body does not carry fails the citation, like a figure or a date.
VERDICT_VERSION = "3"


def versions_hash(names: Optional[List[str]] = None, methods: Optional[List[str]] = None) -> str:
    parts = sorted(REGISTRY[n].version() for n in (names or REGISTRY)) + [f"verdict={VERDICT_VERSION}"]
    parts += [f"{k}={v}" for k, v in sorted(me.method_versions(me.enabled(methods)).items())]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def all_versions(methods: Optional[List[str]] = None) -> Dict[str, str]:
    out = {n: c.version() for n, c in sorted(REGISTRY.items())}
    out["verdict"] = VERDICT_VERSION
    out.update({f"method:{k}": v for k, v in me.method_versions(me.enabled(methods)).items()})
    return out


# ── page layer ────────────────────────────────────────────────────────────

class Identity(Check):
    """Whether the URL is one of our articles, after redirect wrappers are
    opened and the URL is put in canonical form."""
    NAME, LAYER = "identity", "page"
    OUTCOMES = {"known": "the canonical URL is an article we hold",
                "known_via_alias": "a stored alias or variant of the URL is an article we hold",
                "unknown": "no article of ours has this URL",
                "redirect_wrapper": "a Google News or google.com/url wrapper that could not be opened offline"}

    def run(self, rec: PageRecord, article, wrapper_unopened: bool) -> Finding:
        if wrapper_unopened:
            return self.finding("redirect_wrapper", "The URL is a redirect wrapper and the target could not be read from it.")
        if article is None:
            return self.finding("unknown", "No article of ours has this URL.", canonical_url=rec.canonical_url)
        if getattr(article, "matched_by", "uri") == "uri":
            return self.finding("known", "The URL is an article we hold.", article_id=str(article.id))
        return self.finding("known_via_alias", f"The URL matched an article through its {article.matched_by}.",
                            article_id=str(article.id), matched_by=article.matched_by)


class Liveness(Check):
    """Whether the page answers now, and whether the answer is the article.
    Paywall, blocked and unreachable are not dead: the link may open fine
    for a reader."""
    NAME, LAYER = "liveness", "page"
    VERSION = "3"      # 2: the route that obtained the article decides, not the first refusal;
                       # 3: a fetch skipped for a recent lasting refusal reports that refusal, not stored_only
    OUTCOMES = {"live": "2xx and the page is an article", "dead": "404, 410, or 5xx twice",
                "soft_404": "200 but the page says the content is gone",
                "moved": "redirected to a different path", "redirect_home": "redirected to the site's front page",
                "paywall": "401/402/403/451 from a paywalled publisher, or a paywall marker in the page",
                "blocked": "a bot wall or a 429", "unreachable": "timeout, TLS or connection failure",
                "stored_only": "no fetch ran; only stored text was read"}

    def run(self, rec: PageRecord, attempts: List[Capture], recent: Optional[Dict[str, str]] = None) -> Finding:
        """``recent`` is the store's lasting refusals for the URL (route -> error, such as
        ``HTTP 404``). The route is skipped when it refused lately, and that refusal is
        then the answer: a dead link stays dead on every later run."""
        fetched = [a for a in attempts if a.method != "stored" and (a.status is not None or a.error)]
        if not fetched:
            for route, err in sorted((recent or {}).items()):
                m = re.search(r"\b(\d{3})\b", str(err))
                code = int(m.group(1)) if m else None
                ev = {"status": code, "method": route, "error": err, "recorded": True}
                if code in (404, 410):
                    return self.finding("dead", f"The page answered HTTP {code} on a recent fetch ({route}); it was not fetched again.", **ev)
                if code in (401, 402, 403, 451):
                    domain = registered_domain(host_of(rec.canonical_url))
                    kind = "paywall" if domain in ex.PAYWALL_DOMAINS or code == 402 else "blocked"
                    return self.finding(kind, f"The site refused this client with HTTP {code} on a recent fetch ({route}); it was not fetched again.", **ev)
            return self.finding("stored_only", "No live fetch ran for this page; the stored text was used.")
        # The attempt that got the article decides: a 403 against our client followed by a
        # route that read the page means the page is there for a reader. Otherwise the first
        # attempt with a status beats a transport error.
        best = next((a for a in fetched if a.status is not None and a.quality in USABLE_QUALITIES), None) \
            or next((a for a in fetched if a.status is not None), fetched[-1])
        status, text = best.status, (best.full_text or best.body_text or "")
        markers = ex.body_markers(text) if text else {"paywall": None, "bot_wall": None, "not_found": None}
        domain = registered_domain(host_of(best.final_url or best.url))
        ev = {"status": status, "final_url": best.final_url, "method": best.method, "error": best.error}
        if status is None:
            if best.quality == "unchecked" and str(best.error or "").startswith("budget"):
                return self.unchecked(f"No fetch ran: {best.error}.", **ev)
            return self.finding("unreachable", f"The page did not answer: {best.error}.", **ev)
        if status in (404, 410):
            return self.finding("dead", f"The page answers HTTP {status}.", **ev)
        if status >= 500:
            twice = sum(1 for a in fetched if a.status and a.status >= 500) >= 2
            return self.finding("dead" if twice else "unreachable", f"The server answers HTTP {status}.", **ev)
        if status in (401, 402, 403, 451):
            if domain in ex.PAYWALL_DOMAINS or status == 402 or markers["paywall"]:
                return self.finding("paywall", f"HTTP {status} from a paywalled publisher.", **ev)
            return self.finding("blocked", f"HTTP {status}: the site refused this client" +
                                (" with a bot check" if markers["bot_wall"] else "") + ".", **ev)
        if status == 429:
            return self.finding("blocked", "HTTP 429: rate limited.", **ev)
        if markers["bot_wall"]:
            return self.finding("blocked", f"A bot check was served with HTTP {status} ({markers['bot_wall']!r}).", **ev)
        if markers["not_found"] or (best.quality in ("missing", "short") and markers["not_found"]):
            return self.finding("soft_404", f"The page answers HTTP {status} but says the content is gone ({markers['not_found']!r}).", **ev)
        if best.quality in ("missing", "short", "navigation_page") and len(text) < 400 and markers["not_found"] is None \
                and any(w in (best.page_title or "").lower() for w in ("not found", "404", "error")):
            return self.finding("soft_404", "The page answers HTTP 200 with almost no text and an error title.", **ev)
        moved = path_changed(best.url, best.final_url or best.url)
        if moved == "home":
            return self.finding("redirect_home", f"The URL now lands on {best.final_url}.", **ev)
        if moved == "other":
            return self.finding("moved", f"The URL redirects to a different page: {best.final_url}.", **ev)
        if markers["paywall"]:
            return self.finding("paywall", f"The page carries a paywall marker ({markers['paywall']!r}).", **ev)
        if domain in ex.PAYWALL_DOMAINS and best.quality not in USABLE_QUALITIES:
            return self.finding("paywall", "A paywalled publisher answered without the article text.", **ev)
        return self.finding("live", f"The page answers HTTP {status} and holds article text." if best.quality in USABLE_QUALITIES
                            else f"The page answers HTTP {status}.", **ev)


class Quality(Check):
    """What kind of text we hold for the page, and whether it may ground a
    passage. Only usable, short_usable and possibly_truncated may."""
    NAME, LAYER = "quality", "page"
    OUTCOMES = {q: q for q in ex.QUALITIES}

    def run(self, rec: PageRecord, cap: Optional[Capture]) -> Finding:
        if cap is None:
            return self.finding("missing", "No text was obtained for this page from any route.")
        why = {
            "usable": "Full article text is held.",
            "short_usable": f"A short original ({cap.chars} characters) that matches the title is held; it can ground a narrow claim.",
            "possibly_truncated": "Article text is held but its end may be missing.",
            "short": f"Only {cap.chars} characters of text are held, too little to ground anything.",
            "title_mismatch": "The text does not carry the article's title words; it may be another page.",
            "scrape_error": "The stored text is a scraper error message, not the page.",
            "consent_page": "The text is a cookie consent page.",
            "navigation_page": "The text is a navigation or headline-list page.",
            "placeholder": "The text is a sign-in or enable-JavaScript placeholder.",
            "missing": cap.error or "No article text was found.",
            "unchecked": cap.error or "The text could not be examined.",
        }.get(cap.quality, cap.quality)
        return self.finding(cap.quality, why, method=cap.method, chars=cap.chars, capture_id=cap.id,
                            extractor=cap.extractor)


class Reputation(Check):
    """What kind of outlet the page belongs to, from its Media Bias/Fact Check
    record through the saas trust service: factual reporting, bias,
    credibility, and the owner. About the source, not the sentence; it never
    changes a citation verdict. A policy may hold a document on it."""
    NAME, LAYER = "reputation", "page"
    OUTCOMES = {"pass": "high or very high factual reporting, or high credibility",
                "warn": "mixed factual reporting or medium credibility",
                "fail": "low or very low factual reporting, or low credibility",
                "neutral": "no Media Bias/Fact Check record for this outlet: not measured, never clean",
                "unchecked": "the trust service was not configured or did not answer",
                "not_requested": "the mbfc_reputation method is not enabled"}

    def run(self, rec: PageRecord, data: Optional[Dict[str, Any]]) -> Finding:
        if data is None:
            return self.unchecked("The saas trust service is not configured on this site or did not answer.")
        if data.get("error"):
            return self.unchecked(f"The trust service did not answer: {data['error']}.")
        src = data.get("source") or {}
        tone = src.get("tone") or "neutral"
        tone = tone if tone in ("pass", "warn", "fail", "neutral") else "neutral"
        reasons = "; ".join(src.get("reasons") or [])
        why = {"pass": f"{src.get('detail') or 'The outlet'}: {reasons or 'rated well by Media Bias/Fact Check'}.",
               "warn": f"{src.get('detail') or 'The outlet'}: {reasons or 'mixed record'}.",
               "fail": f"{src.get('detail') or 'The outlet'}: {reasons or 'poor factual record'}.",
               "neutral": f"{src.get('detail') or 'The outlet'} has no Media Bias/Fact Check rating; not measured, not clean."}[tone]
        return self.finding(tone, why, outlet=src.get("detail"), rating=src.get("rating"), bias=src.get("tag"),
                            reasons=src.get("reasons"), owner=data.get("owner"), rated_by=data.get("rated_by"),
                            in_corpus=data.get("in_corpus"))


class Origin(Check):
    """Whether the cited page itself reads as AI-written, by the house
    AI-tells rules over the article body: tells per thousand words, by type.
    Em dashes, lists of three and sentences opening with "But" are ordinary in
    edited journalism and are not counted. A page under 200 words is unchecked,
    and "rewrite" needs at least four tells of two kinds.
    About the source, not the sentence; never changes a citation verdict."""
    NAME, LAYER = "origin", "page"
    VERSION = "2"      # 2: em dashes, lists of three and sentence-opening conjunctions are not counted on a published page;
                       #    under 200 words is unchecked; "rewrite" needs four tells of two kinds as well as the density
    OUTCOMES = {"clean": "no or almost no tells per thousand words", "acceptable": "a few tells per thousand words",
                "rewrite": "dense with tells of more than one kind: the page may be AI-written",
                "unchecked": "no body text, too short to judge, or the detector is not installed", "not_requested": "the ai_tells method is not enabled"}

    def run(self, rec: PageRecord, data: Optional[Dict[str, Any]]) -> Finding:
        if data is None:
            return self.unchecked("The AI-tells detector is not installed on this site, or the page has no body text.")
        if data.get("error"):
            return self.unchecked(f"The detector did not answer: {data['error']}.")
        v = data.get("verdict") or "unchecked"
        v = v if v in ("clean", "acceptable", "rewrite") else "unchecked"
        why = {"clean": f"{data.get('tell_count', 0)} AI tells in {data.get('words', 0)} words; reads as human-written.",
               "acceptable": f"{data.get('tell_count', 0)} AI tells in {data.get('words', 0)} words ({data.get('tells_per_1000_words')} per thousand).",
               "rewrite": f"{data.get('tell_count', 0)} AI tells in {data.get('words', 0)} words ({data.get('tells_per_1000_words')} per thousand); the page may be AI-written.",
               "unchecked": data.get("why") or "The detector gave no verdict."}[v]
        return self.finding(v, why, tell_count=data.get("tell_count"), words=data.get("words"),
                            tells_per_1000_words=data.get("tells_per_1000_words"), by_type=data.get("by_type"))


# ── citation layer ────────────────────────────────────────────────────────

class Title(Check):
    """Whether the title the output prints matches the page's own title.
    Publishers rewrite headlines, so partial is not a failure on its own."""
    NAME, LAYER = "title", "citation"
    VERSION = "4"      # 2: social posts not_applicable; 3: short link labels; 4: the stored article title also counts, and a mismatch against both is a failure
    OUTCOMES = {"match": "same headline after folding and suffix removal", "partial": "related headline",
                "mismatch": "a different headline", "no_page_title": "the page gave no title",
                "no_printed_title": "the output printed no title for this source",
                "label": "the output printed a short label (an outlet name, 'source'), not a headline",
                "not_applicable": "a social post: the page title is the platform's, not a headline"}
    LABEL_MAX_WORDS = 3
    POST_PLATFORMS = frozenset({"linkedin.com", "x.com", "twitter.com", "bsky.app", "reddit.com", "facebook.com",
                                "threads.net", "mastodon.social", "youtube.com", "tiktok.com", "instagram.com"})

    def run(self, cit: Citation, rec: PageRecord) -> Finding:
        if registered_domain(host_of(rec.final_url or rec.canonical_url or cit.url)) in self.POST_PLATFORMS:
            return self.finding("not_applicable", "A social post has no headline of its own to compare.")
        if not (cit.printed_title or "").strip():
            return self.finding("no_printed_title", "The output prints no title for this source.")
        candidates = [t for t in (rec.page_title, rec.stored_title) if (t or "").strip()]
        if not candidates:
            return self.finding("no_page_title", "Neither the page nor our record gave a title to compare with.")
        best = None
        for cand in candidates:
            sim = tm.title_similarity(cit.printed_title, cand)
            out = tm.title_outcome(sim)
            if best is None or ("match", "partial", "mismatch").index(out) < ("match", "partial", "mismatch").index(best[0]):
                best = (out, sim, cand)
        out, sim, matched_against = best
        if out != "match" and len(cit.printed_title.split()) <= self.LABEL_MAX_WORDS:
            # The newsletter and Auspex print "[Reuters](url)", "[Huntbase post](url)": a label,
            # not the headline. Nothing to compare (newsletter job 403, 25 Oct 2026).
            return self.finding("label", "The output prints a short label for this source, not its headline.",
                                printed=cit.printed_title, page_title=rec.page_title)
        why = {"match": "The printed title is the article's title.",
               "partial": "The printed title is related to the article's title but not the same.",
               "mismatch": "The printed title is neither the page's headline nor the title we hold for this article."}[out]
        return self.finding(out, why, printed=cit.printed_title, page_title=rec.page_title, stored_title=rec.stored_title,
                            matched_against=matched_against, **sim)


class Passage(Check):
    """Whether the quote the output attributes to the page is in the page's
    main body, as written: every character of every word, case included.
    Only a line break for a space, markup around the same words, or a
    typographic quote or dash for a straight one is forgiven. A hit only in
    the headline, a link list or outside the body is reported and does not
    ground. Whether a paraphrase is faithful is not this check's question."""
    NAME, LAYER = "passage", "citation"
    VERSION = "5"      # 2: case is never folded; 3: finders are plug-in methods; 4: looks in every usable text of the page, record first;
                       # 5: when the precise extraction is thin, the wider text counts as body (extract.effective_body)
    OUTCOMES = {"found": "exact text in the body, case included (match kind recorded: exact, whitespace, markdown, typographic)",
                "found_outside_body": "in the page but not in the article body",
                "found_in_title": "the quote is the headline", "found_in_links": "the quote is in a link list",
                "found_in_furniture": "the quote is in a furniture line (related, advertisement, share)",
                "not_found": "not in the page", "no_quote": "the citation carries no quote",
                "unchecked": "no usable page text"}

    def run(self, cit: Citation, rec: PageRecord, methods: Optional[List[str]] = None) -> Finding:
        q = (cit.quote or "").strip()
        if len(q) < tm.MIN_QUOTE_CHARS:
            return self.finding("no_quote", "The citation carries no quote of at least 20 characters.")
        if rec.capture is None or not rec.usable():
            return self.unchecked("No usable page text to look in.")
        # The content of record first (stored text when we hold it), then every other
        # usable text captured for this page in this run (the live fetch): a quote may
        # sit in a table row the live extraction dropped, or in a paragraph added since
        # the page was stored.
        cands = [rec.capture] + [a for a in (rec.attempts or []) if a is not rec.capture
                                 and a.quality in USABLE_QUALITIES and (a.full_text or a.body_text)]
        finders = [n for n in me.deterministic(me.enabled(methods)) if n in me.FINDERS]
        hit = None
        used = None
        cap = rec.capture
        full = ""
        for cap in cands:
            full = cap.full_text or cap.body_text or ""
            regions = cap.regions or {}
            title_r = [tuple(x) for x in regions.get("title", [])]
            link_r = [tuple(x) for x in regions.get("links", [])]
            furn_r = [tuple(x) for x in regions.get("furniture", [])]

            def skip(p, _full=full, _t=title_r, _l=link_r, _f=furn_r):
                return (tm.overlaps(p["start"], p["end"], _t) or tm.overlaps(p["start"], p["end"], _l)
                        or tm.overlaps(p["start"], p["end"], _f)
                        or tm.is_title_line(_full, p["start"], p["end"], rec.page_title, p["quote"]))

            for name in finders:
                hit = me.FINDERS[name]().find(q, full, cap.body_text or "", skip=skip)
                if hit is not None:
                    used = name
                    break
            if hit is not None:
                break
        if hit is None:
            return self.finding("not_found", "The quote is not in the page.", quote=q[:200], finders=finders,
                                captures_searched=[c.id for c in cands])
        s, e = hit.start, hit.end
        ev = {"start": s, "end": e, "match": hit.match, "quote": hit.text[:500], "capture_id": cap.id, "finder": used,
              "text_source": "record" if cap is rec.capture else f"live:{cap.method}"}
        if tm.overlaps(s, e, title_r) or tm.is_title_line(full, s, e, rec.page_title, hit.text):
            return self.finding("found_in_title", "The quote is the page's headline, not its body.", **ev)
        if tm.overlaps(s, e, link_r):
            return self.finding("found_in_links", "The quote sits in a list of links (related stories), not the body.", **ev)
        if tm.overlaps(s, e, furn_r):
            return self.finding("found_in_furniture", "The quote sits in page furniture, not the body.", **ev)
        body, basis = ex.effective_body(cap.body_text, cap.full_text, rec.page_title or cap.page_title, cap.extractor)
        ev["body_basis"] = basis
        if cap.extractor == "trafilatura" and body and tm.find_passage(body, q) is None:
            return self.finding("found_outside_body", "The quote is on the page but outside the article body.", **ev)
        return self.finding("found", f"The quote is in the article body ({hit.match} match).", **ev)


class Datapoints(Check):
    """Whether every figure, name and date the sentence asserts is in the
    page's main body. Numbers are normalised on both sides; names may appear
    as a word form; dates match by day when the sentence gives one. When the
    precise extraction kept under 1,500 characters, or under half of what the
    wider extraction kept, the wider text counts as body too, without its
    title, link-only and teaser lines (recorded as ``body_basis``)."""
    NAME, LAYER = "datapoints", "citation"
    VERSION = "13"     # ... 9: no month inference; 10: validators are plug-in methods (methods.py), regex_patterns added;
                       # 11: a datapoint missing from the record is looked for in the page's other usable texts;
                       # 12: a bare B after a figure is billion (textmatch; on wileytest since 9 Nov 2026);
                       # 13: when the precise extraction is thin, the wider text counts as body (extract.effective_body);
                       #     compound number words ("Fifty-two"); a unit-less range against ends written with their unit
    OUTCOMES = {"all_found": "every datapoint is in the body", "some_found": "some are, some are not",
                "none_found": "none of them is", "no_datapoints": "the sentence asserts no checkable specific",
                "unchecked": "no usable page text"}
    #: datapoint kinds whose absence fails the citation. Names joined on 25 Oct 2026, after the
    #: name matcher was fixed (names v2) and a measurement of every name gap in the audit tables
    #: found most of what remained were names the cited page does not carry.
    HARD_KINDS = ("figure", "date", "pattern", "name")

    def run(self, cit: Citation, rec: PageRecord, methods: Optional[List[str]] = None, patterns: Optional[Dict[str, str]] = None) -> Finding:
        cap = rec.capture
        if cap is None or not rec.usable():
            return self.unchecked("No usable page text to look in.")
        body, basis = ex.effective_body(cap.body_text, cap.full_text, rec.page_title or cap.page_title, cap.extractor)
        full = cap.full_text or body
        fbody = tm.fold(body)
        context = {"printed_title": cit.printed_title, "host": host_of(rec.final_url or rec.canonical_url or cit.url),
                   "published": rec.published, "patterns": patterns or {}}
        validators = [n for n in me.deterministic(me.enabled(methods)) if n in me.VALIDATORS]
        found, missing, outside = [], [], []
        for name in validators:
            for d in me.VALIDATORS[name]().validate(cit.claim_text, body, full, context=context):
                entry = {"kind": d.kind, "text": d.text, "method": name}
                if d.via and d.via != "body":
                    entry["via"] = d.via
                if d.note:
                    entry["note"] = d.note
                if d.found:
                    found.append(entry)
                elif d.via == "full_text":
                    outside.append(entry)
                else:
                    missing.append(entry)
        if missing or outside:
            # Like the passage finder: the record first, then the page's other usable texts
            # (a live extraction can hold a line the stored copy lost, and the reverse).
            others = [a for a in (rec.attempts or []) if a is not cap and a.id != cap.id
                      and a.quality in USABLE_QUALITIES and (a.body_text or a.full_text)]
            for other in others:
                if not (missing or outside):
                    break
                obody, _ = ex.effective_body(other.body_text, other.full_text, other.page_title, other.extractor)
                ofull = other.full_text or obody
                hits = set()
                for name in validators:
                    for d in me.VALIDATORS[name]().validate(cit.claim_text, obody, ofull, context=context):
                        if d.found:
                            hits.add((d.kind, d.text))
                for lst in (missing, outside):
                    for entry in list(lst):
                        if (entry["kind"], entry["text"]) in hits:
                            lst.remove(entry)
                            entry.pop("note", None)
                            entry["via"] = f"live:{other.method}" if other.method != "stored" else "stored"
                            entry["capture_id"] = other.id
                            found.append(entry)
        relative = tm.relative_times(cit.claim_text)
        # Lower-case specifics ("transportation", "endpoint detection", "national security") are
        # where substitutions hid in the corrections test (25 Oct 2026). They vary too much with
        # paraphrase to decide a verdict, so they are evidence for the reader and the model, not a rule.
        terms_missing = tm.content_terms_missing(cit.claim_text, fbody)
        ev = {"found": found, "missing": missing, "outside_body": outside, "relative_time": relative,
              "terms_missing": terms_missing, "capture_id": cap.id, "validators": validators, "body_basis": basis}
        total = len(found) + len(missing) + len(outside)
        if total == 0:
            return self.finding("no_datapoints", "The sentence asserts no figure, name or date to check.", **ev)
        if not missing and not outside:
            note = f" The body does not use the words {', '.join(repr(t) for t in terms_missing[:3])}." if terms_missing else ""
            return self.finding("all_found", f"All {total} datapoints are in the article body.{note}", **ev)
        if not found:
            what = "; ".join(f"{m['kind']} {m['text']!r}" for m in (missing + outside)[:4])
            return self.finding("none_found", f"None of the sentence's datapoints is in the article body ({what}).", **ev)
        what = "; ".join(f"{m['kind']} {m['text']!r}" + (" (outside the body)" if m in outside else "")
                         for m in (missing + outside)[:4])
        return self.finding("some_found", f"{len(found)} of {total} datapoints are in the body; not found: {what}.", **ev)


class Paraphrase(Check):
    """A model's side reading, only when a policy enables a model method
    (``jev_paraphrase``). Says whether the body states the claim in other
    words, with the chunk and the probabilities recorded. Never part of the
    verdict: ``citations.verdict_for`` does not read it. For the reader and
    for routing by policy."""
    NAME, LAYER = "paraphrase", "citation"
    VERSION = "1"
    OUTCOMES = {"supports": "the model reads a body chunk as stating the claim with its specifics",
                "contradicts": "the model reads a body chunk as giving a different account",
                "says_nothing": "the model finds no chunk that addresses the claim",
                "unchecked": "the model did not answer", "not_requested": "no model method is enabled by the policy"}

    def run(self, cit: Citation, rec: PageRecord, methods: Optional[List[str]] = None, host=None) -> Finding:
        names = me.model_methods(me.enabled(methods))
        if not names:
            return self.finding("not_requested", "No model method is enabled by the policy.")
        if rec.capture is None or not rec.usable():
            return self.unchecked("No usable page text for a model to read.")
        name = names[0]
        reading = me.FINDERS[name](host=host).read(cit.claim_text, rec.capture.body_text or rec.capture.full_text or "")
        ev = {k: v for k, v in reading.items() if k not in ("response", "outcome")}
        ev["method"] = f"{name}/{me.FINDERS[name].VERSION}"
        ev["kind"] = "model"
        out = reading.get("outcome", "unchecked")
        p = (reading.get("probabilities") or {}).get(out)
        why = {"supports": f"A model reads the body as stating this claim" + (f" (p={p:.2f})" if p is not None else "") + "; side reading, not part of the verdict.",
               "contradicts": f"A model reads the body as giving a different account" + (f" (p={p:.2f})" if p is not None else "") + "; side reading, not part of the verdict.",
               "says_nothing": "A model finds no chunk of the body that addresses the claim; side reading, not part of the verdict.",
               "unchecked": f"The model did not answer: {reading.get('error') or 'no reading'}."}[out]
        return self.finding(out, why, **ev)
