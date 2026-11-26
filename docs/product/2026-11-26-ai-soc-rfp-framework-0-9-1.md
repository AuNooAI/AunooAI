# AI SOC RFP framework 0.9.1 and a plainer RFP Builder
_26 November 2026 · aisocnews.com/framework, the RFP Builder at cyberfuturists.com/rfp, and the Security Budget Calculator header_

## What shipped
- Version 0.9.1 of the AI SOC RFP framework, with 17 requirements reworded in plainer language.
- Shorter, clearer text in the RFP Builder, which is called RFP Builder again. RFP Buddy is its AI assistant.
- A one-line header on the Security Budget Calculator, with a card showing how much data sits behind the page.

## Why it matters
**Framework.** Vendors answer each requirement in writing and buyers test against it, so a vague
row costs both sides time. X1.01 used to read "Place each capability on the autonomy levels above
and state what has to be shown before it moves up a level." It now reads "List each capability, its
autonomy level (0 to 4) and the evidence required to raise that level." Sixteen other rows got the
same treatment. The notes above each module table now open by saying what the module asks for.

**Three rows changed in substance.** X8.05 used to tell the product not to carry on as if nothing
had happened when a data source failed. It now asks the product to record the failure and the
evidence the investigation is missing, which a buyer can test. E1.12 asks the vendor to accept that
untested requirements are reported and keep their weight. K1.10 now covers a rise in the vendor's
AI infrastructure costs, where it used to say "change".

**Builder.** The page had two names. A buyer now sees "RFP Builder" for the product and "RFP Buddy"
only for the assistant. The assistant's introduction says in one sentence that it sends the RFP and
the buyer's documents to an AI model hosted on AWS Bedrock.

**Calculator.** The header said two things; it now says one: "See what an industry typically spends
on security."

## Release notes (copy-ready)
- AI SOC RFP framework 0.9.1: 17 requirements reworded in plainer language. X8.05, E1.12 and K1.10 also change what the vendor is asked for. Requirement IDs are unchanged.
- The RFP Builder uses the 0.9.1 question bank. An RFP saved on 0.9.0 opens with a notice to check its requirements.

## Demo / walkthrough
- aisocnews.com/framework: the line under the title shows 0.9.1 and the new date. "Releases and comments" lists the 17 rows.
- cyberfuturists.com/rfp, Step 1: the hint under the scenario list says what the common modules cover.
- cyberfuturists.com/research/security-budget-calculator: the header and its card.

## Positioning notes
None. This is an editing release of existing free material.

## Limits and what's next
- The framework's own rule puts a change of meaning in a minor release. These three went out in a patch release, by Oliver's decision, while the framework is a public draft.
- Vendors who drafted answers against 0.9.0 should re-read X8.05, E1.12 and K1.10.
- The builder was not re-checked signed in, and the invitation emails were not reviewed.
- The comment period still closes on 7 December 2026.
