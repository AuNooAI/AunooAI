# Finalize a briefing as written
_2026-10-23 · Briefing desk in the new Explore page (wileytest)_

## What shipped
- A briefing that has been reopened and edited can be finalized again as it stands, with a new
  "Finalize as written" button. The AI is not asked to rewrite anything.
- Two of today's briefings on wileytest were repaired: one had lost its finalized status after a
  hand edit, the other still carried the one-line placeholder from this morning's model failure.

## Why it matters
**Before.** An analyst who reopened a briefing to tidy the summary had one way back to finalized:
"Write with AI". That rewrote the summary, themes and actions from scratch and threw the edit away.
The analyst either kept a draft nobody could share as final, or accepted a text they had not
written.

**Now.** The analyst edits, saves, and clicks "Finalize as written". The briefing is finalized with
exactly the words on screen, and the record shows who finalized it that way and when. "Write with
AI" is still there for a fresh draft, and a briefing the reviewer has held still goes through
"Finalize anyway", which asks for a reason.

**Also worth knowing.** Editing never needed a reopen. On a finalized briefing the Summary tab has
an Edit button, and saving there keeps the briefing finalized. Reopen is for adding or removing
articles and incidents.

Who feels it: the analyst who runs the daily briefing. Readers see no change except that edited
briefings arrive finalized instead of stuck.

## Release notes (copy-ready)
- Briefing desk: a reopened briefing can be finalized as written, without the AI rewriting it.
- The audit trail records who finalized a briefing as written, and when.
- A briefing held by the reviewer still needs a reason before it can be finalized over the findings.

## Demo / walkthrough
Explore → Briefing Desk → open a finalized briefing → "Reopen to edit" → Summary tab → Edit, change
the text, Save → the header now shows "Finalize as written" next to "Write with AI". Click it; the
status chip turns to Finalized and the text is unchanged. Hard refresh once (Ctrl+F5) if the button
does not appear.

## Positioning notes
None that changes the story. This closes a usability gap for the analyst running the desk; it is
not a selling point on its own.

## Limits and what's next
- Only the new Explore page has the button. The older desk still offers only "Write with AI" on a
  reopened draft.
- Live on wileytest only. The code is in the canonical repository; other sites get it with their
  next deploy.
- "Finalize as written" does not run the reviewer. The text is shipped as the analyst left it.
