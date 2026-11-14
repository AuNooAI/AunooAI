"""Articles a market turned away at the door.

``bw_market_articles`` is the list of articles in a market. Until 14 Nov 2026
anything that matched a market phrase or named a tracked vendor went into it,
and whether it was about the market was asked later, by some readers, on some
paths. An article collected for another topic was never asked at all: it
carried that other topic's relevance score, and Amazon's Ring home-security
drone sat in the AI SOC market at 0.80 on the phrase "autonomous security".

Now the question is asked when the article is matched
(``app/services/market_admission.py``), before a row is written. An article
the market accepts goes into ``bw_market_articles``. One it turns away is
recorded here, so the next scan does not ask again, and it never reaches the
review, the event extraction or any reader.

Apply it by name: alembic upgrade mm_047.

Revision ID: mm_047
Revises: mm_046
"""

from alembic import op
import sqlalchemy as sa

revision = 'mm_047'
down_revision = 'mm_046'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'bw_market_refusals',
        sa.Column('market_id', sa.Integer,
                  sa.ForeignKey('bw_markets.id', ondelete='CASCADE'), nullable=False),
        sa.Column('article_uri', sa.Text,
                  sa.ForeignKey('articles.uri', ondelete='CASCADE'), nullable=False),
        sa.Column('score', sa.Float, nullable=True),
        sa.Column('threshold', sa.Float, nullable=True),
        sa.Column('engine', sa.String(40), nullable=False),
        sa.Column('model', sa.String(64), nullable=True),
        sa.Column('entered_by', sa.String(24), nullable=True),
        sa.Column('asked_at', sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text('NOW()')),
        sa.PrimaryKeyConstraint('market_id', 'article_uri', name='pk_bw_market_refusals'),
    )
    op.create_index('ix_bw_market_refusals_asked', 'bw_market_refusals',
                    ['market_id', 'asked_at'])


def downgrade() -> None:
    op.drop_index('ix_bw_market_refusals_asked', table_name='bw_market_refusals')
    op.drop_table('bw_market_refusals')
