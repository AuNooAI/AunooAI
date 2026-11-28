"""News tips: what an editor did with one, and the article it became.

A news tip was stored and mailed to the editors, and nothing else. No code
took an accepted link into the article store, so a tip reached the page only
when a collector found the same story, and ``status`` was set by hand: six
tips already on the page sat at 'new' for up to seven weeks (26 Nov 2026).

The News tips tab now accepts or declines a tip. Accepting fetches the link
and stores it as an article; these columns say which article, who decided
and when, and what the read made of it.

Apply it by name: alembic upgrade mm_048.

Revision ID: mm_048
Revises: mm_047
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 'mm_048'
down_revision = 'mm_047'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('market_news_tips', sa.Column('article_uri', sa.String(1000), nullable=True))
    op.add_column('market_news_tips', sa.Column('handled_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('market_news_tips', sa.Column('handled_by', sa.String(120), nullable=True))
    op.add_column('market_news_tips', sa.Column('outcome', postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    for col in ('outcome', 'handled_by', 'handled_at', 'article_uri'):
        op.drop_column('market_news_tips', col)
