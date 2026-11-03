"""Cyberfuturists registry: tags, investors, and listing-request status

Spec: docs/CYBERFUTURISTS_REGISTRY_SPEC.md, section 6.

A registry is a list-only market (config.kind = 'registry'). Its vendors carry
tags from a fixed list, and investors are linked to vendors directly rather
than read from funding snapshots at page time.

Apply it by name: alembic upgrade mm_045_registry.

Revision ID: mm_045_registry
Revises: mm_044
"""
from alembic import op

revision = 'mm_045_registry'
down_revision = 'mm_044'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE IF NOT EXISTS bw_tags (
            id SERIAL PRIMARY KEY,
            facet TEXT NOT NULL CHECK (facet IN ('capability', 'offering', 'company_type')),
            slug TEXT NOT NULL,
            label TEXT NOT NULL,
            parent_id INTEGER REFERENCES bw_tags(id) ON DELETE CASCADE,
            match_terms TEXT[] NOT NULL DEFAULT '{}',
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (facet, slug)
        )""")
    op.execute("""
        CREATE TABLE IF NOT EXISTS bw_brand_tags (
            brand_id INTEGER NOT NULL REFERENCES bw_brands(id) ON DELETE CASCADE,
            tag_id INTEGER NOT NULL REFERENCES bw_tags(id) ON DELETE CASCADE,
            source TEXT NOT NULL CHECK (source IN ('source_map', 'keyword', 'vendor', 'analyst')),
            is_primary BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (brand_id, tag_id)
        )""")
    op.execute("""CREATE UNIQUE INDEX IF NOT EXISTS uq_bw_brand_tags_primary
                  ON bw_brand_tags (brand_id) WHERE is_primary""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_bw_brand_tags_tag ON bw_brand_tags (tag_id)")

    op.execute("""
        CREATE TABLE IF NOT EXISTS bw_investors (
            id SERIAL PRIMARY KEY,
            slug TEXT NOT NULL UNIQUE,
            display_name TEXT NOT NULL,
            investor_type TEXT NOT NULL DEFAULT 'other'
                CHECK (investor_type IN ('vc', 'cvc', 'pe', 'angel', 'public', 'accelerator', 'other')),
            website_url TEXT,
            aliases TEXT[] NOT NULL DEFAULT '{}',
            is_public BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_bw_investors_aliases ON bw_investors USING GIN (aliases)")
    op.execute("""
        CREATE TABLE IF NOT EXISTS bw_investor_links (
            investor_id INTEGER NOT NULL REFERENCES bw_investors(id) ON DELETE CASCADE,
            brand_id INTEGER NOT NULL REFERENCES bw_brands(id) ON DELETE CASCADE,
            relation TEXT NOT NULL DEFAULT 'investor' CHECK (relation IN ('investor', 'lead')),
            source TEXT NOT NULL
                CHECK (source IN ('old_site', 'crunchbase', 'vendor_submitted', 'manual')),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (investor_id, brand_id, source)
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_bw_investor_links_brand ON bw_investor_links (brand_id)")

    op.execute("ALTER TABLE market_vendor_requests ADD COLUMN IF NOT EXISTS payload JSONB NOT NULL DEFAULT '{}'")
    op.execute("ALTER TABLE market_vendor_requests ADD COLUMN IF NOT EXISTS status VARCHAR(16)")
    op.execute("UPDATE market_vendor_requests SET status = 'legacy' WHERE status IS NULL")
    op.execute("ALTER TABLE market_vendor_requests ALTER COLUMN status SET DEFAULT 'new'")
    op.execute("ALTER TABLE market_vendor_requests ALTER COLUMN status SET NOT NULL")
    op.execute("""ALTER TABLE market_vendor_requests ADD CONSTRAINT ck_market_vendor_requests_status
                  CHECK (status IN ('new', 'approved', 'declined', 'duplicate', 'legacy'))""")
    op.execute("ALTER TABLE market_vendor_requests ADD COLUMN IF NOT EXISTS decided_at TIMESTAMPTZ")
    op.execute("ALTER TABLE market_vendor_requests ADD COLUMN IF NOT EXISTS decided_by TEXT")
    op.execute("ALTER TABLE market_vendor_requests ADD COLUMN IF NOT EXISTS brand_id INTEGER")


def downgrade():
    for col in ("brand_id", "decided_by", "decided_at"):
        op.execute(f"ALTER TABLE market_vendor_requests DROP COLUMN IF EXISTS {col}")
    op.execute("ALTER TABLE market_vendor_requests DROP CONSTRAINT IF EXISTS ck_market_vendor_requests_status")
    op.execute("ALTER TABLE market_vendor_requests DROP COLUMN IF EXISTS status")
    op.execute("ALTER TABLE market_vendor_requests DROP COLUMN IF EXISTS payload")
    op.execute("DROP TABLE IF EXISTS bw_investor_links")
    op.execute("DROP TABLE IF EXISTS bw_investors")
    op.execute("DROP TABLE IF EXISTS bw_brand_tags")
    op.execute("DROP TABLE IF EXISTS bw_tags")
