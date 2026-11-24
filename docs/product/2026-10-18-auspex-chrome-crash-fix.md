# Auspex works again in current Chrome
_18 Oct 2026 · Auspex assistant and the redesigned pages, bugfixing only_

## What shipped
- Asking Auspex a question no longer crashes the panel in the current version of Chrome.
- If part of a redesigned page fails, only that part shows an error with a Reload button. The rest of the page keeps working.

## Why it matters
**Auspex in current Chrome.** Before the fix, in the newest Chrome, the panel crashed as soon as an answer started to arrive. The answer was still written and saved, but the user couldn't read it without reloading. Anyone on an up-to-date Chrome hit this on every question, so the assistant was unusable for them. Older browsers worked, which is why it slipped through our testing.

**Contained errors.** Before, an error anywhere on a redesigned page could blank the whole page. Now an error in the Auspex panel or in the page content stays in that area. The user sees an error card with a Reload button and keeps the rest of the page. Each error is also logged in the browser console with the place it happened. That log is how we found this bug on its first report.

## Release notes (copy-ready)
- Fixed: Auspex crashed when sending a message in the latest Chrome.
- Improved: if part of a page fails, that part shows an error with a Reload button instead of the whole page going blank.

## Demo / walkthrough
1. Open Explore → Market Monitor.
2. Click the Auspex button at the bottom right.
3. Pick a topic and type a question. Press Enter.
4. The answer streams in, and the panel scrolls with it.

## Positioning notes
None. This is a fix to a new page, not a capability to position.

## Limits and what's next
- Only bugfixing serves the redesigned pages, so only bugfixing has the fix. Other customer sites still use the old Auspex, which never had this bug.
- Our automated browser tests run an older Chromium. They would not catch the next change like this one. Testing in an up-to-date Chrome before rolling the redesign out to other sites would close that gap.
- The error card covers the page content and the Auspex panel. The topic setup wizard and the side menu sit outside both, so an error there can still blank the page.
