"""Finish review and publish one version through the regular market tick."""
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import logging
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import text

from app.services import market_claim_publication as claim
from app.services import market_publication_review as checks
from app.services import market_publication_store as store


logger = logging.getLogger(__name__)
CONTINUATION_ROUNDS = 4
RETRY_THRESHOLD = 2


def load_decisions(conn, market_id, requests):
    return {row["digest"]: row["answer"] for row in conn.execute(text("""
        SELECT digest, answer FROM bw_market_publication_decisions
         WHERE market_id=:market AND digest=ANY(:keys)
    """), {"market": market_id, "keys": list(requests)}).mappings()}


def save_decisions(conn, market_id, requests, answers):
    if not answers:
        return
    conn.execute(text("""
        INSERT INTO bw_market_publication_decisions(market_id,digest,kind,request,answer)
        VALUES (:market,:key,:kind,CAST(:request AS jsonb),CAST(:answer AS jsonb))
        ON CONFLICT DO NOTHING
    """), [{"market": market_id, "key": key, "kind": requests[key].kind,
            "request": json.dumps(requests[key].data), "answer": json.dumps(answer)}
           for key, answer in answers.items()])


async def decide(conn, market_id, requests):
    requests = {r.key: r for r in requests}
    known = load_decisions(conn, market_id, requests)
    local = {r.key: {"verdict": "no_public_excerpt", "passages": [],
                     "why": "No retained public excerpt"}
             for r in requests.values()
             if r.kind == "citation" and not r.data["source_text"] and r.key not in known}
    delayed = {row[0] for row in conn.execute(text("""
        SELECT digest FROM bw_market_publication_attempts
         WHERE market_id=:market AND digest=ANY(:keys) AND unanswered>=:threshold
           AND tried_at > NOW() - INTERVAL '1 hour'
    """), {"market":market_id, "keys":list(requests), "threshold":RETRY_THRESHOLD})}
    todo = [r for r in requests.values()
            if r.key not in known and r.key not in local and r.key not in delayed]
    todo = todo[:checks.review_limit(len(todo))]
    # The DB may close idle transactions before the provider replies.
    conn.commit()
    pending = await checks.review(todo)
    save_decisions(conn, market_id, requests, {**local, **pending})
    missed = [{"market": market_id, "key": r.key} for r in todo if r.key not in pending]
    if missed:
        conn.execute(text("""
            INSERT INTO bw_market_publication_attempts(market_id,digest,unanswered)
            VALUES (:market,:key,1)
            ON CONFLICT (market_id,digest) DO UPDATE
              SET unanswered=bw_market_publication_attempts.unanswered+1, tried_at=now()
        """), missed)
        delayed.update(row[0] for row in conn.execute(text("""
            SELECT digest FROM bw_market_publication_attempts
             WHERE market_id=:market AND digest=ANY(:keys) AND unanswered>=:threshold
        """), {"market":market_id,"keys":[row["key"] for row in missed],
               "threshold":RETRY_THRESHOLD}))
    conn.commit()
    unavailable = {key: {"verdict":"unanswered","passages":[],
                         "why":"Reviewer returned no valid decision after retries"}
                   for key in delayed}
    return {**unavailable, **known, **local, **pending}, len(local) + len(todo)


def collect_citations(developments, wider, sources):
    from app.services.market_report_html import _summary_unless_duplicate

    by_id = {}
    excerpts = {uri: claim.public_excerpt(s) for uri, s in sources.items()}
    cards = sorted(developments + wider, key=lambda d: d.get("date") or "", reverse=True)
    for card in cards:
        if card["event_type"] in claim._MEASURED:
            continue
        summary = _summary_unless_duplicate(card)
        seen = set()
        rows = []
        for evidence in card["evidence"]:
            uri = evidence.get("uri")
            if not uri or uri in seen:
                continue
            seen.add(uri)
            source = sources.get(uri, {"uri": uri})
            excerpt = excerpts.get(uri, "")
            request = checks.citation_request(card, summary, source, excerpt)
            rows.append((uri, request))
        by_id[card["event_id"]] = (card, claim.claim_version(card, summary), rows)
    return by_id, excerpts


