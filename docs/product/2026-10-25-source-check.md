# Every cited claim checked against the page it cites
_2026-10-25 · Auspex chat answers and the MCP connector on bugfixing; the checker itself is shared by every product_

## What shipped
- A checker that takes a sentence the AI wrote and the page it cites, and answers four questions with text matching alone: does the link point at a real article that is still live, does the title belong to that article, is the quoted passage in the article word for word, and is every number, name and date in the sentence actually in the article.
- Three plain verdicts: **verified** (the quote is in the article), **partial** (the facts are there but no quote was given), **unsupported** (a number, a date, a name or the quote is not in the article, or the title belongs to another article). A page we cannot read is **unreachable**, and anything that could not be checked says so instead of passing.
- Every Auspex chat answer on bugfixing is now checked after it is written, and the verdicts are stored with the answer.
- Two tools on the MCP connector, `check_sources` and `check_page`, so a connected assistant can check its own draft before it replies.
- A permanent record of every check: the page text as we read it, the span we matched, the verdicts, and who did what with them afterwards. Nothing in that record can be edited or deleted.

Added later the same day: a connected assistant can choose which checks run and add its own
patterns (product codes, ticket numbers); each cited page also carries two notes about the
source itself, the outlet's Media Bias/Fact Check record and whether the page reads as
AI-written. Both sit beside the verdict and never change it. The checker also runs on the
Wiley test site, where it read 200 extracted events against their pages in under a minute and
confirmed 209 of 211 quotes word for word.

## Why it matters
Before: each product checked its citations its own way, almost always against our stored headline and an AI-written summary, never against the page. A sentence with a wrong number and a confident citation read as sourced fact. We have shipped three of those this quarter: a phantom figure in a Wiley report, a newsletter line that said the opposite of its source, a briefing that stamped a 2024 guideline with the collection date.

Now: a citation means the page is there, the title is right, and the words and numbers in the sentence are in the body. When that is not so, the checker says which number, which date or which quote is missing, in one sentence a reader can act on. The analyst gets a verdict with a reason, not a score. The buyer gets a record that can be shown: here is the page text at 11:02, here is the span at these offsets, here is the figure in both places.

No model is involved in the check. The text being checked was written by a model, and a second model's opinion of it is not verification. Every verdict is text against a fetched page, costs nothing, and comes out the same every time it is run.

## Release notes (copy-ready) — internal only until the in-loop version ships
- Auspex chat answers are checked against their cited pages after they are written; the verdicts are stored with the answer (bugfixing).
- New MCP tools `check_sources` and `check_page` let a connected assistant verify a draft's citations before replying.
- Verified means the quoted passage is in the article as written; partial means the numbers, names and dates are there but no quote was given; unsupported means something the sentence asserts is not in the page.
- Every check is recorded permanently with the page text it rests on.

## Demo / walkthrough
None in the UI yet. The verdicts are on the message record, not on screen; the in-loop version (strip or flag a failed sentence, show the result under the answer) is the next step. Through the MCP connector: ask the assistant to run `check_sources` on an answer it just gave, or `check_page` on any URL.

## Positioning notes
This is the proof layer under the EU AI Act transparency work and under every report that carries our name: a claim-by-claim record that a customer or an auditor can read without trusting us. It also changes how the writers behave, because only a quoted passage earns "verified", which is the claims-first pattern the saas deep dive already follows.

## Limits and what's next
- The checker records; it does not yet act. On Auspex the answer the reader sees is unchanged. Next: check before the stream closes, remove or flag the sentences that failed, and show the verdicts under the answer.
- Text matching cannot see a flipped verb ("denied" for "confirmed") or a swapped common noun. Such a sentence is never called verified, but it is called partial, not wrong. The remedy is upstream: writers cite passages.
- A missing name now fails the citation (since late on 25 Oct). Names come in several forms, so the matcher accepts short forms ("Novo" for "Novo Nordisk"), hashtags and markdown, but it cannot read across languages: a Czech post that says "Prahy" does not support "Prague".
- Live on bugfixing only. saas has the package and a staging migration, no production wiring. The Wiley events check, the one document type that already cites passages, has not run.
- Measured on the deterministic tests, not on a fortnight of traffic: 213 corrupted sentences and 80 reviewer corrections, zero false verifieds. Numbers from a day's shadow runs over 30 stored documents are in the spec.

Added later the same day: the outlet record comes from the saas trust service and reads
"unchecked" on a site without that link; the AI-written reading is a heuristic over the page's
prose and is a side note, not a judgement of the source.

Settled late on 25 Oct: a quote found in our stored copy of an article is verified, whatever the
live page does today. Whether the link still opens is reported separately, and a customer report
is held when it cites a link that no longer exists (a 404, a "page not found", or a redirect to the
front page). A page that blocks our fetcher or sits behind a paywall does not hold a report, because
a reader can still open it. A name the article does not carry now fails the citation, like a wrong
number. On the day's market briefings this caught, among others, a sentence that credited an Arctic
Wolf press release with two products it never mentions.
