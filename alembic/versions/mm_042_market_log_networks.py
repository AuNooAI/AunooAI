"""Readers tab: regions, automated traffic and work networks per day

New columns on bw_market_log_visitors, written by scripts/market_log_visitors.py
with the lookups in scripts/visitor_networks.py:

- automated: daily visits from cloud or hosting networks, or from China and
  Hong Kong, left out of ``visitors`` and counted here instead.
- automated_by: the same, by reason.
- regions, countries: people (not automated) by region and by country code.
- business: people on a work network ({"gateway": n}) and by device
  ({"desktop": n, "mobile": n}).

From this revision on, visitors, page_views, sources and pages count people
only. Days written before it keep the old count, automated traffic included.

Apply it by name: alembic upgrade mm_042.

Revision ID: mm_042
Revises: mm_041
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 'mm_042'
down_revision = 'mm_041'
branch_labels = None
depends_on = None

_JSON = ('automated_by', 'regions', 'countries', 'business')


def upgrade():
    op.add_column('bw_market_log_visitors', sa.Column(
        'automated', sa.Integer, nullable=False, server_default='0'))
    for col in _JSON:
        op.add_column('bw_market_log_visitors', sa.Column(
            col, postgresql.JSONB, nullable=False, server_default='{}'))


def downgrade():
    for col in reversed(_JSON):
        op.drop_column('bw_market_log_visitors', col)
    op.drop_column('bw_market_log_visitors', 'automated')