def approvals_from_decisions(by_id, excerpts, decisions):
    approvals = []
    evidence = []
    for ident, (card, revision, rows) in by_id.items():
        for uri, request in rows:
            answer = decisions.get(request.key, {"verdict": "pending"})
            evidence.append({"event_id": ident, "claim": revision, "uri": uri,
                             "decision": request.key, "verdict": answer["verdict"]})
            if answer["verdict"] == "supports":
                approvals.append(claim.CitationApproval(
                    revision, uri, claim.version(excerpts[uri]), tuple(answer["passages"])))
    return approvals, evidence


def collect_occurrences(cards, by_id):
    pairs = []
    cards = sorted(cards, key=lambda d: (d.get("date") or "9999", d["event_id"]))
    for i, left in enumerate(cards):
        if left["event_type"] in claim._MEASURED:
            continue
        for right in cards[i+1:]:
            if right["event_type"] in claim._MEASURED or not checks.possible_repeat(left, right):
                continue
            primary = [dict(by_id[c["event_id"]][2])[c["headline_uri"]] for c in (left, right)]
            pairs.append((left, right, checks.occurrence_request(*primary)))
    # Protect the latest reader-facing window first while backfilling history.
    pairs.sort(key=lambda pair: pair[1].get("date") or "", reverse=True)
    return pairs


def repeat_results(pairs, answers, by_id, excerpts):
    repeats = []
    held = set()
    outcomes = []
    same = {}
    distinct = set()
    for left, right, request in pairs:
        answer = answers.get(request.key, {"verdict": "pending"})
        verdict = answer["verdict"]
        li, ri = left["event_id"], right["event_id"]
        outcomes.append({"left": li, "right": ri, "decision": request.key, "verdict": verdict})
        if verdict == "same_event":
            def revision(card):
                return claim.version((by_id[card["event_id"]][1],
                                      claim.version(excerpts[card["headline_uri"]])))
            repeats.append(claim.RepeatApproval(li, ri, revision(left), revision(right)))
            same.setdefault(li, set()).add(ri)
            same.setdefault(ri, set()).add(li)
        elif verdict == "distinct":
            distinct.add(frozenset((li, ri)))
        elif verdict in ("left_contains_right", "right_contains_left"):
            left_request = dict(by_id[li][2])[left["headline_uri"]]
            prompt_left = li if left_request.key == request.participants[0] else ri
            prompt_right = ri if prompt_left == li else li
            held.add(prompt_left if verdict == "left_contains_right" else prompt_right)
        else:
            held.add(ri)
    for ident, neighbors in same.items():
        if any(pair <= neighbors for pair in distinct):
            held.add(ident)
    return repeats, held, outcomes


def persist_identities(conn, market_id, published, repeats):
    previous = store.current_generation(conn, market_id)
    identities = dict(previous["payload"].get("occurrence_ids", {})) if previous else {}
    linked = {group["kept"]: group["restatements"] for group in repeats}
    assigned = set()
    for card in sorted(published, key=lambda d: (d.get("date") or "", d["event_id"])):
        candidate = card["event_id"]
        group = [candidate, *linked.get(candidate, ())]
        stable = next((identities[key] for key in group if key in identities
                       and identities[key] not in assigned), None)
        if stable is None:
            stable = uuid5(NAMESPACE_URL, f"market:{market_id}:occurrence:{candidate}").hex
            if stable in assigned:
                stable = uuid5(NAMESPACE_URL, f"market:{market_id}:split:{candidate}").hex
        assigned.add(stable)
        card["candidate_event_id"] = candidate
        card["event_id"] = stable
        for key in group:
            identities[key] = stable
    return identities


