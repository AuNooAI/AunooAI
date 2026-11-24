from app.services import market_publisher_channels as pub


def test_sitemap_entries_stay_on_verified_publisher_and_article_path():
    listing="https://vendor.example/sitemap.xml"
    markup="""<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <url><loc>https://vendor.example/resources/new</loc><lastmod>2026-11-12</lastmod></url>
      <url><loc>https://vendor.example/resources/older</loc><lastmod>2026-11-10</lastmod></url>
      <url><loc>https://vendor.example/resources/</loc></url>
      <url><loc>https://other.example/resources/news</loc></url>
      <url><loc>https://vendor.example/company/about</loc></url>
    </urlset>"""
    assert pub.sitemap_story_links(markup,listing,"/resources/")==[
        "https://vendor.example/resources/new","https://vendor.example/resources/older"]
