"""Build the public AI SOC RFP framework page for aisocnews.com/framework.

Input: the edited framework Markdown (from Oliver's Google Doc, v0.9, edited to plain technical English).
Output, into OUT_DIR:
  index.html     the page, in the aisocnews.com look (Geist and Literata, the site's colours)
  framework.md   the same text as clean Markdown, for AI tools and for anyone who wants the source
The PDF is printed from index.html afterwards (Playwright), as framework.pdf.

Usage: python build.py <framework.md> <OUT_DIR>
"""
import html
import re
import sys
from pathlib import Path

import markdown

SRC, OUT = Path(sys.argv[1]), Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)

raw = SRC.read_text()


def clean(md: str) -> str:
    """Google Docs export quirks: empty table header rows, escaped bold in cells, list-end comments."""
    md = md.replace("<!-- end list -->", "")
    lines, out = md.splitlines(), []
    i = 0
    while i < len(lines):
        line = lines[i]
        # A table exported as: empty header row, alignment row, then the real header as the first body row.
        if re.match(r"^\|(\s*\|)+\s*$", line) and i + 2 < len(lines) and re.match(r"^\|\s*:?-", lines[i + 1]):
            header = lines[i + 2].replace("\\*\\*", "")
            ncols = header.count("|") - 1
            out.append(header)
            out.append("|" + "|".join([" --- "] * ncols) + "|")
            i += 3
            continue
        line = line.replace("\\*\\*", "**")
        if line.startswith("|"):
            # Links in table cells come out of the export escaped (\\[text\\](url)) and printed as raw text.
            line = re.sub(r"\\\[\s*((?:[^\]\\]|\\[^\[\]])+?)\s*\\\]\(", r"[\1](", line)
        out.append(line)
        i += 1
    md = "\n".join(out)
    # "ATT\\&CK" and "ATT\\\\\\&CK" from the export: the backslashes printed on the page.
    md = re.sub(r"\\+&", "&", md)
    # Bold headings: "## **Title**" -> "## Title".
    md = re.sub(r"(?m)^(#{1,6}) \*\*(.+?)\*\*\s*$", r"\1 \2", md)
    # Two-space list indents from the export.
    md = re.sub(r"(?m)^  - ", "- ", md)
    md = re.sub(r"\n{3,}", "\n\n", md)
    return md.strip() + "\n"


md = clean(raw)
(OUT / "framework.md").write_text(md)

title = re.search(r"(?m)^# (.+)$", md).group(1)
body_md = re.sub(r"(?m)^# .+\n", "", md, count=1)
meta = re.search(r"(?m)^(Version .+)$", body_md)
if meta:
    body_md = body_md.replace(meta.group(0) + "\n", "", 1)

conv = markdown.Markdown(extensions=["tables", "toc", "sane_lists"],
                         extension_configs={"toc": {"toc_depth": "2-3", "permalink": False}})
body = conv.convert(body_md)
toc_tokens = conv.toc_tokens

# Requirement IDs get their own anchor, so a link can point at one requirement (for example #X3.01).
body = re.sub(r"<td>([A-Z]\d+\.(?:\d{2}|x\d))</td>", lambda m: f'<td id="{m.group(1)}" class="rid">{m.group(1)}</td>', body)
# External links open in a new tab.
body = re.sub(r'<a href="(https?://)', r'<a target="_blank" rel="noopener" href="\1', body)
# Tables scroll sideways on a phone instead of widening the page.
body = body.replace("<table>", '<div class="tw"><table>').replace("</table>", "</table></div>")


def toc_html(tokens) -> str:
    items = []
    for t in tokens:
        kids = toc_html(t["children"]) if t["children"] else ""
        items.append(f'<li><a href="#{t["id"]}">{html.escape(t["name"])}</a>{kids}</li>')
    return "<ul>" + "".join(items) + "</ul>"


toc = toc_html(toc_tokens)
n_req = len(re.findall(r'class="rid"', body))
desc = ("A free, modular RFP question bank for buying AI SOC, agentic SOC and SOC automation products: "
        f"{n_req} requirements with IDs, priorities and evidence levels, plus an evaluation method. Version 0.9, public draft.")

