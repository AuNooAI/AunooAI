# AI SOC RFP framework page (aisocnews.com/framework)

- `framework-source.md`: Oliver Rochford's framework (Google Doc 1Fm2Glf5j4Jiz_18QPsu7TF9RqktR6lhSiqcjOpyhJ18, v0.9,
  4 Nov 2026), edited on 7 Nov 2026 to plain technical English, then rewritten on 8 Nov 2026 for the reader: it speaks to the buyer as "you", says what each module code means at first use, and keeps STE only for the requirement rows.
  Requirement IDs, priorities, evidence codes, numbers and links are unchanged from the doc.
- `build.py`: makes `index.html` and `framework.md` from it. The PDF is printed from `index.html` with Playwright.

Rebuild and publish:

    .venv/bin/python scripts/aisocnews_framework/build.py scripts/aisocnews_framework/framework-source.md /var/www/aisocnews/framework
    python3 scripts/aisocnews_framework/print_pdf.py /var/www/aisocnews/framework

nginx (`/etc/nginx/sites-enabled/aisocnews.com`) serves `/framework`, `/framework.md` and `/framework.pdf` from
`/var/www/aisocnews/framework/`.

The RFP Builder on cyberfuturists.com holds the same requirement texts (`rfp/source/ai-soc-rfp-builder.html`).
Change a requirement in both places, then run the cyberfuturists `scripts/build_rfp.py`.
