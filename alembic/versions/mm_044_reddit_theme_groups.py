"""Reddit themes: subreddit list and mapped market on keyword groups

Spec: docs/SPEC_reddit_seeding_detection.md, section 6.13.

A theme is a keyword group whose ``subreddits`` lists the subreddits to read
and whose ``theme_market_id`` names the market the seeding detector checks it
with. Both are NULL on every other group.

Apply it by name: alembic upgrade mm_044.

Revision ID: mm_044
Revises: mm_043
"""
from alembic import op

revision = 'mm_044'
down_revision = 'mm_043'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE keyword_groups ADD COLUMN IF NOT EXISTS subreddits JSONB")
    op.execute("ALTER TABLE keyword_groups ADD COLUMN IF NOT EXISTS theme_market_id INTEGER")


def downgrade():
    op.execute("ALTER TABLE keyword_groups DROP COLUMN IF EXISTS theme_market_id")
    op.execute("ALTER TABLE keyword_groups DROP COLUMN IF EXISTS subreddits")
