"""The one hook every collector calls after its own writes have landed.

Collectors keep doing exactly what they do: fetch, store a snapshot or an
article, close a run. This service runs afterwards and turns what landed into
entity records — observations, content links, mentions, accounts.

The ordering rule is the important part. The provider's data is already durable
when this runs, and nothing here is allowed to undo it. If normalization fails,
the snapshot stays, is marked ``failed``, and the run closes ``partial`` so it
can be retried without paying the provider again. A processing bug must never
cost collected data, because the collection is the expensive half.

No model is called inside a transaction that holds provider data either.
Finding a mention is cheap and deterministic and happens here; judging it costs
money and latency and happens later, off the ingest path.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import text

from app.services import (
    entity_content, entity_identity, entity_projection, entity_resolution,
)
from app.services.entity_observations import (
    NormalizationError, normalize_snapshot as _normalize_snapshot,
)
from app.services.social_sources import classify_source

logger = logging.getLogger(__name__)

# Relationship for each channel when the entity is the one that published it.
_OWNED_CHANNELS = {'owned_web', 'owned_social'}


def normalize_snapshot(conn, snapshot_id: int) -> Dict[str, Any]:
    """Normalize one snapshot into observations. Never raises for bad data."""
    try:
        return _normalize_snapshot(conn, snapshot_id)
    except NormalizationError as exc:
        logger.warning('snapshot_id=%s normalization refused: %s',
                       snapshot_id, exc)
        return {'snapshot_id': snapshot_id, 'status': 'failed',
                'reason': str(exc), 'written': 0, 'fields': []}


def link_content(conn, article_uri: str,
                 candidates: Optional[List[Dict[str, Any]]] = None,
                 context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Relate one article to every entity it belongs to.

    ``candidates`` may be supplied by a caller that already knows — the
    LinkedIn collector requested a specific company's page, so it does not need
    to guess. When it is omitted, the entity is worked out from the article's
    own attribution and from the entity query terms found in its text.
    """
    context = context or {}
    article = conn.execute(text("""
        SELECT uri, title, summary, news_source, bias_source, social_meta,
               topic
          FROM articles WHERE uri = :u
    """), {'u': article_uri}).mappings().first()
    if not article:
        return {'article_uri': article_uri, 'links': 0, 'mentions': 0,
                'status': 'missing'}

    platform, article_channel = classify_source(article['news_source'],
                                                article['bias_source'])
    channel = article_channel
    result = {'article_uri': article_uri, 'platform': platform,
              'channel': channel, 'links': 0, 'mentions': 0,
              'brands': [], 'status': 'ok'}

    account_id = _account_for(conn, article, platform)

    if candidates is None:
        candidates = _discover_candidates(conn, article, channel)
        # The posting account, when verified as a company's own, is the
        # strongest evidence of all, and the routes above never consult it.
        # A company's own post often names it only in a hashtag
        # (#TricentisTransform) or not at all ("our new whitepaper"), so on
        # 6 Oct 2026 95 own-account posts across four sites were linked to
        # nobody.
        owner = (entity_identity.account_owner(conn, account_id)
                 if account_id else None)
        if owner and all(int(c['brand_id']) != owner for c in candidates):
            candidates = [{'brand_id': owner, 'attribution_method': 'handle',
                           'mention_type': 'explicit_name'}] + list(candidates)

    # Social lanes are gated separately from the rest of the layer, because
    # they are the expensive half: term matching over public posts feeds a
    # model-scored evaluation queue. Off means public posts are not turned
    # into mentions at all; owned and earned content is unaffected.
    from app.services import entity_flags

    if (channel in ('public_social', 'community')
            and not entity_flags.social_enabled()):
        result['status'] = 'skipped: social lanes disabled'
        return result

    host = _host_of(article_uri)
    for candidate in candidates:
        brand_id = int(candidate['brand_id'])
        # The channel is decided per entity, not per article. classify_source
        # reads only the source name and bias_source, and a vendor's own blog
        # carries neither, so it came through as earned_news: 148 links across
        # 14 vendors were companies writing about themselves counted as outside
        # coverage, and Prophet Security's page showed 51 "external mentions"
        # of which 51 were its own blog. A page on the entity's own domain is
        # owned_web for that entity — and still earned coverage for any other
        # vendor it names, which is why this sits inside the loop.
        channel, owned = _channel_for(conn, brand_id, host, article_channel,
                                      account_id)
        relationship = candidate.get('relationship') or (
            'owned' if owned else 'mentions')
        link_id = entity_content.link_content(
            conn, brand_id=brand_id, article_uri=article_uri,
            relationship=relationship, channel=channel, platform=platform,
            social_account_id=account_id,
            attribution_method=candidate.get('attribution_method', 'query_term'),
            confidence=candidate.get('confidence'),
            collection_run_id=context.get('collection_run_id'),
            metadata={'matched_term': candidate.get('term')})
        result['links'] += 1
        result['brands'].append(brand_id)

        # An owned post proves the company said something. It is a claim, it is
        # fully relevant to them, and it is not somebody else's opinion of
        # them, so it is scored here rather than queued for a model.
        #
        # Unless it is not the company speaking. A reshare is the company
        # amplifying somebody else, and a person's post is not the company's
        # at all — calling either an owned claim puts words in a vendor's
        # mouth, at relevance 1.0. Both stay linked and visible; they are
        # simply not claims.
        if owned and not _is_company_speaking(article):
            entity_content.record_mention(
                conn, brand_id=brand_id, article_uri=article_uri,
                mention_type='explicit_name', channel=channel,
                platform=platform, content_link_id=link_id,
                matched_term=candidate.get('term'),
                relevance=1.0, sentiment=None, stance='not_applicable',
                status='accepted', evaluation_method='attribution',
                metadata={'reason': 'reshare or non-company account'})
            result['mentions'] += 1
            continue

        if owned:
            mention_id = entity_content.record_mention(
                conn, brand_id=brand_id, article_uri=article_uri,
                mention_type='owned_attribution', channel=channel,
                platform=platform, content_link_id=link_id,
                matched_term=candidate.get('term'),
                matched_query_term_id=candidate.get('query_term_id'),
                relevance=1.0, sentiment=None, stance='owned_claim',
                status='accepted', evaluation_method='attribution')
        else:
            mention_id = entity_content.record_mention(
                conn, brand_id=brand_id, article_uri=article_uri,
                mention_type=candidate.get('mention_type', 'explicit_name'),
                channel=channel, platform=platform, content_link_id=link_id,
                excerpt=candidate.get('excerpt'),
                matched_term=candidate.get('term'),
                matched_query_term_id=candidate.get('query_term_id'),
                status='pending')
        if mention_id:
            result['mentions'] += 1
    return result


