"""Extraction checkpoints: every extractor batch that came back is stored
under its run, so a failure later in the pass (19 Oct 2026: one Jev timeout
in the write phase, after 1,121 batches had been read) never throws the
read away. A resume under the same run id reuses the stored batches.

Revision ID: ev_010_extraction_checkpoints
Revises: ev_009_capture_methods
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "ev_010_extraction_checkpoints"
down_revision = "ev_009_capture_methods"
branch_labels = None
depends_on = None

_JSONB = postgresql.JSONB(astext_type=sa.Text())
_NOW = sa.text("NOW()")


def upgrade():
    op.create_table(
        "wiley_extraction_batches",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("cadence", sa.Text(), nullable=False),
        sa.Column("period_label", sa.Text(), nullable=False),
        sa.Column("topic", sa.Text(), nullable=False),
        # sha256 of the batch's article URIs, their capture text hashes and
        # the scenario briefs: a different input is a different batch.
        sa.Column("batch_key", sa.Text(), nullable=False),
        sa.Column("uris", _JSONB, nullable=False),
        # [{"uris": [...], "events": [...]}] per leaf (a split batch has several).
        sa.Column("leaves", _JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_NOW),
        sa.UniqueConstraint("run_id", "topic", "batch_key", name="uq_wiley_extraction_batches"),
    )
    op.create_index("ix_wiley_extraction_batches_period", "wiley_extraction_batches",
                    ["cadence", "period_label", "topic"])


def downgrade():
    op.drop_index("ix_wiley_extraction_batches_period", table_name="wiley_extraction_batches")
    op.drop_table("wiley_extraction_batches")
