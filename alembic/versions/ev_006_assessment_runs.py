"""Wiley assessment runs: one row per pinned evidence pack per scenario

The assessment controller (app/services/wiley_assessment_controller.py)
writes one row when it pins an evidence pack and closes it once, with the
argument, the verifier's findings, every recorded model call, the terminal
state (ready / qualified / blocked, or superseded when a supplemental search
produced a newer pack) and the costs. A closed row never changes: a trigger
refuses an update once ``finished_at`` is set, and any delete. A new run
supersedes an old one; it never edits it.

``version`` counts runs per (period, topic, scenario). ``id`` is the run id
the publication content carries as ``assessment_version``.

Revision ID: ev_006_assessment_runs
Revises: ev_005_source_captures
Create Date: 2026-10-19
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "ev_006_assessment_runs"
down_revision = "ev_005_source_captures"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "wiley_assessment_runs",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("cadence", sa.String(16), nullable=False),
        sa.Column("period_label", sa.String(64), nullable=False),
        sa.Column("topic", sa.Text(), nullable=False),
        sa.Column("scenario_key", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("config", JSONB(), nullable=False),
        sa.Column("evidence_pack", JSONB(), nullable=False),
        sa.Column("evidence_hash", sa.String(64), nullable=False),
        sa.Column("argument", JSONB(), nullable=True),
        sa.Column("verification", JSONB(), nullable=True),
        sa.Column("rounds", JSONB(), nullable=True),
        sa.Column("terminal_state", sa.String(16), nullable=True),
        sa.Column("reasons", JSONB(), nullable=True),
        sa.Column("costs", JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("cadence", "period_label", "topic", "scenario_key", "version",
                            name="uq_wiley_assessment_runs_version"),
        sa.CheckConstraint("terminal_state IS NULL OR terminal_state IN "
                           "('ready', 'qualified', 'blocked', 'superseded')",
                           name="ck_wiley_assessment_runs_state"),
    )
    op.create_index("idx_wiley_assessment_runs_scenario", "wiley_assessment_runs",
                    ["cadence", "period_label", "topic", "scenario_key", "created_at"])
    op.execute("""
        CREATE OR REPLACE FUNCTION wiley_assessment_runs_append_only() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'wiley_assessment_runs is append-only: delete refused for %', OLD.id;
            END IF;
            IF OLD.finished_at IS NOT NULL THEN
                RAISE EXCEPTION 'wiley_assessment_runs row % is closed; write a new run instead', OLD.id;
            END IF;
            IF NEW.id <> OLD.id OR NEW.evidence_hash <> OLD.evidence_hash
               OR NEW.evidence_pack::text <> OLD.evidence_pack::text OR NEW.config::text <> OLD.config::text THEN
                RAISE EXCEPTION 'wiley_assessment_runs row %: the pinned pack and config never change', OLD.id;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
    """)
    op.execute("""
        CREATE TRIGGER trg_wiley_assessment_runs_append_only
        BEFORE UPDATE OR DELETE ON wiley_assessment_runs
        FOR EACH ROW EXECUTE FUNCTION wiley_assessment_runs_append_only();
    """)


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS trg_wiley_assessment_runs_append_only ON wiley_assessment_runs")
    op.execute("DROP FUNCTION IF EXISTS wiley_assessment_runs_append_only()")
    op.drop_index("idx_wiley_assessment_runs_scenario", table_name="wiley_assessment_runs")
    op.drop_table("wiley_assessment_runs")