def _host_of(uri: str) -> str:
    from urllib.parse import urlparse

    try:
        host = (urlparse(uri or '').hostname or '').lower()
    except ValueError:
        return ''
    return host[4:] if host.startswith('www.') else host


def _own_domain(conn, brand_id: int, host: str) -> bool:
    """Whether ``host`` is one of this entity's registered domains, or one of
    the sites it also publishes on (``bw_brands.config.own_domains``).

    The second list exists because a domain identifier belongs to exactly one
    entity, and a group's site speaks for every brand in it: on dalet, Fonn
    Group's press pages are Mimir's and Saga's own voice too."""
    if not host:
        return False
    rows = conn.execute(text("""
        SELECT lower(normalized_value) FROM bw_vendor_identifiers
         WHERE brand_id = :b AND kind = 'domain' AND valid_to IS NULL
        UNION
        SELECT lower(d) FROM bw_brands b,
               jsonb_array_elements_text(
                   CASE WHEN jsonb_typeof(b.config->'own_domains') = 'array'
                        THEN b.config->'own_domains' ELSE '[]'::jsonb END) d
         WHERE b.id = :b
    """), {'b': brand_id}).fetchall()
    for (domain,) in rows:
        d = (domain or '').strip().lstrip('.')
        if d.startswith('www.'):
            d = d[4:]
        if d and (host == d or host.endswith('.' + d)):
            return True
    return False


def _domain_has_other_owner(conn, brand_id: int, host: str) -> bool:
    """Whether ``host`` is a registered domain of some entity other than this one."""
    if not host:
        return False
    rows = conn.execute(text("""
        SELECT lower(normalized_value) FROM bw_vendor_identifiers
         WHERE brand_id <> :b AND kind = 'domain' AND valid_to IS NULL
    """), {'b': brand_id}).fetchall()
    for (domain,) in rows:
        d = (domain or '').strip().lstrip('.')
        if d.startswith('www.'):
            d = d[4:]
        if d and (host == d or host.endswith('.' + d)):
            return True
    return False


