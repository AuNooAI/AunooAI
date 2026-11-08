"""Bot checks on the public market forms: why a request was held.

On 8 Nov 2026 a script working through Tor filled the news-tip form on
aisocnews.com with random letters from a dotted Gmail address, after doing
the same on the Cyberfuturists sign-up and contact forms. The four public
forms (news tip, missing vendor, trial, data access) now run the same rules
the Cyberfuturists contact form uses: a hidden field people never see, the
time from page load to submit, random-string fields, dotted Gmail addresses.
A post that fails is stored with the reason here and never mailed to the
editors; the sender gets the same answer as everyone else.

Apply it by name: alembic upgrade mm_046.

Revision ID: mm_046
Revises: mm_045
"""

from alembic import op
import sqlalchemy as sa

revision = 'mm_046'
down_revision = 'mm_045'
branch_labels = None
depends_on = None

TABLES = ('market_news_tips', 'market_vendor_requests', 'market_trial_requests')


def upgrade() -> None:
    for t in TABLES:
        op.add_column(t, sa.Column('spam_reason', sa.String(80), nullable=True))


def downgrade() -> None:
    for t in TABLES:
        op.drop_column(t, 'spam_reason')
