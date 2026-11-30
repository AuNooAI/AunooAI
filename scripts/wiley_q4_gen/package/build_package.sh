#!/bin/bash
# Rebuild the Wiley Horizons Q4 package PDF from the generator's current outputs. No model call.
set -e
G=/home/orochford/tenants/wileytest.aunoo.ai/work/q4_gen/out; P=/home/orochford/wiley-q4-rewrite/package_20261127; PY=/home/orochford/tenants/wileytest.aunoo.ai/.venv/bin/python
$PY $P/ready.py   # stops here unless the brief and all five chapters are final
cd $P; rm -f build/*/*.pdf build/*.pdf 2>/dev/null || true; mkdir -p build/cov build/mid build/f1 build/f2 build/body
for t in "1 attacks_on_expertise" "2 open_science" "3 patent_cliffs" "5 scientific_publishing" "6 us_federal_rd"; do set -- $t; cp $G/t$1/render.pptx chapter_$2.pptx; cp $G/t$1/render.html chapter_$2.html; done
cp $G/brief_rebuild_20261127b/brief.pptx executive_brief.pptx; cp $G/brief_rebuild_20261127b/brief.html executive_brief.html
ex(){ soffice --headless --convert-to "pdf:impress_pdf_Export:{\"PageRange\":{\"type\":\"string\",\"value\":\"$2\"}}" --outdir "$3" "$1" >/dev/null 2>&1; }
soffice --headless --convert-to pdf executive_brief.pptx >/dev/null 2>&1
for c in attacks_on_expertise open_science patent_cliffs scientific_publishing us_federal_rd; do ex chapter_$c.pptx 9-200 build/body; soffice --headless --convert-to pdf chapter_$c.pptx >/dev/null 2>&1; done
ex chapter_scientific_publishing.pptx 1 build/cov; ex chapter_scientific_publishing.pptx 2-7 build/mid
$PY front.py
ex build/front.pptx 1 build/f1; ex build/front.pptx 2 build/f2
pdfunite build/cov/chapter_scientific_publishing.pdf build/f1/front.pdf build/mid/chapter_scientific_publishing.pdf build/f2/front.pdf executive_brief.pdf build/body/chapter_attacks_on_expertise.pdf build/body/chapter_open_science.pdf build/body/chapter_patent_cliffs.pdf build/body/chapter_scientific_publishing.pdf build/body/chapter_us_federal_rd.pdf Wiley_Horizons_Q4_2026_package.pdf
pdfinfo Wiley_Horizons_Q4_2026_package.pdf | grep Pages; ls -la Wiley_Horizons_Q4_2026_package.pdf | awk '{print $5" bytes"}'
