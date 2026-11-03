"""Vendor snapshots are unique per market

A vendor can sit on two markets (the exposure management site has a global
market that holds the European market's vendors too). Snapshot identity was
(source, item, content hash), so a reading could exist once only, filed under
whichever market fetched it first, and the other market's pages, which read
their own market's rows, never saw it. Identity now includes the market, and
market_collect.store_snapshot writes the reading for every market that holds
the vendor.

Every pair of rows unique before is still unique, so existing data needs no
change.

Apply it by name: alembic upgrade mm_045.

Revision ID: mm_045
Revises: mm_044
"""
from alembic import op

revision = 'mm_045'
down_revision = 'mm_044'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE bw_vendor_snapshots DROP CONSTRAINT IF EXISTS uq_bw_vendor_snapshots")
    op.execute("""ALTER TABLE bw_vendor_snapshots ADD CONSTRAINT uq_bw_vendor_snapshots
                  UNIQUE (market_id, source, provider_item_id, content_hash)""")


def downgrade():
    # Fails if a reading is now stored for two markets; delete the copies
    # (keep the lowest id per source, item and hash) before downgrading.
    op.execute("ALTER TABLE bw_vendor_snapshots DROP CONSTRAINT IF EXISTS uq_bw_vendor_snapshots")
    op.execute("""ALTER TABLE bw_vendor_snapshots ADD CONSTRAINT uq_bw_vendor_snapshots
                  UNIQUE (source, provider_item_id, content_hash)""")
