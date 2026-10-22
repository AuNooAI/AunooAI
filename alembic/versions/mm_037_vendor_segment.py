"""Segment on bw_market_vendor_controls

The analyst's call on what kind of vendor this is within the market, for
example 'ai_mdr' against 'ai_soc' in the AI in the SOC market. The map
colours its dots by it. NULL means the market's default segment. The
market's list of segments, with labels and colours, lives in
bw_markets.config['map_segments'].

Apply it by name: alembic upgrade mm_037.

Revision ID: mm_037
Revises: mm_036
"""
from alembic import op
import sqlalchemy as sa

revision = 'mm_037'
down_revision = 'mm_036'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('bw_market_vendor_controls',
                  sa.Column('segment', sa.String(32), nullable=True))


def downgrade():
    op.drop_column('bw_market_vendor_controls', 'segment')