def collection_by_day(conn, market_id):
    return {day: count for day, count in conn.execute(text("""
        SELECT COALESCE(a.publication_date, a.submission_date)::date::text, COUNT(*)
          FROM bw_market_articles ma JOIN articles a ON a.uri=ma.article_uri
         WHERE ma.market_id=:market
           AND COALESCE(a.publication_date, a.submission_date) >= :since
         GROUP BY 1
    """), {"market": market_id, "since": (
        datetime.now(timezone.utc).date() - timedelta(days=store.HISTORY_DAYS)).isoformat()})}


async def advance(conn, market):
    from app.services import market_assessment as assessment

    if not store.review_enabled(market):
        return False
    market_id = market["id"]
    # A session lock spans the two decisions, while each transaction can end
    # before an external request. A second worker leaves the same job alone.
    acquired = conn.execute(text("SELECT pg_try_advisory_lock(7216683, :market)"),
                            {"market": market_id}).scalar()
    if not acquired:
        return False
    try:
        for _ in range(CONTINUATION_ROUNDS):
            active, remaining, progress = await _advance(conn, market, assessment)
            if active or not remaining or not progress:
                return active
        return False
    finally:
        conn.rollback()
        conn.execute(text("SELECT pg_advisory_unlock(7216683, :market)"),
                     {"market": market_id})
        conn.commit()


async def _advance(conn, market, assessment):
    market_id = market["id"]
    days = store.HISTORY_DAYS
    with store.build_scope():
        payload = assessment.material_developments(conn, market_id, days, market=market)
    developments, wider = payload["developments"], payload["wider"]
    sources = claim.sources_for(conn, market_id, developments, wider)
    by_id, excerpts = collect_citations(developments, wider, sources)
    collection_counts = collection_by_day(conn, market_id)
    citation_answers, reviewed_citations = await decide(conn, market_id,
        [request for _, _, rows in by_id.values() for _, request in rows])
    approved, citation_outcomes = approvals_from_decisions(by_id, excerpts, citation_answers)
    candidate = claim.PublicationPreview(market_id, days, approved, [], [], [])
    initial, initial_wider = claim.checked_cards(conn, candidate, developments, wider, sources)
    pairs = collect_occurrences(initial + initial_wider, by_id)
    repeat_answers, reviewed_pairs = await decide(conn, market_id, [request for _, _, request in pairs])
    repeats, unresolved, occurrence_outcomes = repeat_results(pairs, repeat_answers, by_id, excerpts)
    final = claim.PublicationPreview(market_id, days, approved, repeats, [], [],
                                     unresolved_ids=unresolved)
    ready, ready_wider = claim.checked_cards(conn, final, developments, wider, sources)
    pending = sum(row["verdict"] == "pending" for row in citation_outcomes + occurrence_outcomes)
    # An unanswered run cannot retract previously approved stories or become
    # the first public version. Explicitly insufficient evidence is accounted
    # for in the receipt and remains absent.
    acceptance_passed = (not pending and any(d.get("approved_claim_version")
                                             for d in ready + ready_wider))
    coverage = {"acceptance_passed": acceptance_passed, "accounted_for": not pending,
                "held": final.held, "repeat_decisions": final.duplicates,
                "citations": citation_outcomes, "occurrences": occurrence_outcomes,
                "pending": pending}
    ready.sort(key=assessment.rank_key)
    ready_wider.sort(key=lambda d: (d["source_count"], d.get("date") or ""), reverse=True)
    for n, d in enumerate(ready, 1):
        d["rank"] = n
    identities = persist_identities(conn, market_id, ready + ready_wider, final.duplicates)
    payload = {**payload, "developments": ready, "wider": ready_wider, "total": len(ready),
               "cutoff_day": datetime.now(timezone.utc).date().isoformat(),
               "occurrence_ids": identities, "collection_by_day": collection_counts}
    digest = store.save_generation(conn, market_id, days, payload, coverage,
                                   activate=acceptance_passed)
    conn.commit()
    logger.info("market %s publication generation=%s active=%s cards=%d receipt=%s",
                market_id, digest, acceptance_passed, len(ready)+len(ready_wider),
                dict(Counter(r["verdict"] for r in citation_outcomes+occurrence_outcomes)))
    return acceptance_passed, pending, reviewed_citations + reviewed_pairs
