"""Wiley condition keywords: protocol conditions as collection keywords

Before 19 Oct 2026 regular keyword collection only looked for a topic's own
keywords, so it brought in whatever the topic's subject happened to surface.
Nothing in the regular collection looked for the signs that a forecast
scenario was holding or failing. Plan Step 9.4 turns each evidence protocol
condition into keywords in an evidence-watch group per source topic and
direction. This table maps each of those keywords back to its condition, so
a sweep can screen what they collect against the right condition.

One row per (period, Wiley topic, scenario, condition, source topic,
protocol version). The sync moves a row's ``protocol_version`` forward in
place while the keyword stays the same (a weekly window move changes only
as_of), so a new row appears only when the keyword changes. ``active`` goes
false when the condition's keyword is replaced or it is no longer watched;
the row stays as the record of what was watched.
``keyword_id`` has no foreign key on purpose: the monitored keyword is
deleted when no active row uses it any more, and this row keeps its text.
``hand_change`` marks a row whose keyword a person removed or edited; the
sync then leaves that keyword alone for the condition.

``wiley_condition_groups`` records the evidence-watch groups this module
made and whether this module paused them, so the sync resumes only its own
pauses and leaves a group a person paused alone.

Revision ID: ev_004_condition_keywords
Revises: ev_003_evidence_integrity
Create Date: 2026-10-19
"""
from alembic import op
import sqlalchemy as sa

revision = "ev_004_condition_keywords"
down_revision = "ev_003_evidence_integrity"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "wiley_condition_keywords",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("cadence", sa.String(16), nullable=False),
        sa.Column("period_label", sa.String(64), nullable=False),
        sa.Column("wiley_topic", sa.Text(), nullable=False),
        sa.Column("source_topic", sa.Text(), nullable=False),
        sa.Column("scenario_key", sa.Text(), nullable=False),
        sa.Column("condition_id", sa.Text(), nullable=False),
        sa.Column("intent", sa.Text(), nullable=False),
        sa.Column("group_id", sa.Integer(), nullable=True),
        sa.Column("keyword_id", sa.Integer(), nullable=True),
        sa.Column("keyword", sa.Text(), nullable=False),
        sa.Column("protocol_version", sa.Integer(), nullable=False),
        sa.Column("hand_change", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.UniqueConstraint("cadence", "period_label", "wiley_topic", "scenario_key", "condition_id",
                            "source_topic", "protocol_version", name="uq_wiley_condition_keywords"),
    )
    op.create_index("idx_wiley_condition_keywords_period", "wiley_condition_keywords",
                    ["cadence", "period_label", "active"])
    op.create_index("idx_wiley_condition_keywords_keyword", "wiley_condition_keywords",
                    ["group_id", "keyword_id"])
    op.create_table(
        "wiley_condition_groups",
        sa.Column("group_id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("source_topic", sa.Text(), nullable=True),
        sa.Column("intent", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("paused_by_module", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade():
    op.drop_table("wiley_condition_groups")
    op.drop_index("idx_wiley_condition_keywords_keyword", table_name="wiley_condition_keywords")
    op.drop_index("idx_wiley_condition_keywords_period", table_name="wiley_condition_keywords")
    op.drop_table("wiley_condition_keywords")