page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)} · AI in the SOC</title>
<meta name="description" content="{html.escape(desc)}">
<link rel="canonical" href="https://aisocnews.com/framework">
<link rel="alternate" type="text/markdown" href="/framework.md" title="Markdown version">
<meta property="og:title" content="{html.escape(title)}">
<meta property="og:description" content="{html.escape(desc)}">
<meta property="og:url" content="https://aisocnews.com/framework">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Geist:wght@400..700&family=Literata:opsz,wght@7..72,400..600&display=swap">
<style>
:root {{
  --font-sans: "Geist", ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif;
  --font-read: "Literata", Georgia, "Times New Roman", serif;
  --bg: #ECEDF3; --card: #FFFFFF; --text: #1a1a2e; --text-2: #3d3a4a; --muted: #65636D; --line: #D9DAE3;
  --accent: #6E56CF; --accent-ink: #5B45B8; --tbc-bg: #FFF4D6; --tbc-ink: #6B4E00;
}}
@media (prefers-color-scheme: dark) {{
  :root {{ --bg: #1A1B1E; --card: #1F2023; --text: #ECEBF0; --text-2: #C9C6D1; --muted: #A09DA8; --line: #34353B;
          --accent: #7B62DD; --accent-ink: #B9A6FF; --tbc-bg: #3A2F12; --tbc-ink: #F2D27A; }}
}}
* {{ box-sizing: border-box; }}
html {{ scroll-behavior: smooth; }}
body {{ margin: 0; background: var(--bg); color: var(--text); font-family: var(--font-sans); font-size: 16px; line-height: 1.55; }}
a {{ color: var(--accent-ink); }}
.mast {{ border-bottom: 1px solid var(--line); background: var(--card); }}
.mast .in {{ max-width: 1200px; margin: 0 auto; padding: 14px 20px; display: flex; flex-wrap: wrap; gap: 8px 20px; align-items: center; justify-content: space-between; }}
.mast .brand {{ font-weight: 650; color: var(--text); text-decoration: none; }}
.mast nav {{ display: flex; flex-wrap: wrap; gap: 6px 18px; font-size: 14px; }}
.mast nav a {{ color: var(--text-2); text-decoration: none; }}
.mast nav a:hover {{ color: var(--accent-ink); text-decoration: underline; }}
.wrap {{ max-width: 1200px; margin: 0 auto; padding: 32px 20px 80px; display: grid; grid-template-columns: 260px minmax(0, 1fr); gap: 40px; }}
@media (max-width: 960px) {{ .wrap {{ grid-template-columns: minmax(0, 1fr); }} .wrap > .toc {{ display: none; }} }}
.toc-m {{ display: none; margin: 0 0 24px; background: var(--card); border: 1px solid var(--line); border-radius: 8px; padding: 12px 16px; font-size: 14px; }}
.toc-m summary {{ cursor: pointer; font-weight: 600; }}
.toc-m ul {{ list-style: none; padding-left: 0; }} .toc-m ul ul {{ padding-left: 12px; }} .toc-m a {{ color: var(--text-2); text-decoration: none; }}
@media (max-width: 960px) {{ .toc-m {{ display: block; }} }}
.toc {{ position: sticky; top: 16px; align-self: start; max-height: calc(100vh - 32px); overflow: auto; font-size: 13.5px; padding-right: 8px; }}
.toc ul {{ list-style: none; margin: 0; padding: 0; }}
.toc ul ul {{ padding-left: 12px; margin: 2px 0 6px; }}
.toc li {{ margin: 3px 0; }}
.toc a {{ color: var(--text-2); text-decoration: none; }}
.toc a:hover {{ color: var(--accent-ink); }}
.toc .label {{ text-transform: uppercase; letter-spacing: .06em; font-size: 11.5px; color: var(--muted); margin: 0 0 8px; }}
main {{ min-width: 0; }}
.hero {{ background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 28px; margin-bottom: 28px; }}
.eyebrow {{ display: inline-block; background: var(--tbc-bg); color: var(--tbc-ink); font-size: 12.5px; font-weight: 600; padding: 3px 10px; border-radius: 999px; margin: 0 0 12px; }}
h1 {{ font-size: clamp(28px, 4vw, 40px); line-height: 1.12; margin: 0 0 12px; letter-spacing: -0.01em; }}
.meta {{ color: var(--muted); font-size: 14px; margin: 0 0 18px; }}
.actions {{ display: flex; flex-wrap: wrap; gap: 10px; }}
.btn {{ display: inline-block; padding: 9px 16px; border-radius: 6px; font-weight: 600; font-size: 14px; text-decoration: none; border: 1px solid var(--line); color: var(--text); background: var(--bg); }}
.btn.primary {{ background: var(--accent); border-color: var(--accent); color: #fff; }}
.btn:hover {{ filter: brightness(1.05); }}
article {{ font-family: var(--font-read); font-size: 17px; line-height: 1.65; color: var(--text); }}
article h2 {{ font-family: var(--font-sans); font-size: 26px; line-height: 1.2; margin: 48px 0 12px; padding-top: 8px; border-top: 1px solid var(--line); }}
article h3 {{ font-family: var(--font-sans); font-size: 19px; margin: 32px 0 8px; }}
article h2, article h3, .rid {{ scroll-margin-top: 16px; }}
article p, article li {{ max-width: 760px; }}
article ul {{ padding-left: 22px; }}
article li {{ margin: 6px 0; }}
.tw {{ overflow-x: auto; margin: 16px 0 24px; border: 1px solid var(--line); border-radius: 8px; background: var(--card); }}
table {{ border-collapse: collapse; width: 100%; font-family: var(--font-sans); font-size: 14px; line-height: 1.45; }}
th, td {{ text-align: left; vertical-align: top; padding: 9px 12px; border-bottom: 1px solid var(--line); }}
th {{ font-weight: 600; color: var(--text-2); background: var(--bg); white-space: nowrap; }}
tr:last-child td {{ border-bottom: 0; }}
td.rid {{ font-variant-numeric: tabular-nums; white-space: nowrap; font-weight: 600; }}
td.rid:target {{ background: var(--tbc-bg); }}
article blockquote {{ margin: 12px 0 20px; padding: 12px 16px; border-left: 3px solid var(--accent); background: var(--card); font-family: var(--font-sans); font-size: 15px; }}
article blockquote p {{ margin: 0; }}
.tbc {{ background: var(--tbc-bg); color: var(--tbc-ink); font-family: var(--font-sans); font-size: 12px; font-weight: 600; padding: 1px 6px; border-radius: 4px; white-space: nowrap; }}
footer {{ max-width: 1200px; margin: 0 auto; padding: 0 20px 40px; color: var(--muted); font-size: 13.5px; }}
@media print {{
  .mast, .toc, .toc-m, .actions {{ display: none; }}
  body {{ background: #fff; color: #000; }}
  .wrap {{ display: block; padding: 0; }}
  .hero {{ border: 0; padding: 0; }}
  .tw {{ overflow: visible; border: 0; }}
  th {{ background: #eee; }}
  tr {{ break-inside: avoid; }}
  article h2 {{ break-after: avoid; }}
  a {{ color: #000; }}
}}
</style>
</head>
<body>
<header class="mast"><div class="in">
  <a class="brand" href="/">AI in the SOC</a>
  <nav aria-label="Site">
    <a href="/">Front page</a>
    <a href="https://cyberfuturists.com/rfp">RFP Builder (beta)</a>
    <a href="https://cyberfuturists.com/research/european-ai-soc-market-guide">European guide</a>
    <a href="/inquiry">Advisory</a>
  </nav>
</div></header>
<div class="wrap">
  <aside class="toc" aria-label="Contents"><p class="label">Contents</p>{toc}</aside>
  <main>
    <section class="hero">
      <p class="eyebrow">Public draft for comment</p>
      <h1>{html.escape(title)}</h1>
      <p class="meta">{html.escape(meta.group(1)) if meta else ''} · {n_req} requirements · Free, no registration · Question bank <a href="#licence-and-credit">CC BY-NC 4.0</a></p>
      <div class="actions">
        <a class="btn primary" href="https://cyberfuturists.com/rfp">Build your RFP from it (beta)</a>
        <a class="btn" href="/framework.pdf" download>Download the PDF</a>
        <a class="btn" href="/framework.md">Markdown</a>
        <a class="btn" href="https://cyberfuturists.com/contact">Send a comment</a>
      </div>
    </section>
    <details class="toc-m"><summary>Contents</summary>{toc}</details>
    <article>
{body}
    </article>
  </main>
</div>
<footer>Published by the Cyberfuturists on aisocnews.com. Written by Oliver Rochford. Question bank: <a href="https://creativecommons.org/licenses/by-nc/4.0/">CC BY-NC 4.0</a>. All other text © 2026 Oliver Rochford, all rights reserved. Items marked TBC are not yet confirmed.</footer>
</body>
</html>
"""
# Mark "(TBC)" as a small badge.
page = page.replace("(TBC)", '<span class="tbc">TBC</span>')
(OUT / "index.html").write_text(page)
print(f"{n_req} requirements, {len(page):,} bytes of HTML, {len(md):,} bytes of Markdown")
