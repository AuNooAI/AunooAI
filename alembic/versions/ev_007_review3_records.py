"""Review 3 record fixes: tombstone fields and short original text

1. deleted_events gets nullable event_state, magnitude_value,
   magnitude_unit and date_basis. A tombstone held only actor, action,
   subject, date and sources, so distinct_from_deleted never compared
   state or figure: a later completion, delay or corrected figure that Jev
   matched to a deleted announcement was suppressed for good. The delete
   now copies these fields. Older tombstones keep NULLs and the old rule
   (only a withdrawal is new) applies to them.

2. wiley_source_captures.quality may be "short_usable": original text of
   500 to 1,499 characters that matches the article title (a lede or wire
   item). It may ground a narrow claim; coverage counts it. The check
   constraint is replaced with the full list.

Revision ID: ev_007_review3_records
Revises: ev_006_assessment_runs
Create Date: 2026-10-19
"""
from alembic import op
import sqlalchemy as sa

revision = "ev_007_review3_records"
down_revision = "ev_006_assessment_runs"
branch_labels = None
depends_on = None

QUALITIES = ("usable", "short_usable", "scrape_error", "short", "possibly_truncated", "title_mismatch", "missing")
OLD_QUALITIES = ("usable", "scrape_error", "short", "possibly_truncated", "title_mismatch", "missing")
_CK = "ck_wiley_source_captures_quality"


def _check(qualities) -> str:
    return "quality IN (%s)" % ", ".join(f"'{q}'" for q in qualities)


def upgrade():
    op.add_column("deleted_events", sa.Column("event_state", sa.Text(), nullable=True))
    op.add_column("deleted_events", sa.Column("magnitude_value", sa.Float(), nullable=True))
    op.add_column("deleted_events", sa.Column("magnitude_unit", sa.Text(), nullable=True))
    op.add_column("deleted_events", sa.Column("date_basis", sa.Text(), nullable=True))
    # A constraint change is not an update of any row, so the table's
    # append-only trigger does not fire.
    op.execute(f"ALTER TABLE wiley_source_captures DROP CONSTRAINT IF EXISTS {_CK}")
    op.create_check_constraint(_CK, "wiley_source_captures", _check(QUALITIES))


def downgrade():
    # Fails if a short_usable row exists: those rows are records, never deleted.
    op.execute(f"ALTER TABLE wiley_source_captures DROP CONSTRAINT IF EXISTS {_CK}")
    op.create_check_constraint(_CK, "wiley_source_captures", _check(OLD_QUALITIES))
    for c in ("date_basis", "magnitude_unit", "magnitude_value", "event_state"):
        op.drop_column("deleted_events", c)
