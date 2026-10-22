"""Variant on bw_market_vendor_chart

A market that tracks large incumbents freezes two Top 40s a week: the
default one ranks the start-ups only, and 'incumbents' ranks everyone,
incumbents included, from the map's ``with_incumbents`` view. The reader
switches between them on the front page.

Apply it by name: alembic upgrade mm_038.

Revision ID: mm_038
Revises: mm_037
"""
from alembic import op
import sqlalchemy as sa

revision = 'mm_038'
down_revision = 'mm_037'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('bw_market_vendor_chart',
                  sa.Column('variant', sa.String(16), nullable=False,
                            server_default='default'))
    op.drop_constraint('uq_bw_market_vendor_chart', 'bw_market_vendor_chart', type_='unique')
    op.create_unique_constraint('uq_bw_market_vendor_chart', 'bw_market_vendor_chart',
                                ['market_id', 'week_start', 'variant', 'brand_id'])


def downgrade():
    op.execute("DELETE FROM bw_market_vendor_chart WHERE variant <> 'default'")
    op.drop_constraint('uq_bw_market_vendor_chart', 'bw_market_vendor_chart', type_='unique')
    op.create_unique_constraint('uq_bw_market_vendor_chart', 'bw_market_vendor_chart',
                                ['market_id', 'week_start', 'brand_id'])
    op.drop_column('bw_market_vendor_chart', 'variant')
