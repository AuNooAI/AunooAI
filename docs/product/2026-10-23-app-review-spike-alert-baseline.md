# App-review spike alerts now measure against the weeks we actually hold

_2026-10-23 · Brand Watcher alerts on app-store reviews (Oviva)_

## What shipped

- The "surge in 1-2 star app reviews" alert compares this week with the weeks of reviews we have collected, not with a fixed eight-week span that may be mostly empty.
- The alert stays silent until at least two weeks of review history exist for the app.
- When the history is shorter than eight weeks, the alert says so: "about 4.1 a week over the 2.4 weeks of reviews collected so far".
- Oviva's alert emails go to the two Oviva account addresses only.

## Why it matters

**Three alerts on Oviva said competitors' apps were being hit by a wave of bad reviews. None of them were.** Review collection started on 14 October and the first fetch reached back about two and a half weeks. The alert spread those weeks' bad reviews across eight, which made a normal week look like a doubling. An analyst reading "5 this week against 1.2 a week" would reasonably go looking for a bad release. The honest figure was 5 against about 4, and the complaints behind it (Noom's rewards programme) had been building for a fortnight.

**Now the alert uses the history it has and says how much that is.** Re-run on every Oviva brand today, no app fires. The rule still catches a real jump: once an app has eight weeks of reviews, the comparison is the same as before.

## Release notes (copy-ready)

- App-review spike alerts measure against the weeks of reviews collected, and state that span in the alert.
- No spike alert fires until an app has two weeks of review history.

## Demo / walkthrough

Oviva, Brand Watcher, Alerts: the Noom entries of 14 and 23 October are the ones the old rule raised. The next app-review spike alert will carry the "weeks of reviews collected so far" wording when the history is short.

## Positioning notes

None. This corrects a false signal rather than adding one; the story stays "reviews are in scope for adverse-media screening".

## Limits and what's next

- Google Play reviews carry the country of the store listing we read (GB for Oviva's competitors), not where the reviewer lives. The texts are global English. Do not read them as UK sentiment.
- Google Play reviews never show a developer reply, because the data source has no such field. App Store reviews do.
- Only Oviva collects app-store reviews today. Other sites pick the fix up when they add apps.
- The scraper's access token expired for about two and a half hours on 21 October and recovered on its own; the daily runs since have landed normally.
