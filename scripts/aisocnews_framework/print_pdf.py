"""Print framework.pdf from the built index.html (system python3 with Playwright).

Usage: python3 print_pdf.py /var/www/aisocnews/framework
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

out = Path(sys.argv[1]).resolve()
FOOTER = ('<div style="font-size:8px;width:100%;text-align:center;color:#666">'
          'A Composable RFP Framework for AI SOC · Oliver Rochford · aisocnews.com/framework · v0.9 · '
          'Question bank CC BY-NC 4.0; all other text © 2026 Oliver Rochford, all rights reserved · '
          '<span class="pageNumber"></span>/<span class="totalPages"></span></div>')
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page()
    pg.goto((out / "index.html").as_uri())
    pg.wait_for_timeout(1500)
    pg.pdf(path=str(out / "framework.pdf"), format="A4", print_background=True,
           margin={"top": "18mm", "bottom": "20mm", "left": "16mm", "right": "16mm"},
           display_header_footer=True, header_template="<span></span>", footer_template=FOOTER)
    b.close()
print("wrote", out / "framework.pdf")
