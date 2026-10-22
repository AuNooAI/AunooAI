"""Reader counting on a public market site

bw_market_page_events holds one row per thing a real reader did on the
public pages: a view, an engaged read, a click on an outside link, and the
read time when they left. The page script only sends a view once the tab is
visible, a real input event has fired and 1.5 seconds of visible time have
passed, so crawlers and scanners that fetch the page do not count.

Nothing identifying is stored: no IP, no user agent, no cookie. ``visit`` is
random per page load. ``reader`` is a hash of the IP and user agent with a
salt that changes every day and is deleted after it, so a reader is counted
once a day and can never be followed from one day to the next.
bw_market_audience_salts holds the current day's salt.

Apply it by name: alembic upgrade mm_039.

Revision ID: mm_039
Revises: mm_038
"""
from alembic import op
import sqlalchemy as sa

revision = 'mm_039'
down_revision = 'mm_038'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'bw_market_page_events',
        sa.Column('id', sa.BigInteger, primary_key=True),
        sa.Column('market_id', sa.Integer, nullable=False),
        sa.Column('visit', sa.String(32), nullable=False),
        sa.Column('reader', sa.String(32), nullable=True),
        sa.Column('kind', sa.String(16), nullable=False),
        sa.Column('page', sa.String(160), nullable=True),
        sa.Column('source', sa.String(80), nullable=True),
        sa.Column('target', sa.String(240), nullable=True),
        sa.Column('dwell_s', sa.Integer, nullable=True),
        sa.Column('scroll_pct', sa.SmallInteger, nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text('NOW()')),
    )
    op.create_index('ix_bw_market_page_events_market_at', 'bw_market_page_events',
                    ['market_id', 'created_at'])
    op.create_index('ix_bw_market_page_events_visit', 'bw_market_page_events', ['visit'])
    op.create_table(
        'bw_market_audience_salts',
        sa.Column('day', sa.Date, primary_key=True),
        sa.Column('salt', sa.String(64), nullable=False),
    )


def downgrade():
    op.drop_table('bw_market_audience_salts')
    op.drop_index('ix_bw_market_page_events_visit', 'bw_market_page_events')
    op.drop_index('ix_bw_market_page_events_market_at', 'bw_market_page_events')
    op.drop_table('bw_market_page_events')
