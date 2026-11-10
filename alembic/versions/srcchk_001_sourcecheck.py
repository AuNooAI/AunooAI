"""Source check tables (docs/SOURCE_CHECK_SPEC.md, section 4.9).

Six tables for the source-check package: page_captures, source_check_runs,
source_checks, source_check_calls, source_check_events (all append-only,
enforced by a trigger that refuses UPDATE and DELETE) and
source_check_policies (versioned by name + created_at, insert-only by
convention). Nothing in the product reads them yet; the CLI and the shadow
runner write them.

Apply by name: alembic upgrade srcchk_001. The bugfixing database sits at
mm_041 on this branch; the Wiley ev_* branch is not involved.

Revision ID: srcchk_001
Revises: mm_041
"""
from alembic import op
import sqlalchemy as sa

revision = 'srcchk_001'
down_revision = 'mm_041'
branch_labels = None
depends_on = None

APPEND_ONLY = ("page_captures", "source_check_runs", "source_checks", "source_check_calls", "source_check_events")


def upgrade():
    from app.sourcecheck.store import metadata
    bind = op.get_bind()
    metadata.create_all(bind)
    op.execute("""
        CREATE OR REPLACE FUNCTION sourcecheck_refuse_change() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'source check tables are append-only (%.%)', TG_TABLE_NAME, TG_OP;
        END;
        $$ LANGUAGE plpgsql;
    """)
    for t in APPEND_ONLY:
        op.execute(f"DROP TRIGGER IF EXISTS {t}_append_only ON {t}")
        op.execute(f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} "
                   f"FOR EACH ROW EXECUTE FUNCTION sourcecheck_refuse_change()")
    op.execute("""
        INSERT INTO source_check_policies (name, definition, created_by) VALUES
        ('customer_report_strict', '{"hold_on": ["contradicted", "unsupported", "unreachable"], "unchecked_holds": true, "allow_open_web": false}', 'srcchk_001'),
        ('interactive_advisory', '{"hold_on": ["contradicted"], "unchecked_holds": false, "allow_open_web": false}', 'srcchk_001'),
        ('open_web_research', '{"hold_on": ["contradicted", "unsupported"], "unchecked_holds": false, "allow_open_web": true}', 'srcchk_001')
    """)


def downgrade():
    for t in APPEND_ONLY:
        op.execute(f"DROP TRIGGER IF EXISTS {t}_append_only ON {t}")
    op.execute("DROP FUNCTION IF EXISTS sourcecheck_refuse_change()")
    for t in ("source_check_policies", "source_check_events", "source_check_calls", "source_checks",
              "source_check_runs", "page_captures"):
        op.drop_table(t)
