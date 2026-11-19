"""Persistent publisher records, read without recomputing claim decisions."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timedelta
import json

from sqlalchemy import text

from app.services.market_claim_publication import CitationApproval, RepeatApproval, version


_building = ContextVar("building_market_publication", default=False)
WINDOWS = (7, 30, 90)
HISTORY_DAYS = 730


def policy_enabled(market):
    return _config(market).get("require_verified_generation") is True


def review_enabled(market):
    return policy_enabled(market) or _config(market).get("build_verified_generation") is True


def _config(market):
    config = market.get("config") or {}
    if isinstance(config, str):
        config = json.loads(config)
    return (config.get("publication") or {}) if isinstance(config, dict) else {}


@contextmanager
def build_scope():
    token = _building.set(True)
    try:
        yield
    finally:
        _building.reset(token)


def building():
    return _building.get()


def read(conn, market, days):
    if _building.get() or not policy_enabled(market):
        return None
    published = current_generation(conn, market["id"], min(days, HISTORY_DAYS))
    if not published:
        # An enabled reader may not silently fall back to the unchecked path.
        return {"days":days,"developments":[],"wider":[],"discussion":[],
                "held_out":[],"actors_unchecked":[],"wider_unchecked":[],
                "total":0,"records_considered":0,"collected_records":0,
                "records_by_class":{},"types":[],
                "publication_status":"awaiting_verified_generation"}
    payload = published["payload"]
    if published["days"] != days:
        payload = restrict_dates(payload, days)
    return {**payload,"publication_status":"verified",
            "publication_digest":published["digest"],
            "publication_activated_at":published["activated_at"].isoformat()}


def current_generation(conn, market_id, days=HISTORY_DAYS):
    return conn.execute(text("""
        SELECT g.payload, g.digest, g.days, p.activated_at
          FROM bw_market_publication_current p
          JOIN bw_market_publication_generations g USING (market_id, days, digest)
         WHERE p.market_id=:market AND p.days IN (:days, :history)
         ORDER BY p.days DESC LIMIT 1
    """), {"market":market_id, "days":days, "history":HISTORY_DAYS}).mappings().first()


def restrict_dates(payload, days):
    cutoff = (date.fromisoformat(payload["cutoff_day"]) - timedelta(days=days)).isoformat()
    result = {**payload,"days":days}
    # A vendor's open-role count is the listings open on the day the set was
    # built. It has no date, so the date cut removed all 16 hiring rows from
    # aisocnews.com's 7, 30 and 90 day pages while the strip above them still
    # said 287 open roles.
    for section in ("developments", "wider"):
        result[section] = [d for d in payload[section]
                           if d.get("event_type") == "significant_hiring"
                           or (d.get("date") or "") >= cutoff]
    result["discussion"] = [row for row in payload.get("discussion", ())
                            if str(row.get("published") or "")[:10] >= cutoff]
    result["held_out"] = [row for row in payload.get("held_out", ())
                          if (row.get("date") or "") >= cutoff]
    result["total"] = len(result["developments"])
    if "collection_by_day" in payload:
        result["collected_records"] = sum(
            count for day, count in payload["collection_by_day"].items() if day >= cutoff)
        result["records_considered"] = result["collected_records"]
    result["types"] = [{**row,"n":sum(d["event_type"] == row["event_type"]
                                      for d in result["developments"])}
                       for row in payload["types"]]
    return result


def save_approvals(conn, market_id, citations, repeats):
    if citations:
        conn.execute(text("""
            INSERT INTO bw_market_claim_approvals
              (market_id,claim_hash,article_uri,source_revision,passages)
            VALUES (:market,:claim,:uri,:revision,CAST(:passages AS jsonb))
            ON CONFLICT DO NOTHING
        """), [{"market":market_id,"claim":a.claim,"uri":a.uri,
                "revision":a.source_revision,"passages":json.dumps(a.passages)}
               for a in citations])
    if repeats:
        rows=[]
        for a in repeats:
            left,right=sorted(((a.left,a.left_revision),(a.right,a.right_revision)))
            if left[0]!=right[0]:
                rows.append({"market":market_id,"left":left[0],"right":right[0],
                             "left_revision":left[1],"right_revision":right[1]})
        if rows:
            conn.execute(text("""
                INSERT INTO bw_market_repeat_approvals
                  (market_id,left_event,right_event,left_revision,right_revision)
                VALUES (:market,:left,:right,:left_revision,:right_revision)
                ON CONFLICT DO NOTHING
            """),rows)


def load_approvals(conn, market_id):
    params={"market":market_id}
    citations=[CitationApproval(a["claim_hash"],a["article_uri"],a["source_revision"],
                                tuple(a["passages"]))
               for a in conn.execute(text("""
                   SELECT claim_hash,article_uri,source_revision,passages
                     FROM bw_market_claim_approvals WHERE market_id=:market
               """),params).mappings()]
    repeats=[RepeatApproval(a["left_event"],a["right_event"],a["left_revision"],a["right_revision"])
             for a in conn.execute(text("""
                 SELECT left_event,right_event,left_revision,right_revision
                   FROM bw_market_repeat_approvals WHERE market_id=:market
             """),params).mappings()]
    return citations,repeats


def _json(value):
    def convert(obj):
        if isinstance(obj, (date, datetime)):
            return obj.isoformat()
        raise TypeError(f"Unexpected publication format: {type(obj).__name__}")
    return json.dumps(value,default=convert,ensure_ascii=False,sort_keys=True)


def save_generation(conn, market_id, days, payload, coverage, *, activate=False):
    """Save and optionally activate one generation in the caller's transaction."""
    if activate and (not coverage.get("acceptance_passed")
                     or coverage.get("unresolved_repeats")
                     or (coverage.get("held") and not coverage.get("accounted_for"))):
        raise ValueError("This generation has not passed publication acceptance")
    body=_json(payload)
    audit=_json(coverage)
    digest=version([body,audit])
    args={"market":market_id,"days":days,"digest":digest,"payload":body,"coverage":audit}
    conn.execute(text("""
        INSERT INTO bw_market_publication_generations(market_id,days,digest,payload,coverage)
        VALUES (:market,:days,:digest,CAST(:payload AS jsonb),CAST(:coverage AS jsonb))
        ON CONFLICT DO NOTHING
    """),args)
    if activate:
        conn.execute(text("""
            INSERT INTO bw_market_publication_current(market_id,days,digest)
            VALUES (:market,:days,:digest)
            ON CONFLICT (market_id,days) DO UPDATE
            SET digest=EXCLUDED.digest,activated_at=now()
            WHERE bw_market_publication_current.digest<>EXCLUDED.digest
        """),args)
    return digest


def stage_scheduled_candidates(conn, market):
    """Replay durable approvals after scheduled review. Drafts never activate."""
    from app.services import market_assessment, market_claim_publication as checker

    if not policy_enabled(market):
        return []
    citations,repeats=load_approvals(conn,market["id"])
    staged=[]
    for days in WINDOWS:
        preview=checker.PublicationPreview(market["id"],days,citations,repeats,[],[])
        with build_scope(), checker.use_preview(preview):
            result=market_assessment.material_developments(conn,market["id"],days,market=market)
        coverage={"acceptance_passed":False,"held":preview.held,
                  "repeat_decisions":preview.duplicates}
        staged.append(save_generation(conn,market["id"],days,result,coverage))
    return staged
