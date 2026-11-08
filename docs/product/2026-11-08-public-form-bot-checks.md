# The public forms now tell a script from a person
_2026-11-08 · aisocnews.com, securingainews.com, exposuremanagementnews.com, cyberfuturists.com_

## What shipped
- The news tip, missing-vendor, trial and data-access forms on the three market sites hold a post that looks like a script instead of mailing it to the editors.
- The Cyberfuturists sign-up does the same: an account that looks like a script is filed as rejected and gets no emails.
- Posts from Tor exit addresses are held on every form, on all four sites. The list of exits refreshes hourly.
- A Held posts tab in Market Monitor shows what was held on each market site, with Release and Delete.
- Cyberfuturists has the same under Admin > Held, for contact messages and sign-ups together.

## Why it matters
Before today, anything posted to these forms landed in the editors' inboxes, and a sign-up with a personal address asked the admin to approve it. On 8 Nov a script working through Tor created two accounts and posted a news tip, each one random letters from a dotted Gmail address. The editors received three mails about nothing, and would have received one for every further post.

Now the forms check five things that a person gets right without noticing and a script gets wrong: a hidden field nobody sees, whether the post comes from a Tor exit, the time between opening the page and sending, whether the text is random letters, and whether the address is a Gmail inbox written with extra dots. A post that fails is kept for the record and never mailed. The sender sees the same "thanks" as everyone else, so a script has nothing to adjust to. The editors see only real tips and requests. The admin sees only real accounts waiting for approval.

Nothing changes for a person using the forms. The fields look the same and the answer is the same.

## Release notes (copy-ready)
- The public forms on the market sites and the Cyberfuturists sign-up now filter automated posts, and posts from Tor, before they reach us. Real tips, vendor requests and sign-ups are unaffected.

## Demo / walkthrough
Explore > Market Monitor > Held posts. Each row says when it came in, which form, why it was held, who sent it and what it said. Release sends it on to the editors as if it had never been held; Delete removes it.

On cyberfuturists.com: Admin > Held. Releasing a sign-up sends the person their confirmation link and moves the account to Accounts, waiting for approval if the address is a personal one.

## Positioning notes
None. This is hygiene, not a feature to sell.

## Limits and what's next
- The checks are rules, not a model. A script that fills the form with real-looking words, waits five seconds, uses a company address and does not come through Tor gets through.
- Reading the sites over Tor still works. Only the forms treat a Tor address as a script, and a person on Tor sees the same "thanks" while nothing is mailed.
- Releasing a Cyberfuturists sign-up sends the confirmation link only then, so the person may be confused by a mail arriving hours after they signed up.
- For the first hour after a deploy, visitors on a cached copy of the page post without the timing field and are held too. Worth a look at the held rows once, then not again.