def _channel_for(conn, brand_id: int, host: str, article_channel: str,
                 account_id: Optional[int] = None):
    """``(channel, owned)`` for one entity's link to one article.

    The article-level channel stands unless the page is on the entity's own
    domain, in which case it is the entity's own web content whatever the
    source name says, or the post came from an account verified as the
    entity's own, in which case it is the entity's own social content.
    """
    if _own_domain(conn, brand_id, host):
        return 'owned_web', True
    # A page marked owned (bias_source "owned:<domain>") is owned by the
    # company whose domain it is on, not by every company it names. Taking the
    # article's channel as it stood filed 21 Frame.io blog posts about Avid as
    # Avid's own web on dalet (26 Oct 2026). Another tracked company's site
    # writing about this one is coverage of it.
    if article_channel == 'owned_web' and _domain_has_other_owner(conn, brand_id, host):
        return 'earned_news', False
    if article_channel in _OWNED_CHANNELS:
        return article_channel, True
    # The domain check alone let a company's own Instagram through as public
    # opinion: on oviva, @oviva_uk and @oviva_de were all 7 Instagram posts
    # in 30 days, and they set the network's net sentiment to +86.
    if (account_id and article_channel in ('public_social', 'community')
            and entity_identity.account_owner(conn, account_id) == brand_id):
        return 'owned_social', True
    return article_channel, False


def reattribute_owned_account(conn, brand_id: int,
                              social_account_id: int) -> int:
    """Move posts already ingested from a newly verified own account into the
    owned lane, as ``link_content`` would have filed them had the account been
    known at the time, and link the account's posts that were never linked to
    the company. Returns the number of mentions moved or created.

    Updated in place rather than deleted and re-ingested, because mentions
    carry event and narrative evidence that a delete would cascade away.
    """
    if entity_identity.account_owner(conn, social_account_id) != brand_id:
        return 0
    rows = conn.execute(text("""
        SELECT m.id AS mention_id, l.id AS link_id,
               l.metadata->>'matched_term' AS term,
               a.social_meta
          FROM bw_entity_content_links l
          JOIN bw_entity_mentions m ON m.content_link_id = l.id
          JOIN articles a ON a.uri = l.article_uri
         WHERE l.brand_id = :b AND l.social_account_id = :acct
           AND m.channel IN ('public_social', 'community')
    """), {'b': brand_id, 'acct': social_account_id}).mappings().all()
    moved = 0
    for row in rows:
        stance = 'owned_claim' if _is_company_speaking(row) else 'not_applicable'
        mention_type = ('owned_attribution' if stance == 'owned_claim'
                        else 'explicit_name')
        conn.execute(text("""
            UPDATE bw_entity_content_links
               SET channel = 'owned_social', relationship = 'owned'
             WHERE id = :id
               AND NOT EXISTS (
                   SELECT 1 FROM bw_entity_content_links o
                    WHERE o.brand_id = bw_entity_content_links.brand_id
                      AND o.article_uri = bw_entity_content_links.article_uri
                      AND o.relationship = 'owned'
                      AND o.channel = 'owned_social')
        """), {'id': row['link_id']})
        res = conn.execute(text("""
            UPDATE bw_entity_mentions
               SET channel = 'owned_social', mention_type = :mt,
                   stance = :stance, relevance = 1.0, status = 'accepted',
                   evaluation_method = 'attribution', dedupe_hash = :hash
             WHERE id = :id
               AND NOT EXISTS (
                   SELECT 1 FROM bw_entity_mentions o
                    WHERE o.brand_id = bw_entity_mentions.brand_id
                      AND o.article_uri = bw_entity_mentions.article_uri
                      AND o.dedupe_hash = :hash)
        """), {'id': row['mention_id'], 'mt': mention_type, 'stance': stance,
               'hash': entity_content.dedupe_hash_for(
                   mention_type=mention_type, matched_term=row['term'],
                   channel='owned_social')})
        if res.rowcount == 0:
            # A post matched by two terms has two mentions, and the first one
            # moved already holds the owned hash. The second still has to
            # leave the public lane: the feed shows one row per post and
            # prefers an explicit-name mention, so on panaya four vendor posts
            # stayed outside coverage. Its type and hash are kept, which the
            # unique key allows.
            res = conn.execute(text("""
                UPDATE bw_entity_mentions
                   SET channel = 'owned_social', stance = :stance,
                       relevance = 1.0, status = 'accepted',
                       evaluation_method = 'attribution'
                 WHERE id = :id
            """), {'id': row['mention_id'], 'stance': stance})
        moved += res.rowcount

    # Posts from the account that were never linked to the company at all,
    # because they name it only in a hashtag or not at all. link_content
    # now finds the owner from the account itself.
    account = conn.execute(text("""
        SELECT platform, handle_canonical FROM social_accounts WHERE id = :a
    """), {'a': social_account_id}).mappings().first()
    if account:
        unlinked = conn.execute(text("""
            SELECT a.uri FROM articles a
             WHERE jsonb_typeof(a.social_meta) = 'object'
               AND lower(ltrim(a.social_meta->>'author', '@')) = :h
               AND coalesce(a.social_meta->>'platform',
                            CASE WHEN lower(a.news_source) LIKE 'xpoz:%'
                                 THEN split_part(lower(a.news_source), ':', 2)
                            END) = :p
               AND NOT EXISTS (SELECT 1 FROM bw_entity_content_links l
                                WHERE l.article_uri = a.uri
                                  AND l.brand_id = :b)
        """), {'h': account['handle_canonical'], 'p': account['platform'],
               'b': brand_id}).fetchall()
        for (uri,) in unlinked:
            moved += link_content(conn, uri)['mentions']
    return moved


