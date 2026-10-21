"""Wiley source captures: the original text an event is checked against

Until 19 Oct 2026 event extraction read article summaries (about 220
characters on average) while the stored page text in raw_articles sat
unused. This table records, per article, the text the Wiley evidence path
read: where it came from (stored page text or a fetch), how good it is
(usable, a stored scraper error, too short, not about the title, possibly
cut at the storage cap, or missing), and every failed fetch.

Append-only. A changed capture is a new row; an update, delete or
truncate raises.
Event passages cite a row's id and the exact character span of the quote,
so the row a passage points at must never change.

Revision ID: ev_005_source_captures
Revises: ev_004_condition_keywords
Create Date: 2026-10-19
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "ev_005_source_captures"
down_revision = "ev_004_condition_keywords"
branch_labels = None
depends_on = None

# "short_usable" since 19 Oct 2026 (review 3); a site that ran this before
# gets it from ev_007.
QUALITIES = ("usable", "short_usable", "scrape_error", "short", "possibly_truncated", "title_mismatch", "missing")
METHODS = ("stored_raw", "direct_fetch", "firecrawl", "brightdata_fetch")


def upgrade():
    op.create_table(
        "wiley_source_captures",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("uri", sa.Text(), nullable=False),
        sa.Column("text_hash", sa.String(64), nullable=True),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("chars", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("quality", sa.String(32), nullable=False),
        sa.Column("method", sa.String(32), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("NOW()")),
        # articles.publication_date is text in several shapes; kept as read.
        sa.Column("publication_date", sa.Text(), nullable=True),
        sa.Column("truncated", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("details", postgresql.JSONB(), nullable=True),
        sa.CheckConstraint("quality IN (%s)" % ", ".join(f"'{q}'" for q in QUALITIES),
                           name="ck_wiley_source_captures_quality"),
        sa.CheckConstraint("method IN (%s)" % ", ".join(f"'{m}'" for m in METHODS),
                           name="ck_wiley_source_captures_method"),
    )
    op.create_index("idx_wiley_source_captures_uri", "wiley_source_captures", ["uri", "captured_at"])
    op.create_index("idx_wiley_source_captures_hash", "wiley_source_captures", ["text_hash"])
    op.execute("""
        CREATE OR REPLACE FUNCTION wiley_source_captures_append_only() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'wiley_source_captures is append-only: add a new row instead';
        END;
        $$ LANGUAGE plpgsql;
    """)
    op.execute("""
        CREATE TRIGGER trg_wiley_source_captures_append_only
        BEFORE UPDATE OR DELETE ON wiley_source_captures
        FOR EACH ROW EXECUTE FUNCTION wiley_source_captures_append_only();
    """)
    # TRUNCATE skips row triggers, so it needs its own statement trigger.
    op.execute("""
        CREATE TRIGGER trg_wiley_source_captures_no_truncate
        BEFORE TRUNCATE ON wiley_source_captures
        FOR EACH STATEMENT EXECUTE FUNCTION wiley_source_captures_append_only();
    """)


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS trg_wiley_source_captures_no_truncate ON wiley_source_captures")
    op.execute("DROP TRIGGER IF EXISTS trg_wiley_source_captures_append_only ON wiley_source_captures")
    op.execute("DROP FUNCTION IF EXISTS wiley_source_captures_append_only()")
    op.drop_index("idx_wiley_source_captures_hash", table_name="wiley_source_captures")
    op.drop_index("idx_wiley_source_captures_uri", table_name="wiley_source_captures")
    op.drop_table("wiley_source_captures")
