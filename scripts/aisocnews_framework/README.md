# AI SOC RFP framework page (aisocnews.com/framework)

- `framework-source.md`: Oliver Rochford's framework (Google Doc 1Fm2Glf5j4Jiz_18QPsu7TF9RqktR6lhSiqcjOpyhJ18, v0.9,
  4 Nov 2026), edited on 7 Nov 2026 to plain technical English (cyberfuturists `api/ste.py` checks: 0 issues).
  Requirement IDs, priorities, evidence codes, numbers and links are unchanged from the doc.
- `build.py`: makes `index.html` and `framework.md` from it. The PDF is printed from `index.html` with Playwright.

Rebuild and publish:

    .venv/bin/python scripts/aisocnews_framework/build.py scripts/aisocnews_framework/framework-source.md /var/www/aisocnews/framework
    # then print framework.pdf from index.html (A4, Playwright page.pdf) into the same folder

nginx (`/etc/nginx/sites-enabled/aisocnews.com`) serves `/framework`, `/framework.md` and `/framework.pdf` from
`/var/www/aisocnews/framework/`.

The RFP Builder on cyberfuturists.com holds the same requirement texts (`rfp/source/ai-soc-rfp-builder.html`).
Change a requirement in both places, then run the cyberfuturists `scripts/build_rfp.py`.