# Where a ``social_account`` identifier came from, and what that is worth as
# proof the account is the vendor's own. A person typing it in, or copying it
# from the vendor's site, is a person saying so. A Top Voices profile read
# (``how='profile'``) is the model reading the account's bio as the vendor's
# own account with the vendor's name in the handle or display name; the five
# such reads on panaya were all right when checked by hand, so it verifies. A
# handle that merely starts with the vendor's name (``how='name'``) is the
# guess the identity rules forbid confirming — panaya0_0 starts with
# "panaya" and is a Japanese parent — so it is only proposed.
_PERSON_SOURCES = frozenset({'manual', 'analyst', 'market_add_vendor'})


def register_identifier_account(conn, brand_id: int,
                                normalized_value: str,
                                provenance: Optional[Dict[str, Any]] = None,
                                external_id: Optional[str] = None
                                ) -> Dict[str, Any]:
    """Map a vendor's recorded ``platform:handle`` to the account it names.

    The handle on the vendor profile (``bw_vendor_identifiers``) and the
    mapping the social feed reads (``bw_entity_social_identities``) were never
    connected, so on panaya five recorded vendor accounts went on counting as
    outside coverage of their own companies. Idempotent; once the mapping is
    verified, posts already collected from the account move to the owned lane.
    """
    provenance = provenance or {}
    platform, _, handle = (normalized_value or '').partition(':')
    if not platform or not handle:
        return {'status': 'skipped', 'reason': 'not platform:handle'}

    account = entity_identity.upsert_account(
        conn, platform=platform, handle=handle, platform_user_id=external_id)
    source = provenance.get('source')
    how = provenance.get('how')
    if platform == 'bluesky' and _own_domain(conn, brand_id, handle):
        method, verify = 'linked_from_domain', False   # verifies itself
    elif source in _PERSON_SOURCES:
        method, verify = 'manual', False
    elif source == 'top_voices' and how == 'profile':
        method, verify = 'content_inference', True
    else:
        method, verify = 'content_inference', False

    outcome = entity_identity.propose_identity(
        conn, brand_id=brand_id, social_account_id=account['account_id'],
        relationship='owned_company', verification_method=method,
        provenance={'identifier': normalized_value, **provenance},
        actor=f"identifier:{source or 'unknown'}")
    if verify and outcome.get('status') == 'proposed':
        conn.execute(text("""
            UPDATE bw_entity_social_identities
               SET status = 'verified', verified_by = 'top_voices profile read',
                   verified_at = NOW(), updated_at = NOW()
             WHERE id = :id
        """), {'id': outcome['identity_id']})
        outcome['status'] = 'verified'
    moved = reattribute_owned_account(conn, brand_id, account['account_id'])
    return {**outcome, 'method': method, 'mentions_moved_to_owned': moved}


