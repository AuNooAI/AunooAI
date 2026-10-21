"""Merge the Wiley evidence chain with the runtime-tables chain.

Both ev_007_review3_records and rt_002_drop_pam_tables were heads, so
``alembic upgrade head`` refused to run (19 Oct 2026 review 3).

Revision ID: ev_008_merge_heads
Revises: ev_007_review3_records, rt_002_drop_pam_tables
"""
revision = "ev_008_merge_heads"
down_revision = ("ev_007_review3_records", "rt_002_drop_pam_tables")
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
