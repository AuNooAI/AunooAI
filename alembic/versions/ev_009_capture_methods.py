"""Source captures: page text a provider already fetched is a capture method.

Review 5 (19 Oct 2026): capture_for stored such text under method
"provider_text", which the ev_005 check constraint refused, so the paid text
was thrown away. The constraint is replaced with the full list.

Revision ID: ev_009_capture_methods
Revises: ev_008_merge_heads
"""
from alembic import op

revision = "ev_009_capture_methods"
down_revision = "ev_008_merge_heads"
branch_labels = None
depends_on = None

_CK = "ck_wiley_source_captures_method"
METHODS = ("stored_raw", "direct_fetch", "firecrawl", "brightdata_fetch", "provider_text")
OLD_METHODS = ("stored_raw", "direct_fetch", "firecrawl", "brightdata_fetch")


def _check(methods):
    return "method IN (%s)" % ", ".join(f"'{m}'" for m in methods)


def upgrade():
    op.drop_constraint(_CK, "wiley_source_captures", type_="check")
    op.create_check_constraint(_CK, "wiley_source_captures", _check(METHODS))


def downgrade():
    # Fails while provider_text rows exist: capture rows are records, never
    # deleted (ev_005's append-only trigger refuses the delete anyway).
    op.drop_constraint(_CK, "wiley_source_captures", type_="check")
    op.create_check_constraint(_CK, "wiley_source_captures", _check(OLD_METHODS))