def sync_identifier_accounts(conn) -> Dict[str, int]:
    """``register_identifier_account`` for every live social identifier."""
    rows = conn.execute(text("""
        SELECT brand_id, normalized_value, provenance, external_id
          FROM bw_vendor_identifiers
         WHERE kind = 'social_account' AND valid_to IS NULL
    """)).mappings().all()
    counts: Dict[str, int] = {}
    for r in rows:
        prov = r['provenance'] if isinstance(r['provenance'], dict) else {}
        out = register_identifier_account(
            conn, int(r['brand_id']), r['normalized_value'], prov,
            r['external_id'])
        key = out.get('status') or 'unchanged'
        counts[key] = counts.get(key, 0) + 1
        counts['mentions_moved_to_owned'] = (
            counts.get('mentions_moved_to_owned', 0)
            + out.get('mentions_moved_to_owned', 0))
    return counts


def _is_company_speaking(article) -> bool:
    """Whether an owned-channel post is really the company's own words.

    ``social_meta`` carries ``account_type`` and ``is_repost`` from the
    provider. A record with neither — everything collected before those fields
    were retained — is treated as the company speaking, which is what it was
    treated as before and keeps the historical corpus stable.
    """
    meta = article['social_meta'] if 'social_meta' in article.keys() else None
    if not isinstance(meta, dict):
        return True
    if meta.get('is_repost'):
        return False
    account_type = meta.get('account_type')
    if account_type and str(account_type).lower() not in ('organization',
                                                          'company'):
        return False
    return True


def _account_for(conn, article, platform: Optional[str]) -> Optional[int]:
    """The posting account, when the row carries one.

    ``social_meta`` is a JSON scalar null on most Bluesky rows in this tenant,
    so the type is checked rather than assumed.
    """
    meta = article['social_meta']
    if not isinstance(meta, dict) or not platform:
        return None
    handle = meta.get('author') or meta.get('username')
    if not handle:
        return None
    account = entity_identity.upsert_account(
        conn, platform=meta.get('platform') or platform, handle=str(handle),
        platform_user_id=meta.get('author_id') or meta.get('did'))
    return account['account_id']


def _discover_candidates(conn, article, channel: str) -> List[Dict[str, Any]]:
    """Work out which entities an article is about.

    Three routes, most trustworthy first: an existing Brand Watcher
    attribution, the keyword monitor's own match records, and finally the
    entity's safe query terms found in the text.
    """
    attributed = conn.execute(text("""
        SELECT DISTINCT brand_id FROM bw_article_categories WHERE article_uri = :u
    """), {'u': article['uri']}).fetchall()
    if attributed:
        return [{'brand_id': int(r[0]), 'attribution_method': 'classifier',
                 'mention_type': 'explicit_name'} for r in attributed]

    by_keyword = entity_content.candidates_from_keywords(conn, article['uri'])
    if by_keyword:
        return [{'brand_id': c['brand_id'], 'query_term_id': c['query_term_id'],
                 'term': c['term'], 'attribution_method': 'keyword',
                 'mention_type': _mention_type(c['term_kind'])}
                for c in by_keyword]

    blob = ' '.join(filter(None, [article['title'], article['summary']]))
    if not blob:
        return []
    terms = entity_content.safe_terms_for(
        conn, _enabled_social_brands(conn) if channel in
        ('public_social', 'community') else _all_brands(conn))
    if channel in ('public_social', 'community'):
        # Listed first so the collecting brand wins candidates_from_terms'
        # one-match-per-brand rule with its own name.
        terms = _collecting_brand_terms(conn, article.get('topic')) + terms
    return [{'brand_id': c['brand_id'], 'query_term_id': c['query_term_id'],
             'term': c['term'], 'excerpt': c['excerpt'],
             'attribution_method': 'query_term',
             'mention_type': _mention_type(c['term_kind'])}
            for c in entity_content.candidates_from_terms(blob, terms)]


def _collecting_brand_terms(conn, topic: Optional[str]) -> List[Dict[str, Any]]:
    """Every enabled term of the brand whose own social group found this post.

    A post under "Brand Monitoring Voy" came back from a search for Voy, so
    the topic is the qualification a short or ordinary-word name otherwise
    lacks. Safe terms alone never include "Voy" (three letters), so on oviva
    on 1 Oct 2026 the 132 posts Voy's new social group collected, customers
    on its Mounjaro programme among them, produced no mentions at all. The
    same held for brands outside any market (Zanadio, HelloBetter), which
    _enabled_social_brands never returns.
    """
    prefix = 'Brand Monitoring '
    if not topic or not topic.startswith(prefix):
        return []
    rows = conn.execute(text("""
        SELECT t.id, t.brand_id, t.term, t.normalized_term, t.term_kind
          FROM bw_entity_query_terms t
          JOIN bw_brands b ON b.id = t.brand_id
         WHERE b.display_name = :name AND b.enabled AND t.enabled
         ORDER BY length(t.normalized_term) DESC
    """), {'name': topic[len(prefix):]}).mappings().all()
    return [dict(r) for r in rows]


