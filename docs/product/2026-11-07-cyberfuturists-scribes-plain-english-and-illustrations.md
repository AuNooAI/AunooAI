# Ambient scribes report in plain English, illustrated page headers, clearer RFP Builder text
_7 November 2026 · cyberfuturists.com: the ambient scribes report and its PDF, six page headers, the home page header and /rfp_

## What shipped
- We rewrote the free ambient scribes report in plain English, section by section, including the claims table and timeline.
- The downloadable PDF was rebuilt from the new text.
- Six page headers now carry an illustration: For vendors, For security leaders, Advisory, Speaking, About, and the vendor portal.
- The RFP Builder card and the /rfp page now say in one sentence what the product does.
- The home page now opens with "Data-driven boutique research and advisory firm…", which puts the firm's main claim first.

## Why it matters
**The report.** The first published version used trade shorthand, such as "payers", "coding uplift", "downcoding" and "agentic", and its headings named topics without stating findings. A buyer had to translate it before they could use it. Now each heading states the finding as a full sentence, and the body uses common words: insurers, higher billing, automated. The readers who gain are hospital buyers, investors and vendors, who are not billing specialists. While editing, we also corrected a few points. Norway has an open tender, not a deployment. Two accuracy comparisons that read as one are now described as separate. One unsupported vendor claim is gone.

**The PDF.** The PDF was out of date once the web text changed. It is now built from the same text by a script, so the next edit can produce a matching PDF in one step.

**The page headers.** The headers were text only and looked alike from page to page. Each now has its own drawing from the 2026 landing-page design, so a visitor can tell the pages apart at a glance. On phones the drawing appears smaller, above the heading.

**The home page header.** The old text described the firm first and added "Our research is data-driven and transparent" as a second sentence. Now "data-driven" leads, and the text is one sentence. The same sentence shows in search results and link previews.

**The RFP Builder text.** The card now reads "Manage the entire RFP process end to end, from vendor shortlisting to response evaluation, based on our public AI SOC RFP framework." It tells a security leader the scope of the tool before they click.

## Release notes (copy-ready)
- The ambient scribes report has been revised for plain reading. Headings now state each finding, and billing and regulatory terms are written out in everyday words.
- The ambient scribes PDF now matches the web version.
- Page headers across the site now have illustrations.
- The home page now describes Cyberfuturists as a "data-driven boutique research and advisory firm for cybersecurity, AI and European sovereign technology".
- The RFP Builder card and the /rfp page describe the full process: shortlisting vendors, then evaluating responses, based on our public AI SOC RFP framework.

## Demo / walkthrough
- **Report:** open cyberfuturists.com/research/ambient-scribes and read the headings in order. Each one states its finding. Use the download button for the PDF.
- **Illustrations:** open /commissioned-research, /end-users, /advisory, /speaking and /about on a desktop, then on a phone. Vendors who sign in see the spiral at /vendor-submission.
- **RFP Builder:** see the RFP Builder card on the home page, and the intro at /rfp.

## Positioning notes
The report is the free sample of our independent research. If the sample needs translating, buyers will expect the paid work to need it too, so plain reading is part of the pitch. The illustrations bring the live site in line with the 2026 landing-page design.

## Limits and what's next
- **The vendor portal page** needs a vendor login. We checked the spiral's placement on a public page that uses the same header layout, but nobody has yet viewed it signed in.
- **On Advisory and Speaking,** the paragraph under the title runs a little wider than in the Figma design.
- **On phones,** the lighthouse's light beam is cut short on the right, as it is in the Figma frame.
- **Rebuilding the PDF** needs a working folder holding two Python libraries (markdown and pypdf). The script does not set this up itself.
