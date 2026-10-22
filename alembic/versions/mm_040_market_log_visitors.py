"""Daily visitors of a public market site, read from the nginx log

bw_market_log_visitors holds one row per market and day: the visitors and
page views that scripts/market_log_visitors.py counted in the nginx access
log, with the same test as the weekly visitor note
(scripts/aisocnews_weekly_visitors.py). A visitor is an address and browser
pair on one day that opened a page with an ordinary browser and also viewed
a second page, came from another site, or loaded the site icon. The log is
readable by root only, so a root cron job writes these rows and the app
reads them for the Readers tab.

Apply it by name: alembic upgrade mm_040.

Revision ID: mm_040
Revises: mm_039
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 'mm_040'
down_revision = 'mm_039'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'bw_market_log_visitors',
        sa.Column('market_id', sa.Integer, primary_key=True),
        sa.Column('day', sa.Date, primary_key=True),
        sa.Column('visitors', sa.Integer, nullable=False),
        sa.Column('page_views', sa.Integer, nullable=False),
        sa.Column('sources', postgresql.JSONB, nullable=False, server_default='{}'),
        sa.Column('pages', postgresql.JSONB, nullable=False, server_default='{}'),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text('NOW()')),
    )


def downgrade():
    op.drop_table('bw_market_log_visitors')