def _mention_type(term_kind: str) -> str:
    return {'name': 'explicit_name', 'alias': 'alias', 'former_name': 'alias',
            'product': 'product', 'person': 'person',
            'handle': 'handle'}.get(term_kind, 'explicit_name')


def _enabled_social_brands(conn) -> List[int]:
    """Only entities an operator has switched social collection on for."""
    rows = conn.execute(text("""
        SELECT DISTINCT brand_id FROM bw_market_brands
         WHERE social_collection_enabled AND role <> 'excluded'
    """)).fetchall()
    return [int(r[0]) for r in rows]


def _all_brands(conn) -> List[int]:
    rows = conn.execute(text("""
        SELECT DISTINCT brand_id FROM bw_market_brands WHERE role <> 'excluded'
    """)).fetchall()
    return [int(r[0]) for r in rows]


def _advance_requested_policies(conn, run_id: int, status: str) -> None:
    """Move the claimed vendors on, or back them off, by the run's outcome.

    Its own savepoint: this is bookkeeping, and a fault in it must not abort
    the transaction holding the provider rows.
    """
    from app.services import entity_scheduler as sch

    point = conn.begin_nested()
    try:
        row = conn.execute(text("""
            SELECT source, requested_brand_ids, metrics FROM bw_collection_runs
             WHERE id = :r
        """), {'r': run_id}).mappings().first()
        if not row or not row['requested_brand_ids']:
            point.rollback()
            return
        ids = [int(b) for b in row['requested_brand_ids']]
        if status in ('succeeded', 'partial'):
            metrics = row.get('metrics') or {}
            failed = set(metrics.get('provider_error_brand_ids') or []) if isinstance(metrics, dict) else set()
            if row['source'] == 'ats_jobs' and isinstance(metrics, dict):
                # ATS already records unreadable boards and backs them off.
                # Closing the mixed run must not overwrite that with success.
                failed.update(metrics.get('uncovered_brand_ids') or [])
            failed_ids = [b for b in ids if b in failed]
            successful_ids = [b for b in ids if b not in failed]
            if successful_ids:
                sch.record_success(conn, row['source'], successful_ids)
            if failed_ids:
                sch.record_failure(conn, row['source'], failed_ids,
                                   error='provider returned an error for this vendor')
        else:
            sch.record_failure(conn, row['source'], ids,
                               error=f'run closed {status}')
        point.commit()
    except Exception:                                       # noqa: BLE001
        point.rollback()
        logger.warning('could not advance vendor policies for run_id=%s', run_id)


