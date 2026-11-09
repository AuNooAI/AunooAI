# The AI SOC RFP Framework reads like a person wrote it, and the missing sections are back
_9 November 2026 · aisocnews.com/framework, its PDF, and the AI SOC RFP Buddy at cyberfuturists.com/rfp_

## What shipped
- Every sentence on the framework page now says who does what. Oliver read the page, flagged the sentences that did not, and the whole document was read and rewritten line by line: the overview, the evaluation method, the gates, the scoring notes, the module notes and 32 of the 216 requirement rows.
- Six sections that had dropped out of the page on 8 November are back: the review of existing RFP templates and what each lacks, why replaying old alerts misleads, the detail on running attack emulations, why the scoring weights are set as they are, the market conditions behind the requirements, and the full list of sources.
- The RFP Buddy's question bank matches the page word for word. Twelve evaluation-commitment rows (E1) had carried an older text since 6 November; they now match.

## Why it matters
A buyer reads this page to decide how to run a procurement. Sentences such as "Evidence requirements follow the autonomy the buyer grants" or "Confidence scores are calibrated by band" made the reader stop and translate. The page now says "The more a product is allowed to do on its own, the more the buyer has to test" and "each band is checked against how often its verdicts turned out right." The requirements vendors answer got the same treatment, so a vendor reading X8.05 now sees "When a source rate-limits or an integration fails, do not carry on to a verdict as if nothing happened" rather than an abstract instruction about silent degradation.

The restored sections carry the argument for the method. Without "Existing templates and their gaps" the page asserted that current RFP checklists miss things without showing which checklists or what they miss. Without "Market conditions" the reader had no reason given for requirements such as the reference customer who relied on the product during a live incident, or the contract terms that survive an acquisition. Without the sources list, none of the figures could be checked.

For a vendor filling in the Buddy, the twelve E1 commitments now ask for the same things the published framework asks for. Before today a vendor could read one text on the page and answer a different one in the portal.

## Release notes (copy-ready)
- The framework page has been rewritten in plain sentences throughout. Requirement IDs, priorities, evidence codes and scoring criteria are unchanged, so existing RFPs and responses still map.
- Restored: Existing templates and their gaps, the reasons historical replay misleads, adversary emulation guidance, the reasoning behind the default weights, Market conditions to plan for, and Sources.
- The RFP Buddy's requirement text now matches the published framework for all 216 requirements, including the twelve E1 evaluation commitments.
- The PDF at aisocnews.com/framework/framework.pdf reflects all of the above.

## Demo / walkthrough
Open aisocnews.com/framework. The Overview's five design decisions are the first thing to read. Then "Existing templates and their gaps", which is new to anyone who saw the page after 8 November, and "Market conditions to plan for" near the end. In the Buddy, build any RFP and open module E1 in the preview: the twelve commitments read as the page does.

## Positioning notes
The page is now readable by a CISO or procurement lead who has not followed the AI SOC market, which is who it is for. The templates table also states plainly what Gartner, IDC, ASEF, Kurien's 70 questions and the vendor guides each contribute and lack, so the framework's claim to fill a gap is shown rather than asserted.

## Limits and what's next
- The Material reviewed table leaves out one paper the 4 November text listed, Reasoning Meets Reliability, because the page is not to mention its sponsor. The sources paragraph still names only When Marketing Fails.
- Kurien's guide is described without the "13 areas" count, which could not be verified.
- Twelve of the source links return 403 to automated fetches (Medium, Gartner, IDC and others) and one timed out. They worked when the 4 November text was written and look blocked rather than dead, but they were not clicked by hand today.
- The pre-publication to-do list from the 4 November text (Forrester, Omdia, KuppingerCole and SANS material not yet reviewed; Gartner and Latio not read in full) is not on the page. Those reviews are still outstanding.
- The Buddy's portal still does not validate answers, and the Excel export carries values rather than formulas, as noted on 8 November.
