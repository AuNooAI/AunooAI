"""Grants for MKIntelUser accounts (app/mcp_access/grants.py), and the role itself.

users.role is checked by ``check_user_role`` (simple_multiuser_v2); this adds
'MKIntelUser' to the allowed values.

An MKIntelUser is a vendor's MCP-only account on a market site. One row per
account and market names the vendor's own brand and the cap on competitors;
the competitors themselves are rows in mcp_grant_competitors. Deleting the
user, the market or a brand removes the rows with it.

Revision ID: mcp_002
Revises: srcchk_002
"""

from alembic import op
import sqlalchemy as sa

revision = 'mcp_002'
down_revision = 'srcchk_002'
branch_labels = None
depends_on = None


ROLES_BEFORE = "('admin', 'user')"
ROLES_AFTER = "('admin', 'user', 'MKIntelUser')"


def upgrade() -> None:
    op.drop_constraint('check_user_role', 'users', type_='check')
    op.create_check_constraint('check_user_role', 'users', f"role IN {ROLES_AFTER}")
    op.create_table(
        'mcp_grants',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('username', sa.Text(),
                  sa.ForeignKey('users.username', ondelete='CASCADE'), nullable=False),
        sa.Column('market_id', sa.Integer(),
                  sa.ForeignKey('bw_markets.id', ondelete='CASCADE'), nullable=False),
        sa.Column('own_brand_id', sa.Integer(),
                  sa.ForeignKey('bw_brands.id', ondelete='SET NULL'), nullable=True),
        sa.Column('max_competitors', sa.Integer(), nullable=False, server_default='5'),
        # Cyberfuturists' subscription id when the account was provisioned from there.
        sa.Column('cf_ref', sa.Text(), nullable=True, unique=True),
        sa.Column('created_by', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.UniqueConstraint('username', 'market_id', name='uq_mcp_grants_user_market'),
    )
    op.create_table(
        'mcp_grant_competitors',
        sa.Column('grant_id', sa.Integer(),
                  sa.ForeignKey('mcp_grants.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('brand_id', sa.Integer(),
                  sa.ForeignKey('bw_brands.id', ondelete='CASCADE'), primary_key=True),
    )


def downgrade() -> None:
    op.drop_table('mcp_grant_competitors')
    op.drop_table('mcp_grants')
    op.execute("UPDATE users SET is_active = false WHERE role = 'MKIntelUser'")
    op.execute("UPDATE users SET role = 'user' WHERE role = 'MKIntelUser'")
    op.drop_constraint('check_user_role', 'users', type_='check')
    op.create_check_constraint('check_user_role', 'users', f"role IN {ROLES_BEFORE}")
