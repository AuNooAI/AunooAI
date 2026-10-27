"""Reddit seeding detection: run log and admin dismissals

Spec: docs/SPEC_reddit_seeding_detection.md, section 6.9.

- market_seeding_runs: one row per completed detection run per market, with
  every probable and possible group in ``groups``.
- market_seeding_dismissals: an admin's undo for one group, with a reason.

Exclusions themselves live on bw_market_articles (review_verdict 'excluded',
review_kind 'seeding'), so no other table changes.

Apply it by name: alembic upgrade mm_043.

Revision ID: mm_043
Revises: mm_042
"""
from alembic import op

revision = 'mm_043'
down_revision = 'mm_042'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE IF NOT EXISTS market_seeding_runs (
            id              BIGSERIAL PRIMARY KEY,
            market_id       INTEGER NOT NULL,
            run_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
            window_days     INTEGER NOT NULL,
            posts_scanned   INTEGER NOT NULL DEFAULT 0,
            groups          JSONB NOT NULL DEFAULT '[]'::jsonb,
            excluded_count  INTEGER NOT NULL DEFAULT 0,
            restored_count  INTEGER NOT NULL DEFAULT 0,
            lookups_made    INTEGER NOT NULL DEFAULT 0,
            lookups_left    INTEGER NOT NULL DEFAULT 0,
            wrote           BOOLEAN NOT NULL DEFAULT false,
            diagnostics     JSONB NOT NULL DEFAULT '{}'::jsonb,
            error           TEXT
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_market_seeding_runs_market_run "
               "ON market_seeding_runs (market_id, run_at DESC)")
    op.execute("""
        CREATE TABLE IF NOT EXISTS market_seeding_dismissals (
            id            BIGSERIAL PRIMARY KEY,
            market_id     INTEGER NOT NULL,
            group_key     TEXT NOT NULL,
            post_uris     TEXT[] NOT NULL,
            authors       TEXT[] NOT NULL,
            dismissed_by  TEXT,
            dismissed_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
            reason        TEXT NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 1000)
        )
    """)
    op.execute("CREATE INDEX IF NOT EXISTS ix_market_seeding_dismissals_market_group "
               "ON market_seeding_dismissals (market_id, group_key)")


def downgrade():
    op.execute("DROP TABLE IF EXISTS market_seeding_dismissals")
    op.execute("DROP TABLE IF EXISTS market_seeding_runs")
