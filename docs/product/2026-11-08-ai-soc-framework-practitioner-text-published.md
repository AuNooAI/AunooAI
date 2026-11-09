# The AI SOC RFP Framework, rewritten for SOC practitioners and published
_8 November 2026 · aisocnews.com/framework and the RFP Buddy on cyberfuturists.com_

## What shipped
- The framework page now reads as a reference written for people who run a SOC, in their own terms: true positives, false negatives, auto-close, shadow mode, adversary emulation, blast radius, go-live.
- An overview states the five design decisions the framework rests on, and a module structure section shows how the 25 modules fit together.
- A new table shows which requirements feed each scoring criterion, so a buyer can see why a score moved.
- The RFP builder has its own section describing the six steps of the beta, the vendor response portal and the Word and Excel exports.
- An open-questions list says where comments would help most before version 1.0.
- Two requirement rows read more clearly: A1.02 separates its three verdict states with semicolons, and the DEMO evidence code now says the demonstration runs on the vendor's own data, not the buyer's.
- The scoring section explains where the EU regulated buyer's 10 per cent for governance comes from, and why two scenarios share one set of weights.
- The A8 use-case packs explain how their IDs work when a buyer picks several packs, and how they count toward the 216 requirements.
- The RFP Buddy's question bank matches the published page.

## Why it matters
Before today the page was written for a reader who needed SOC concepts explained, and SOC managers reading it said it did not sound like them. A buyer who does not trust the voice does not trust the method. The page now assumes the reader knows alerts, triage and SIEM work, and spends its words on what they do not know: how to test an AI product and what to put in the contract.

Buyers can now see the mechanics of the score. The criterion table says, for example, that A1.02, A1.04 and A1.05 feed decision quality and the rest of A1 feeds investigation quality, and which assignments are still provisional. The EU weight tables come with the explanation of where the governance points were taken from, so a buyer in a regulated sector does not have to work it out by subtraction.

Anyone building an RFP with the Buddy sees the same requirement text as the page. The two rows that had drifted are aligned, and the AI helper inside the Buddy was restarted so it reads the same text.

## Release notes (copy-ready)
- Framework page rewritten in SOC practitioners' terms; requirements, gates and weights unchanged.
- New: overview with design decisions, module structure, criterion-to-requirement table, RFP builder steps, open questions for version 1.0.
- A8 pack IDs and the 216 count explained; conditional priorities ("M when a region is set") defined.
- A1.02 and the DEMO evidence code reworded for clarity, on the page and in the RFP Buddy.
- The page credits Anton Chuvakin as co-author of When Marketing Fails and states that he had no part in the framework.

## Demo / walkthrough
Open aisocnews.com/framework. The Overview and Module structure are at the top; Scoring holds the three weight tables and the new criterion table; the RFP builder section sits above the question bank. The PDF at aisocnews.com/framework.pdf is the same text. On cyberfuturists.com, Admin > Framework editor shows the draft and live versions as identical.

## Positioning notes
The reference register puts the framework alongside the two related frameworks it names, the AI SecOps Evaluation Framework and Jessen Kurien's 70-question guide, rather than reading as an essay about them. The criterion table and the open questions are the parts a procurement team can argue with, which is what a framework open for comment needs.

## Limits and what's next
- The question bank is not yet published as data. The page says JSON and YAML with a schema are planned for version 1.0; nothing serves them today.
- The RFP Buddy is in beta. The page describes the six steps that exist and does not promise field validation in the portal or formula-driven score ranges in the Excel export, because neither is built.
- The Cribl acquisition example that illustrated contract risk on a change of ownership dropped out with the rewrite. It can be put back in the pricing section if wanted.
- The sources paragraph names one paper. Other background work is not listed.
