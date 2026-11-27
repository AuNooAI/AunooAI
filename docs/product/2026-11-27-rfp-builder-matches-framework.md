# RFP Builder now matches the published framework
_27 November 2026 · cyberfuturists.com, the AI SOC RFP Builder at /rfp_

## What shipped
- The builder has the seventh acceptance gate, on action controls.
- All seven gates use the wording published on the framework page.
- Six evaluation commitments (E1.02, E1.03, E1.06, E1.07, E1.09, E1.11) ask for both documentation and proof in the buyer's evaluation.
- E1.07, on repeat runs with the same input, is a must-have where it applies.

## Why it matters
The framework page says the builder's requirements, weights and gates match it. They did not. A
buyer who read seven gates on the page got six in the RFP, and the missing one tests whether
approval, permission and protected-asset limits hold under attack. A buyer whose product takes
response actions now gets that gate. Buyers of investigation-only products do not, because it
applies only when the RFP includes response (A4) or exposure remediation (A11).

Vendors see the change too. The six evaluation commitments used to ask for a document, and they now
ask for a document and a result from the buyer's evaluation.

## Release notes (copy-ready)
- The RFP Builder includes gate 7, action controls, for RFPs that cover response or remediation.
- Gate wording in the builder matches the framework page.
- Six evaluation commitments now ask for documentation and evaluation evidence.

## Demo / walkthrough
Open an RFP in the builder with scenario S2 and go to the "Gates and weights" step: the list ends
with gate 7. Switch to scenario S1 and gate 7 disappears. Add A11 as an optional module and it returns.

## Positioning notes
None. This closes a gap between two of our own pages.

## Limits and what's next
- Evaluations closed before 27 November 2026 are not judged on gate 7 or E1.07.
- Evaluations still open on a saved RFP that includes A4 or A11 now show gate 7 as "not run", and the buyer has to run it before closing.
- The framework still lists as an open question whether gate 7 should apply automatically or at the buyer's choice.
- We have not viewed the gates step in a browser with a real saved RFP; the logic was tested against the built page.
