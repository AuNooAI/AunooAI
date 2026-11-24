"""The post reviewer resolves owned publisher identity before event typing."""

from sqlalchemy import text

from app.services import market_post_review as review
from test_market_publication_store import conn


def test_verified_publisher_wins_over_a_mentioned_brand(conn):
    statements = [
        "CREATE TEMP TABLE articles(uri text,title text,summary text,bias_source text,news_source text,"
        "publication_date text,submission_date text,social_meta jsonb)",
        "CREATE TEMP TABLE raw_articles(uri text,raw_markdown text)",
        "CREATE TEMP TABLE bw_article_categories(article_uri text,brand_id int,classification_method text)",
        "CREATE TEMP TABLE bw_brands(id int,display_name text)",
        "CREATE TEMP TABLE bw_market_brands(brand_id int,market_id int)",
        "CREATE TEMP TABLE bw_market_articles(article_uri text,market_id int,review_kind text,"
        "review_verdict text,review_check jsonb,review_customer jsonb)",
        "CREATE TEMP TABLE bw_vendor_identifiers(brand_id int,kind text,normalized_value text,"
        "valid_to timestamptz,provenance jsonb)",
        "CREATE TEMP TABLE bw_entity_query_terms(brand_id int,term text,enabled bool)",
        "INSERT INTO bw_brands VALUES (1,'Mentioned platform'), (2,'Verified publisher')",
        "INSERT INTO bw_market_brands VALUES (1,2),(2,2)",
        "INSERT INTO bw_vendor_identifiers VALUES "
        "(1,'domain','platform.example',NULL,NULL),(2,'domain','publisher.example',NULL,NULL)",
    ]
    for statement in statements:
        conn.execute(text(statement))
    uri = "https://www.publisher.example/news/distribution"
    conn.execute(text("""
        INSERT INTO articles VALUES
          (:uri,'Vendor announces a partnership','The release mentions a platform.',
           'owned:www.publisher.example','publisher.example',
           '2026-11-17','2026-11-18',NULL)
    """), {"uri":uri})
    conn.execute(text("""
        INSERT INTO bw_article_categories VALUES (:uri,1,'term'),(:uri,2,'owned_domain')
    """), {"uri":uri})
    conn.execute(text("""
        INSERT INTO bw_market_articles VALUES (:uri,2,'customer','signal',NULL,NULL)
    """), {"uri":uri})
    row, = review.candidates(conn,2,redo=True,force=True,uris=[uri])
    assert row["vendor"] == "Verified publisher"
    customer_row, = review.customer_candidates(conn,2)
    assert customer_row["vendor"] == "Verified publisher"
