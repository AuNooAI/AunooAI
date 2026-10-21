"""Company and free-text note on market_trial_requests

The table now also holds advisory and data-access requests from the public
site (surface = 'advisory' or 'data'), which need the company and what the
person wants.

Branched off rt_002 because this database has not applied ev_003..ev_010
(the Wiley pilot chain). Apply it by name: alembic upgrade mm_036.

Revision ID: mm_036
Revises: rt_002_drop_pam_tables
"""
from alembic import op
import sqlalchemy as sa

revision = 'mm_036'
down_revision = 'rt_002_drop_pam_tables'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('market_trial_requests', sa.Column('company', sa.String(200), nullable=True))
    op.add_column('market_trial_requests', sa.Column('note', sa.Text(), nullable=True))


def downgrade():
    op.drop_column('market_trial_requests', 'note')
    op.drop_column('market_trial_requests', 'company')
