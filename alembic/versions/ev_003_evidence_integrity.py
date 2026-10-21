"""Wiley evidence integrity: hand-set fields, per-period dedupe, tombstones,
evidence protocols, the coverage ledger, article admissions and a Jev cache

Until 17 Oct 2026 the event upsert ignored the period, cleared a hand-set
requires_review, and re-extraction brought back events an analyst had
excluded, merged or deleted. This migration gives the record what it needs
to keep those decisions:

- extracted_events.hand_fields: the fields an analyst changed by hand.
- extracted_events.retrieval: how a directed search found the event.
- extracted_events.text_hash: the event text a link decision was made on.
- uq_extracted_events_dedupe (same name) now includes cadence and
  period_label, so one period's run never writes into another period's row.
- deleted_events: a tombstone per deleted event, so a delete sticks.
- extracted_events.protected_fields: fields no automated stage may change.
  Every row that exists when this runs and has a date_basis, or a
  requires_review that is true, gets that value recorded here with
  provenance "legacy_unknown". An empty field is not recorded: it is not a
  decision anyone made. Nobody knows who set those values before 17 Oct 2026, and a missing
  hand marker is not permission to overwrite them. The 19 Oct dry run on a
  copy cleared requires_review on rows 2551, 2552, 2747 and 2795 and
  overwrote date_basis on 15 rows, because they carried no hand marker.

It also creates the tables the evidence search writes (plan Steps 3 and 5):
wiley_evidence_protocols, wiley_evidence_ledger, wiley_article_admissions
and jev_cache.

Revision ID: ev_003_evidence_integrity
Revises: ev_002_date_basis
Create Date: 2026-10-17
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "ev_003_evidence_integrity"
down_revision = "ev_002_date_basis"
branch_labels = None
depends_on = None

_JSONB = postgresql.JSONB(astext_type=sa.Text())
_NOW = sa.text("NOW()")


# Only a value someone set is protected: a date_basis that is not NULL and a
# requires_review that is true. Protecting every row froze empty fields
# (wiley_pilot, 19 Oct 2026: 1,171 of 1,496 rows had a NULL date_basis and
# 1,388 an unset review flag). jsonb_strip_nulls drops the key the CASE
# leaves out.
LEGACY_BACKFILL_SQL = (
    "UPDATE extracted_events SET protected_fields = COALESCE(protected_fields, '{}'::jsonb) || jsonb_strip_nulls("
    "jsonb_build_object("
    "'requires_review', CASE WHEN requires_review THEN jsonb_build_object('provenance', 'legacy_unknown', "
    "'value', to_jsonb(requires_review), 'recorded_by', 'ev_003_evidence_integrity', 'recorded_at', to_jsonb(NOW())) "
    "END, "
    "'date_basis', CASE WHEN date_basis IS NOT NULL THEN jsonb_build_object('provenance', 'legacy_unknown', "
    "'value', to_jsonb(date_basis), 'recorded_by', 'ev_003_evidence_integrity', 'recorded_at', to_jsonb(NOW())) "
    "END)) "
    "WHERE requires_review OR date_basis IS NOT NULL"
)


def upgrade():
    op.add_column("extracted_events", sa.Column("hand_fields", _JSONB, nullable=False,
                                                server_default=sa.text("'[]'::jsonb")))
    op.add_column("extracted_events", sa.Column("retrieval", _JSONB, nullable=True))
    op.add_column("extracted_events", sa.Column("text_hash", sa.Text(), nullable=True))
    op.add_column("extracted_events", sa.Column("protected_fields", _JSONB, nullable=False,
                                                server_default=sa.text("'{}'::jsonb")))
    # Legacy values of unknown authorship are protected, with their value
    # kept for audit. Rows inserted later start with an empty map.
    op.execute(LEGACY_BACKFILL_SQL)
    # Same name, wider key: the period is part of an event's identity.
    op.drop_constraint("uq_extracted_events_dedupe", "extracted_events", type_="unique")
    op.create_unique_constraint(
        "uq_extracted_events_dedupe", "extracted_events",
        ["cadence", "period_label", "topic", "actor_normalized", "action",
         "subject_normalized", "event_date"])

    op.create_table(
        "deleted_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("cadence", sa.String(16), nullable=True),
        sa.Column("period_label", sa.String(64), nullable=True),
        sa.Column("topic", sa.Text(), nullable=True),
        sa.Column("event_id", sa.Integer(), nullable=True),
        sa.Column("actor", sa.Text(), nullable=True),
        sa.Column("action", sa.Text(), nullable=True),
        sa.Column("subject", sa.Text(), nullable=True),
        sa.Column("event_date", sa.Text(), nullable=True),
        sa.Column("source_urls", _JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("deleted_by", sa.Text(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=False, server_default=_NOW),
        sa.Column("reason", sa.Text(), nullable=True),
    )
    op.create_index("idx_deleted_events_period", "deleted_events", ["cadence", "period_label", "topic"])

    op.create_table(
        "wiley_evidence_protocols",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("cadence", sa.String(16), nullable=False),
        sa.Column("period_label", sa.String(64), nullable=False),
        sa.Column("topic", sa.Text(), nullable=False),
        sa.Column("scenario_key", sa.Text(), nullable=False),
        sa.Column("scenario_name", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("protocol", _JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_NOW),
        sa.Column("created_by", sa.Text(), nullable=True),
        sa.Column("check_result", _JSONB, nullable=True),
        sa.UniqueConstraint("cadence", "period_label", "topic", "scenario_key", "version",
                            name="uq_wiley_evidence_protocols_version"),
    )

    op.create_table(
        "wiley_evidence_ledger",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("cadence", sa.String(16), nullable=False),
        sa.Column("period_label", sa.String(64), nullable=False),
        sa.Column("topic", sa.Text(), nullable=False),
        sa.Column("scenario_key", sa.Text(), nullable=True),
        sa.Column("scenario_name", sa.Text(), nullable=True),
        sa.Column("component_id", sa.Text(), nullable=True),
        sa.Column("condition_id", sa.Text(), nullable=True),
        sa.Column("protocol_version", sa.Integer(), nullable=True),
        sa.Column("intent", sa.Text(), nullable=True),
        sa.Column("provider", sa.Text(), nullable=True),
        sa.Column("submitted_query", sa.Text(), nullable=True),
        sa.Column("executed_query", sa.Text(), nullable=True),
        sa.Column("round", sa.Integer(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("limit_n", sa.Integer(), nullable=True),
        sa.Column("state", sa.Text(), nullable=True),
        sa.Column("results_n", sa.Integer(), nullable=True),
        sa.Column("unique_sources", sa.Integer(), nullable=True),
        sa.Column("fetched_n", sa.Integer(), nullable=True),
        sa.Column("admitted_n", sa.Integer(), nullable=True),
        sa.Column("rejected_n", sa.Integer(), nullable=True),
        sa.Column("events_n", sa.Integer(), nullable=True),
        sa.Column("link_outcomes", _JSONB, nullable=True),
        sa.Column("fallback_of", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("retrospective", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("details", _JSONB, nullable=True),
    )
    op.create_index("idx_wiley_evidence_ledger_scenario", "wiley_evidence_ledger",
                    ["cadence", "period_label", "topic", "scenario_key"])

    op.create_table(
        "wiley_article_admissions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("cadence", sa.String(16), nullable=False),
        sa.Column("period_label", sa.String(64), nullable=False),
        sa.Column("wiley_topic", sa.Text(), nullable=False),
        sa.Column("article_uri", sa.Text(), nullable=False),
        sa.Column("admitted_by", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("retrieval", _JSONB, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_NOW),
        sa.UniqueConstraint("cadence", "period_label", "wiley_topic", "article_uri",
                            name="uq_wiley_article_admissions"),
    )

    op.create_table(
        "jev_cache",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("question", sa.Text(), nullable=True),
        sa.Column("result", _JSONB, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_NOW),
    )


def downgrade():
    op.drop_table("jev_cache")
    op.drop_table("wiley_article_admissions")
    op.drop_index("idx_wiley_evidence_ledger_scenario", table_name="wiley_evidence_ledger")
    op.drop_table("wiley_evidence_ledger")
    op.drop_table("wiley_evidence_protocols")
    op.drop_index("idx_deleted_events_period", table_name="deleted_events")
    op.drop_table("deleted_events")
    # The narrower key may not hold once two periods share an event; the
    # downgrade fails loudly in that case rather than deleting rows.
    op.drop_constraint("uq_extracted_events_dedupe", "extracted_events", type_="unique")
    op.create_unique_constraint(
        "uq_extracted_events_dedupe", "extracted_events",
        ["topic", "actor_normalized", "action", "subject_normalized", "event_date"])
    op.drop_column("extracted_events", "protected_fields")
    op.drop_column("extracted_events", "text_hash")
    op.drop_column("extracted_events", "retrieval")
    op.drop_column("extracted_events", "hand_fields")