def process_pending(conn, run_id: Optional[int] = None,
                    snapshot_limit: int = 200,
                    article_limit: int = 200) -> Dict[str, Any]:
    """Process whatever collection has left waiting, and nothing else.

    This is the hook every collector reaches through ``close_run``. It works
    off durable backlog markers rather than off what a particular run happened
    to write, which is what makes it self-healing: a snapshot stranded by a
    crash, a deploy, or a normalizer bug is still ``pending`` afterwards and
    the next run of any source picks it up. Keying the work to one run id
    would strand exactly the rows that most need retrying.

    Both halves are bounded. Closing a collection run must stay a fast ledger
    write, so a large backlog drains over several runs instead of turning one
    run's completion into an unbounded job.
    """
    summary = {'run_id': run_id, 'snapshots': 0, 'normalized': 0,
               'observations': 0, 'failed': 0, 'retried': 0, 'articles': 0,
               'links': 0, 'mentions': 0, 'resolved_brands': 0}
    touched: set = set()

    # 'failed' as well as 'pending'. The normalizer marks a payload it could
    # not map as failed, and selecting only pending meant those rows were
    # never looked at again — the comment claimed they were retried and they
    # were not. A malformed snapshot usually stays malformed, so the count is
    # reported on the run rather than being retried silently forever.
    pending = conn.execute(text("""
        SELECT id, brand_id, normalization_status FROM bw_vendor_snapshots
         WHERE normalization_status IN ('pending', 'failed')
         ORDER BY (normalization_status = 'failed'), id
         LIMIT :lim
    """), {'lim': snapshot_limit}).mappings().all()

    for row in pending:
        summary['snapshots'] += 1
        if row['normalization_status'] == 'failed':
            summary['retried'] += 1
        outcome = normalize_snapshot(conn, int(row['id']))
        if outcome['status'] == 'failed':
            summary['failed'] += 1
            continue
        if outcome['status'] in ('normalized', 'partial'):
            summary['normalized'] += 1
            summary['observations'] += outcome.get('written', 0)
            if row['brand_id']:
                touched.add(int(row['brand_id']))

    # Articles with no entity relationship yet, from **both** places they
    # land. Brand Watcher attributes articles into bw_article_categories;
    # the market keyword group and the vendor RSS feeds land theirs in
    # bw_market_articles and are never attributed to a company at all.
    # Reading only the first meant the entire market news corpus — over a
    # thousand articles, growing by a hundred a day — never became a content
    # link, so a vendor's page showed firmographics and no coverage.
    # An article we have already examined is skipped even when it matched
    # nothing. Asking only for articles with no content link meant the ones
    # that name no vendor — most of a news corpus — were re-scanned on every
    # run and the backlog never drained: 2,400 examinations produced twelve
    # links, the same few hundred articles going round.
    unlinked = conn.execute(text("""
        SELECT article_uri FROM (
            SELECT DISTINCT c.article_uri FROM bw_article_categories c
            UNION
            SELECT DISTINCT m.article_uri FROM bw_market_articles m
            UNION
            -- The third place: public posts the keyword monitor collects for
            -- a "<vendor> - Social" or market social group. They land in
            -- articles under the group's topic and in neither table above,
            -- so a vendor with social monitoring switched on had posts and
            -- no mentions, and the Social tab (which reads mentions) was
            -- empty for it.
            SELECT DISTINCT a.uri FROM articles a
             WHERE (a.topic LIKE 'Brand Monitoring %'
                    OR a.topic LIKE 'Market Monitoring %')
               AND (LOWER(a.news_source) LIKE 'xpoz:%'
                    OR LOWER(a.news_source) LIKE 'bsky%'
                    OR LOWER(a.news_source) IN ('bluesky', 'reddit')
                    OR LOWER(a.news_source) LIKE 'reddit%'
                    OR LOWER(a.news_source) LIKE 'www.reddit%')
        ) candidates
         WHERE NOT EXISTS (SELECT 1 FROM bw_entity_content_links l
                            WHERE l.article_uri = candidates.article_uri)
           AND NOT EXISTS (SELECT 1 FROM bw_entity_link_attempts a
                            WHERE a.article_uri = candidates.article_uri
                              AND a.matcher_version = :matcher)
         ORDER BY article_uri
         LIMIT :lim
    """), {'lim': article_limit,
           'matcher': entity_content.MATCHER_VERSION}).fetchall()

    for (article_uri,) in unlinked:
        summary['articles'] += 1
        outcome = link_content(conn, article_uri,
                               context={'collection_run_id': run_id})
        summary['links'] += outcome['links']
        summary['mentions'] += outcome['mentions']
        # Record the examination, matched or not. Keyed by matcher version so
        # widening the query terms re-examines the corpus deliberately rather
        # than the backlog being sealed forever.
        conn.execute(text("""
            INSERT INTO bw_entity_link_attempts
                (article_uri, matcher_version, links_found)
            VALUES (:u, :matcher, :found)
            ON CONFLICT (article_uri, matcher_version) DO UPDATE
               SET examined_at = NOW(), links_found = EXCLUDED.links_found
        """), {'u': article_uri, 'matcher': entity_content.MATCHER_VERSION,
               'found': outcome['links']})

    for brand_id in sorted(touched):
        entity_resolution.resolve_entity(conn, brand_id, trigger='ingest')
        entity_projection.project_entity(conn, brand_id)
        entity_projection.project_all_memberships(conn, brand_id)
        summary['resolved_brands'] += 1
    return summary


