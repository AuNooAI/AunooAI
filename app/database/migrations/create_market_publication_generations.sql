CREATE TABLE IF NOT EXISTS bw_market_claim_approvals (
    market_id integer NOT NULL,
    claim_hash text NOT NULL,
    article_uri text NOT NULL,
    source_revision text NOT NULL,
    passages jsonb NOT NULL CHECK (jsonb_typeof(passages) = 'array'),
    checked_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (market_id, claim_hash, article_uri, source_revision)
);

CREATE TABLE IF NOT EXISTS bw_market_repeat_approvals (
    market_id integer NOT NULL,
    left_event text NOT NULL,
    right_event text NOT NULL,
    left_revision text NOT NULL,
    right_revision text NOT NULL,
    CHECK (left_event < right_event),
    PRIMARY KEY (market_id, left_event, right_event, left_revision, right_revision)
);

CREATE TABLE IF NOT EXISTS bw_market_publication_generations (
    market_id integer NOT NULL,
    days integer NOT NULL CHECK (days BETWEEN 1 AND 730),
    digest text NOT NULL,
    payload jsonb NOT NULL,
    coverage jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (market_id, days, digest)
);

CREATE TABLE IF NOT EXISTS bw_market_publication_current (
    market_id integer NOT NULL,
    days integer NOT NULL,
    digest text NOT NULL,
    activated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (market_id, days),
    FOREIGN KEY (market_id, days, digest)
        REFERENCES bw_market_publication_generations(market_id, days, digest)
);

CREATE TABLE IF NOT EXISTS bw_market_publication_decisions (
    market_id integer NOT NULL,
    digest text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('citation', 'occurrence')),
    request jsonb NOT NULL,
    answer jsonb NOT NULL,
    checked_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (market_id, digest)
);

CREATE TABLE IF NOT EXISTS bw_market_publication_attempts (
    market_id integer NOT NULL,
    digest text NOT NULL,
    unanswered integer NOT NULL,
    tried_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (market_id, digest)
);
