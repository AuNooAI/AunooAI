# AI SOC RFP Buddy: an AI helper for your RFP, shared RFPs and an NDA
_7 November 2026 · cyberfuturists.com/rfp, the RFP Builder beta, now called the AI SOC RFP Buddy_

## What shipped
- You can edit, remove and add requirements, and the Word RFP lists what you removed and why.
- The RFP Buddy is an AI helper on three tabs. It suggests requirements, weights and test settings, and vendors to invite, and it drafts emails to vendors.
- A two-way NDA protects your RFP, the vendors' answers and the Cyberfuturists builder.
- You can share an RFP with colleagues by giving them a join code.
- Each vendor's headquarters country shows when you choose who to invite.
- Hovering over an evidence code or a priority button explains it.
- Every tab has suggested reading from the framework paper's sources.

## Why it matters

**Editing requirements.** Before, buyers got the framework's requirements as a fixed set. Now they can make the RFP fit their own situation. A must-have needs a reason before it can be removed, and the reason goes into the Word RFP. Approvers can then see what changed from the framework and why.

**The RFP Buddy.** Buyers ask in plain words, for example "What should we ask about identity and access?", "Do these weights fit our priorities?", "Are there any French vendors?" or "Draft a reminder to the vendors who have not answered".
- **What it reads:** the RFP as it stands, the documents and instructions you add, and, only when the question needs it, the aisocnews.com data on about 100 AI SOC vendors.
- **Checks:** our own code checks every suggestion before you see it. A suggestion that points at a requirement not in your RFP, or weights that do not add up to 100, never reach you.
- **Plain writing:** the text follows Simplified Technical English, the plain-writing standard used for technical manuals, and we check it for the usual signs of AI writing.
- **You decide:** nothing changes until you press Accept, and nothing is sent to a vendor. Email drafts are for you to copy or open in your own email.

**NDA.** Buyers share unreleased plans, and vendors share prices and product details. Both now accept a short NDA before they see anything. Either side can enforce it against the other.

**Shared RFPs.** Before, only the person who started an RFP could open it. Most RFPs have several authors: security, procurement and the architect. Now the owner presses Share and gives colleagues a code. The colleagues then work on the same RFP, and nobody's saves overwrite anyone else's.

**Headquarters country.** Buyers with data-residency or sovereignty rules can see where each vendor is based while they choose who to invite. We have a country for 105 of the 106 vendors.

**Hover help.** "DOC, REF" or "M" meant nothing to a new buyer. Now each one explains itself, for example "DOC: Documentation, contract text or a certification. Evidence level 2 of 5."

## Release notes (copy-ready)
- The RFP Builder is now the AI SOC RFP Buddy.
- Edit, remove or add any requirement. The Word RFP lists removed requirements with your reasons.
- Ask the RFP Buddy on the Requirements, Gates and weights, and Vendor portal tabs. It suggests changes with sources, and you accept or ignore each one.
- Add your own documents and instructions so the RFP Buddy answers for your situation.
- Share an RFP: press Share, make a join code, and give it to a colleague. The colleague enters it on Your RFPs.
- Buyers and vendors accept a short mutual NDA before they see an RFP.
- Vendor cards and the invitations table show each vendor's headquarters country.
- Hover over an evidence code (VC, DOC, DEMO, REF, POC) or a priority (M, O) to see what it means.
- Fixed: New RFP sometimes did nothing in browsers that block pop-ups.

## Demo / walkthrough
1. Sign in and go to cyberfuturists.com/rfp. Press **New RFP** and accept the NDA.
2. **Requirements tab:** hover over a DOC or M to see what it means. Press the pencil icon on a row to edit it, or **Add a requirement**.
3. Still on Requirements, type "What should we ask about identity and access?" in **Ask the RFP Buddy**. Accept one suggestion and watch it appear in the table.
4. **Gates and weights tab:** ask "Do these weights fit our priorities?" and accept a weights suggestion. Its reason prints in the Word RFP.
5. **Vendor portal tab:** ask "Are there any French vendors?" and note the HQ labels on the cards.
6. Press **Share** in the top bar, then **Make a join code**. A second account enters the code under **Join a colleague's RFP with a code** on Your RFPs.
7. Export the **RFP document** and look at the appendix of removed requirements.

## Positioning notes
- **An RFP template vs. this:** a template gives you questions. The RFP Buddy also changes them to fit your scenario, checks the weights and helps you work with vendors, using live market data and not a model's memory.
- **"Can we trust what the AI wrote?":** the model never checks its own work. Code checks every suggestion, the buyer accepts each one by hand, and sources come with the answer.
- **"Our RFP is confidential":** an NDA is in place before anyone sees anything, and the AI runs on AWS Bedrock. The documents card says so.

## Limits and what's next
- **Beta limits:**
  - The RFP Buddy answers 20 questions per account per day.
  - An answer takes about 20 seconds; long requirement reviews took up to two minutes in testing.
  - Documents are limited to 8 per RFP, 15 MB each.
- **Email:** the RFP Buddy does not send email. It drafts it.
- **Shared RFPs:**
  - Two people cannot edit at the same moment. If a colleague saved first, you are asked to reload, and edits made since your last save are lost.
  - Vendor invitations from a colleague still come from the owner's name and count against the owner's daily limit.
- **Not tested live:** a second person joining on the live site, because that emails the owner.
- **NDA:** the text is a plain-English draft and needs a lawyer's review before anyone relies on it. It still says "AI assistant". Changing it means a new version that everyone accepts again.
- **Data gaps:** NextSOC has no headquarters country yet.
- **Reading list:** it links to the paper's outside sources only, because the paper itself is not published yet.
- **Model:** Opus 5.5 gave the most thorough answers in our comparison. Sonnet 5.5 came close at about a third of the cost, and moving to it needs engineering work first.