def on_run_closed(conn, run_id: int, status: str) -> Optional[Dict[str, Any]]:
    """Called by ``market_collect.close_run`` once the ledger row is written.

    Returns None when the entity layer is switched off, so the master flag
    genuinely stops new processing rather than only changing what is read.

    Never raises. The provider data is already durable at this point and a
    fault in processing must not fail the run that collected it — the backlog
    markers mean anything skipped here is retried on the next close.
    """
    from app.services import entity_flags

    # Advance the vendor policies this run asked the provider for, whatever
    # the entity layer is doing. A batch that succeeded with zero records
    # still means those vendors were processed; leaving them due would put the
    # same batch up again on the next pass forever. This is scheduling state,
    # not entity state, so it is not behind the entity flag.
    _advance_requested_policies(conn, run_id, status)

    if not entity_flags.enabled():
        return None
    if status not in ('succeeded', 'partial'):
        # A failed run wrote nothing worth processing. Its snapshots, if any,
        # stay pending and are picked up by the next successful close.
        return None
    # A SAVEPOINT, not just a try/except. Most callers ingest records, call
    # close_run(), and commit afterwards. A *database* error inside this hook
    # aborts the whole transaction, and catching the Python exception does not
    # un-abort it — the caller's commit then fails and PostgreSQL rolls back
    # the provider rows that were supposed to be durable. Rolling back to the
    # savepoint discards only this hook's work and leaves the transaction
    # usable, which is the difference between losing a processing pass and
    # losing the collection that paid for it.
    savepoint = conn.begin_nested()
    try:
        result = process_pending(conn, run_id=run_id)
        savepoint.commit()
    except Exception:                                       # noqa: BLE001
        savepoint.rollback()
        logger.exception('entity post-ingest failed run_id=%s; the provider '
                         'rows are intact and the work stays queued', run_id)
        return None

    # Say so on the run. A run that normalized nothing because every payload
    # was malformed is not a clean success, and the ledger is where an
    # operator looks.
    #
    # Its own savepoint, for the same reason the processing has one. This is a
    # database statement like any other: if it fails, the transaction aborts,
    # and catching the Python exception without rolling back to a savepoint
    # leaves the caller's commit to fail and take the provider rows with it.
    # Protecting the expensive work and then leaving the cheap bookkeeping
    # unprotected would have reintroduced the same defect one statement later.
    metrics_point = conn.begin_nested()
    try:
        status_now = 'partial' if result.get('failed') else None
        conn.execute(text("""
            UPDATE bw_collection_runs
               SET metrics = metrics || CAST(:metrics AS JSONB),
                   status = COALESCE(:status, status)
             WHERE id = :id
        """), {'metrics': _json({'entity': result}), 'status': status_now,
               'id': run_id})
        metrics_point.commit()
    except Exception:                                       # noqa: BLE001
        metrics_point.rollback()
        logger.warning('could not record entity metrics on run_id=%s; the '
                       'processing itself stands', run_id)
    return result


def process_ingest_batch(conn, run_id: Optional[int] = None,
                         snapshot_ids: Optional[Iterable[int]] = None,
                         article_uris: Optional[Iterable[str]] = None,
                         ) -> Dict[str, Any]:
    """Everything that happens after one collection run's writes have landed.

    Returns counts the run ledger can store, including how much failed, so an
    operator can tell "nothing changed" from "nothing ran".
    """
    summary = {'run_id': run_id, 'snapshots': 0, 'normalized': 0,
               'observations': 0, 'failed': 0, 'retried': 0, 'articles': 0,
               'links': 0, 'mentions': 0, 'resolved_brands': 0}
    touched: set = set()

    for snapshot_id in (snapshot_ids or []):
        summary['snapshots'] += 1
        outcome = normalize_snapshot(conn, snapshot_id)
        if outcome['status'] == 'failed':
            summary['failed'] += 1
            continue
        if outcome['status'] in ('normalized', 'partial'):
            summary['normalized'] += 1
            summary['observations'] += outcome.get('written', 0)
            if outcome.get('brand_id'):
                touched.add(int(outcome['brand_id']))

    for article_uri in (article_uris or []):
        summary['articles'] += 1
        outcome = link_content(conn, article_uri,
                               context={'collection_run_id': run_id})
        summary['links'] += outcome['links']
        summary['mentions'] += outcome['mentions']

    # Resolution last, once per entity, rather than once per observation.
    for brand_id in sorted(touched):
        entity_resolution.resolve_entity(conn, brand_id, trigger='ingest')
        summary['resolved_brands'] += 1

    if run_id is not None:
        conn.execute(text("""
            UPDATE bw_collection_runs
               SET records_evaluated = records_evaluated + :evaluated,
                   metrics = metrics || CAST(:metrics AS JSONB)
             WHERE id = :id
        """), {'evaluated': summary['links'] + summary['normalized'],
               'metrics': _json(summary), 'id': run_id})
    return summary


def _json(value: Dict[str, Any]) -> str:
    import json
    return json.dumps(value, default=str)
