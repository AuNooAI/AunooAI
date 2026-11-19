"""Bind a claim and its citations to the text read during market review."""
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
from urllib.parse import urlsplit


_preview = ContextVar("market_claim_publication_preview", default=None)
_MEASURED = frozenset(("significant_hiring", "headcount_change"))


def version(values):
    return hashlib.sha256(json.dumps(values, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def claim_version(card, summary):
    return version([card["event_type"], card["headline"], summary, card.get("date"),
                    card.get("date_established"), sorted(
                        str(v.get("brand_id") or v["vendor"]) for v in card["vendors"])])


def public_excerpt(source):
    from app.services import market_post_review

    url = urlsplit(source["uri"])
    if url.scheme not in ("https", "http") or not url.hostname or url.username or "." not in url.hostname:
        return ""
    if market_post_review._has_full_text(source):
        return market_post_review.source_body(source)[:4400]
    if (url.hostname == "linkedin.com" or url.hostname.endswith(".linkedin.com")) \
            and source.get("bias_source") == "vendor:linkedin":
        return (source.get("summary") or "")[:1000]
    return ""


def _normalize(value):
    return " ".join(str(value).casefold().split())


def _passages_in(passages, source):
    return bool(passages) and all(
        isinstance(p, str) and len(p.strip()) >= 8 and _normalize(p) in source
        for p in passages)


@dataclass(frozen=True)
class CitationApproval:
    claim: str
    uri: str
    source_revision: str
    passages: tuple[str, ...]

    def supports(self, current_claim, current_source):
        excerpt = _normalize(current_source)
        return (self.claim == current_claim and self.source_revision == version(current_source)
                and _passages_in(self.passages, excerpt))


@dataclass(frozen=True)
class RepeatApproval:
    left: str
    right: str
    left_revision: str
    right_revision: str


@dataclass
class PublicationPreview:
    market_id: int
    days: int
    citation_approvals: list[CitationApproval]
    repeat_approvals: list[RepeatApproval]
    held: list
    duplicates: list
    publication: dict | None = field(default=None, init=False)
    unresolved_ids: set[str] = field(default_factory=set)


@contextmanager
def use_preview(preview):
    token = _preview.set(preview)
    try:
        yield preview
    finally:
        _preview.reset(token)


def frozen(market_id, days):
    preview=_preview.get()
    if preview is not None and (market_id,days)==(preview.market_id,preview.days):
        return deepcopy(preview.publication)
    return None


def freeze(market_id, days, result):
    preview=_preview.get()
    if preview is not None and (market_id,days)==(preview.market_id,preview.days):
        preview.publication=deepcopy(result)
    return result


def _publishers(conn, cards, sources):
    """Resolve platform ownership using the shared verified identity registry."""
    from sqlalchemy import text

    keys = {}
    for uri, row in sources.items():
        meta = row.get("social_meta") or {}
        platform = (meta.get("platform") or "").strip().lower()
        handle = (meta.get("author") or meta.get("username") or "").strip().lower().lstrip("@")
        if platform in ("x", "twitter"):
            platform = "x"
        if platform and handle:
            keys[uri] = (platform, handle)
    owners = defaultdict(set)
    if keys:
        handles = sorted({handle for _, handle in keys.values()})
        for row in conn.execute(text("""
            SELECT sa.platform,sa.handle_canonical,i.brand_id
              FROM social_accounts sa
              JOIN bw_entity_social_identities i ON i.social_account_id=sa.id
             WHERE sa.handle_canonical=ANY(:handles)
               AND i.status='verified' AND i.valid_to IS NULL
               AND i.relationship IN ('owned_company','product','executive','employee')
        """), {"handles":handles}).mappings():
            platform = "x" if row["platform"] in ("x","twitter") else row["platform"]
            owners[platform,row["handle_canonical"]].add(row["brand_id"])
    return {uri: owners[key] for uri,key in keys.items()}


def _classify_publisher(evidence, card, owners):
    uri=evidence["uri"]
    host=(urlsplit(uri).hostname or "").removeprefix("www.")
    brands={v["brand_id"] for v in card["vendors"] if v.get("brand_id") is not None}
    owner=brands & owners.get(uri,set())
    voice=evidence.get("voice")
    # Verified employees and product accounts speak for the vendor.
    if owner or voice=="owned":
        if not owner and len(brands)==1:
            owner=brands
        key="publisher:vendor:"+",".join(str(b) for b in sorted(owner)) if owner else None
        return {**evidence,"voice":"owned","key":key or f"publisher:{urlsplit(uri).hostname}"}
    social_host = host in ("x.com", "twitter.com", "linkedin.com", "reddit.com",
                           "bsky.app", "facebook.com", "instagram.com")
    if evidence.get("social") or social_host:
        # The literal post can support a fact. Its author's independence
        # remains unknown until the account is resolved.
        return {**evidence,"voice":"uncertain","key":f"publisher:unresolved:{uri}"}
    return {**evidence,"key":f"publisher:{host}"}


def _eligible_duplicates(cards, authorizations, claim_keys, source_versions, *, conflicts=None):
    """A repeat edge never implies approval of a third event."""
    edges=set()
    by_id={d["event_id"]:d for d in cards}
    for a in authorizations:
        if a.left not in by_id or a.right not in by_id:
            continue
        l,r=by_id[a.left],by_id[a.right]
        lk=(claim_keys[a.left],version(source_versions.get(l.get("headline_uri"),"")))
        rk=(claim_keys[a.right],version(source_versions.get(r.get("headline_uri"),"")))
        if (a.left_revision,a.right_revision)==(version(lk),version(rk)):
            edges.add(frozenset((a.left,a.right)))
    groups=[]
    for d in sorted(cards,key=lambda row:(row.get("date") or "9999",row["event_id"])):
        ident=d["event_id"]
        for group in groups:
            if all(frozenset((ident,m["event_id"])) in edges for m in group):
                group.append(d)
                break
        else:
            groups.append([d])
    if conflicts is None:
        return groups
    # Complete-link groups avoid merging through unverified transitive
    # links. Two group representatives can still have a direct, approved
    # same-occurrence decision. Hold the later group until that identity
    # conflict resolves; publishing both would repeat a known occurrence.
    kept = []
    for group in groups:
        ident = group[0]["event_id"]
        if any(frozenset((ident, earlier[0]["event_id"])) in edges for earlier in kept):
            conflicts.extend(group)
        else:
            kept.append(group)
    return kept


def sources_for(conn, market_id, developments, wider):
    from sqlalchemy import text
    cards=[d for d in developments+wider if d["event_type"] not in _MEASURED]
    uris=sorted({e["uri"] for d in cards for e in d["evidence"] if e.get("uri")})
    return {r["uri"]:dict(r) for r in conn.execute(text("""
        SELECT a.uri,a.title,a.summary,a.bias_source,a.social_meta,
               a.publication_date::date::text AS publication_day,
               r.raw_markdown AS full_text
          FROM articles a LEFT JOIN raw_articles r ON r.uri=a.uri
         WHERE a.uri=ANY(:uris)
    """),{"uris":uris}).mappings()}


def checked_cards(conn, preview, developments, wider, sources):
    from app.services import market_assessment as page
    from app.services.market_report_html import _summary_unless_duplicate

    cards = [d for d in developments+wider if d["event_type"] not in _MEASURED]
    ids = {d["event_id"] for d in wider}
    excerpts={u:public_excerpt(row) for u,row in sources.items()}
    owners=_publishers(conn,cards,sources)
    approvals={(a.claim,a.uri):a for a in preview.citation_approvals}
    published=[]
    keys={}
    for d in cards:
        if d["event_id"] in preview.unresolved_ids:
            preview.held.append({"event_id":d["event_id"],"headline":d["headline"],
                                 "reason":"occurrence identity is unresolved"})
            continue
        summary=_summary_unless_duplicate(d)
        claim=claim_version(d,summary)
        keys[d["event_id"]]=claim
        confirmed=[]
        for e in d["evidence"]:
            uri=e.get("uri")
            a=approvals.get((claim,uri))
            excerpt=excerpts.get(uri,"")
            if a and a.supports(claim,excerpt):
                confirmed.append(_classify_publisher(e,d,owners))
        if not confirmed:
            preview.held.append({"event_id":d["event_id"],"headline":d["headline"],
                                 "reason":"no approved source supports this claim revision"})
            continue
        item=deepcopy(d)
        item["evidence"]=confirmed
        item["evidence_count"]=len(confirmed)
        item["source_count"]=len({e["key"] for e in confirmed})
        item["independent_source_count"]=len({e["key"] for e in confirmed
                                              if e["voice"] in ("independent","primary")})
        item["source_types"]=sorted({e["source_type"] for e in confirmed})
        item["provenance"]=page.provenance_of(confirmed)
        if any(e["voice"]=="uncertain" for e in confirmed) \
                and not any(e["voice"]=="owned" for e in confirmed) \
                and not item["independent_source_count"]:
            preview.held.append({"event_id":d["event_id"],"headline":d["headline"],
                                 "reason":"source publisher relationship is unresolved"})
            continue
        item["provenance_label"]=page.PROVENANCE_LABELS[item["provenance"]]
        item["importance"]=page.importance_of(d["event_type"],item["provenance"])
        item["dek"]=summary
        item["summary"]=summary
        item["approved_claim_version"]=claim
        item["why_it_matters"]=""
        item["headline_uri"]=next((e["uri"] for e in confirmed
                                   if e["uri"]==d.get("headline_uri")),confirmed[0]["uri"])
        published.append(item)
    conflicts = []
    groups = _eligible_duplicates(published, preview.repeat_approvals, keys, excerpts,
                                  conflicts=conflicts)
    for card in conflicts:
        preview.held.append({"event_id":card["event_id"], "headline":card["headline"],
                             "reason":"same occurrence as another published group"})
    for group in groups:
        if len(group)>1:
            preview.duplicates.append({"kept":group[0]["event_id"],
                                       "restatements":[d["event_id"] for d in group[1:]]})
    kept=[g[0] for g in groups]
    return ([d for d in developments if d["event_type"] in _MEASURED]
            +[d for d in kept if d["event_id"] not in ids],
            [d for d in kept if d["event_id"] in ids])


def apply(conn, market_id, days, developments, wider):
    preview = _preview.get()
    if preview is None or (market_id, days) != (preview.market_id, preview.days):
        return developments, wider
    sources = sources_for(conn, market_id, developments, wider)
    return checked_cards(conn, preview, developments, wider, sources)
