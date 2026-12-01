"""Training tables: one row per article and topic

Revision ID: act_004
Revises: mm_048
Create Date: 2026-12-01

An article can match several topics, and its training label belongs to one of
them. Both training tables keyed their rows without the topic:

- enrichment_training_samples was unique on (article_uri, field_name), so the
  second topic to bootstrap an article overwrote the first topic's sample.
- user_relevance_feedback was unique on (article_uri, user_id) with user_id
  stored as NULL for every click. A unique key never matches NULL, so the key
  did nothing and repeat clicks piled up as duplicate rows.

After this migration both are unique per (article, topic, ...), and anonymous
feedback carries user_id 'anonymous' instead of NULL. Duplicate anonymous
feedback rows are reduced to the most recent one.

The application code writes these tables with update-then-insert, so it runs
against either key. Restart the site on the new code first, then apply this.
"""
from alembic import op

# revision identifiers, used by Alembic.
revision = 'act_004'
down_revision = 'mm_048'
branch_labels = None
depends_on = None


def upgrade():
    # --- user_relevance_feedback -------------------------------------------
    # The old key goes first: once NULL becomes 'anonymous' the duplicate
    # clicks collide on it before they can be removed.
    op.execute("ALTER TABLE user_relevance_feedback "
               "DROP CONSTRAINT IF EXISTS uq_relevance_feedback_article_user")
    op.execute("UPDATE user_relevance_feedback SET user_id = 'anonymous' WHERE user_id IS NULL")
    # Keep the latest row of each (article, topic, user).
    op.execute("""
        DELETE FROM user_relevance_feedback f
         USING (
            SELECT id, ROW_NUMBER() OVER (
                       PARTITION BY article_uri, topic, user_id
                       ORDER BY created_at DESC, id DESC) AS rn
              FROM user_relevance_feedback
         ) ranked
         WHERE f.id = ranked.id AND ranked.rn > 1
    """)
    op.execute("ALTER TABLE user_relevance_feedback ALTER COLUMN user_id SET DEFAULT 'anonymous'")
    op.execute("ALTER TABLE user_relevance_feedback ALTER COLUMN user_id SET NOT NULL")
    op.create_unique_constraint(
        'uq_relevance_feedback_article_topic_user', 'user_relevance_feedback',
        ['article_uri', 'topic', 'user_id'])

    # --- enrichment_training_samples -----------------------------------------
    # The new key is wider than the old one, so every existing row still fits.
    op.execute("ALTER TABLE enrichment_training_samples "
               "DROP CONSTRAINT IF EXISTS uq_training_sample_article_field")
    op.create_unique_constraint(
        'uq_training_sample_article_topic_field', 'enrichment_training_samples',
        ['article_uri', 'topic', 'field_name'])


def downgrade():
    # The old keys are narrower. Rows that only the new keys allow (the same
    # article under two topics) are reduced to the most recent one first.
    op.drop_constraint('uq_training_sample_article_topic_field', 'enrichment_training_samples',
                       type_='unique')
    op.execute("""
        DELETE FROM enrichment_training_samples s
         USING (
            SELECT id, ROW_NUMBER() OVER (
                       PARTITION BY article_uri, field_name
                       ORDER BY created_at DESC, id DESC) AS rn
              FROM enrichment_training_samples
         ) ranked
         WHERE s.id = ranked.id AND ranked.rn > 1
    """)
    op.create_unique_constraint(
        'uq_training_sample_article_field', 'enrichment_training_samples',
        ['article_uri', 'field_name'])

    op.drop_constraint('uq_relevance_feedback_article_topic_user', 'user_relevance_feedback',
                       type_='unique')
    op.execute("""
        DELETE FROM user_relevance_feedback f
         USING (
            SELECT id, ROW_NUMBER() OVER (
                       PARTITION BY article_uri, user_id
                       ORDER BY created_at DESC, id DESC) AS rn
              FROM user_relevance_feedback
         ) ranked
         WHERE f.id = ranked.id AND ranked.rn > 1
    """)
    op.execute("ALTER TABLE user_relevance_feedback ALTER COLUMN user_id DROP NOT NULL")
    op.execute("ALTER TABLE user_relevance_feedback ALTER COLUMN user_id DROP DEFAULT")
    op.create_unique_constraint(
        'uq_relevance_feedback_article_user', 'user_relevance_feedback',
        ['article_uri', 'user_id'])
