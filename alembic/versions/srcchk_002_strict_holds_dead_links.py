"""Strict policy holds a report that cites a link which no longer exists.

The quote in a citation is judged against our stored copy of the page, whatever
the link does today. Whether the link still opens is reported on its own, and
customer_report_strict now holds the document when a cited link is dead (404 or
410), says the content is gone, or lands on the site's front page. Blocked,
paywalled and unreachable pages do not hold: the article is still there for a
reader. Owner decision, 25 Oct 2026.

Policies are versioned by insert; the runner reads the newest row per name.
No schema change.

Revision ID: srcchk_002
Revises: srcchk_001
"""
from alembic import op

revision = 'srcchk_002'
down_revision = 'srcchk_001'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        INSERT INTO source_check_policies (name, definition, created_by) VALUES
        ('customer_report_strict', '{"hold_on": ["contradicted", "unsupported", "unreachable"], "unchecked_holds": true, "allow_open_web": false, "hold_on_liveness": ["dead", "soft_404", "redirect_home"]}', 'srcchk_002')
    """)


def downgrade():
    op.execute("DELETE FROM source_check_policies WHERE created_by = 'srcchk_002'")
