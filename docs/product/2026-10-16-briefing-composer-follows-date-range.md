# The briefing composer now uses the date range you picked
_16 October 2026 · wileytest.aunoo.ai, News Feed page, Briefing Desk tab_

## What shipped
- "Compose today's briefing" now builds from the date range selected at the top of the News Feed page. Before, it always used the last seven days, whatever the selector showed.
- The compose dialog and the button tooltip say which window will be used, so there is no guessing.

## Why it matters
Before: an analyst set the page to 30 days, saw 30 days of incidents and clusters, pressed Compose, and got a briefing drawn from the last seven days without being told. The two views on the same page did not agree. Now: the briefing's articles and emerging topics come from the same window the rest of the page shows. Who feels it: the analyst composing the daily or weekly briefing on wileytest, and the reader whose briefing now covers the period the analyst meant.

## Release notes (copy-ready)
- The Briefing Desk composer follows the News Feed date range selector. 24 hours, 7, 14 and 30 days work as shown; the 3-month view composes from the last 30 days.
- The compose dialog states the window before you start.

## Demo / walkthrough
News Feed page on wileytest.aunoo.ai, set the date range at the top, open the Briefing Desk tab, press "Compose today's briefing". The dialog's second paragraph names the window. Hard refresh once (Ctrl+F5) if the dialog does not show it.

## Positioning notes
None. This makes an existing control apply where a user already expected it to.

## Limits and what's next
- Incidents inside a composed briefing always cover at least the last 14 days, even on the 24-hour or 7-day view. That is unchanged.
- The composer caps at 30 days. A 3-month selection composes from the last 30.
- The "already shared" filter still looks back 7 days regardless of the selector.
- Live on wileytest only. Other sites keep the fixed 7-day window until their UI is rebuilt.
- A compose run with a non-default window was not exercised during the change; the first real use will show it end to end.
