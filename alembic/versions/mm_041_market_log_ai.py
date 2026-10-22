"""AI traffic on a public market site, from the nginx log

Two counts per market and day on bw_market_log_visitors, written by
scripts/market_log_visitors.py:

- ai_reads: pages an AI assistant fetched because a person asked it
  something (ChatGPT-User, Claude-User, Perplexity-User ...), by assistant.
- ai_index: pages an AI search engine fetched for its index, so it can
  answer later questions (OAI-SearchBot, PerplexityBot ...), by engine.

People who clicked through from an AI assistant are in ``sources`` under the
assistant's name (ChatGPT, Claude, Perplexity ...).

Apply it by name: alembic upgrade mm_041.

Revision ID: mm_041
Revises: mm_040
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 'mm_041'
down_revision = 'mm_040'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('bw_market_log_visitors', sa.Column(
        'ai_reads', postgresql.JSONB, nullable=False, server_default='{}'))
    op.add_column('bw_market_log_visitors', sa.Column(
        'ai_index', postgresql.JSONB, nullable=False, server_default='{}'))


def downgrade():
    op.drop_column('bw_market_log_visitors', 'ai_index')
    op.drop_column('bw_market_log_visitors', 'ai_reads')
