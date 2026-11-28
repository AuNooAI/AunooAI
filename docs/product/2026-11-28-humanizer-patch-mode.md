# Humanizer: fix the flagged sentence, leave the rest alone
_28 November 2026 · the AI-writing clean-up step behind our reports, and one correction to the Cyberfuturists ambient scribes report_

**Audience note.** Almost all of this is internal. The clean-up step has no screen of its own, and
customers see only its effect on report wording. The one public change is two text files on
cyberfuturists.com. This note is not for external distribution.

## What shipped

- A second way for the humanizer to clean up text. It changes one flagged sentence at a time, and code
  checks every change before it is kept.
- The Wiley executive letter now uses this new way on seven sites: bugfixing, aisecurity, ctem, dalet,
  jabra, wbm and wileytest. Everything else still uses the full rewrite.
- The ambient scribes report's two machine-readable text files no longer claim a writing standard the
  report stopped following on 7 November.

## Why it matters

**Before.** The humanizer handed a whole text to an AI model and took back whatever it wrote. That removes
most AI-sounding phrasing, but the model is free to touch any sentence. On our own signal reports it
stripped every bold label, 18 on one report. On the stored Wiley letter it reworded the whole letter and
removed none of the six things it was sent to fix, because all six were the letter's own section headers.
Any text it changes also has to go back through the fact checks.

**Now.** In the new mode the tool that spots AI-sounding phrases picks the sentence, a model offers up to
three replacements, and code decides. A replacement is kept only if the phrase is gone and every figure,
name, quotation, link, hedge ("may", "about", "median") and attribution ("the company claims") is still
there. No model judges another model's work.

**Who feels it.** Analysts and reviewers of the Wiley letter: a letter that is already clean is left
exactly as written, and a change can no longer move a number or drop a "may". On six stored reports the new
mode changed no figure, quotation or link and removed no bold label.

**What it costs.** It removes fewer flagged phrases than the full rewrite: about a quarter on our signal
reports (36 down to 27 on one, where the rewrite reached 6). The rest were formatting, which it leaves
alone on purpose. It also makes more, smaller model calls: 2 to 9 per report against one.

## Release notes (internal only)

- New humanizer mode that edits one sentence at a time and keeps an edit only if a code check passes.
- The Wiley executive letter uses it on bugfixing, wileytest, wbm, aisecurity, ctem, dalet and jabra. All
  seven were restarted on 28 November between 20:21 and 20:38.
- `HUMANIZE_MODE=patch` or `rewrite` in a site's settings chooses the mode for everything.
- cyberfuturists.com: removed an out-of-date writing-standard line from the ambient scribes report's two
  markdown files.

## Demo / walkthrough

None. There is no screen for this. The effect shows in the wording of the next Wiley bundle built on
wileytest.

## Positioning notes

None for customers. Internally it fits the rule we already hold for source checking: a model may find a
problem, and code decides whether the fix is acceptable.

## Limits and what's next

- **It cannot judge how a sentence reads.** Of 28 changes we read, one was clumsier than the original
  ("emphasizes services" became "points out services"). The code check keeps facts safe; it does not
  guarantee good prose.
- **It has not yet run on a freshly written executive letter.** The stored letter was already clean. The
  next bundle build is the first real test.
- **Formatting is out of scope.** Bold labels, heading capitalisation and lists of three stay as written.
  Use the full rewrite when those need to change.
- **Stopped sites do not have it.** Thirteen switched-off sites need the same change when they come back.
- **The detector over-counts on cited reports.** It flags words inside source links and our bold evidence
  labels, so a clean report can look bad on the raw count. Teaching it to skip both is the obvious next
  step.
- **Three pages still carry the old writing-standard sentence**: the ambient scribes report page, its
  explorer and its preview. The PDF has not been checked.
- **A mistake to learn from.** The first review of the ambient scribes report was done on an out-of-date
  copy, so its style suggestions did not apply to the live report. Nothing was changed on the strength of
  it.
