# Keywords mean what you typed, every matching article is read, and the host stopped crawling
_2026-10-12 · News collection from the firehose on bugfixing.aunoo.ai; every monolith site's CPU use; the public aisocnews.com page_

## What shipped
- A keyword written as two groups joined with `+`, such as "(president | prime minister) + (ceasefire | sanctions)", now asks the news firehose for articles that match one word from each group. Until today it asked for any article that mentioned any of the words.
- No keyword is refused for being broad any more. The collector reads every page a keyword matches, up to 140 pages a run and eleven runs a cycle, so the four keywords whose windows had been stuck since 2 and 3 Oct catch up.
- aisocnews.com serves every page from a cached copy, refreshed in the background. A view that had not been opened for ten minutes used to be rebuilt in front of the visitor, which took 7 to 13 seconds.
- Every site answers quickly again. The relevance models that score incoming articles were each allowed 14 CPU threads per site; capped at 2, the host went from a load of 11 to 13 to under 3 with no change in how fast an article is scored.
- The aisocnews.com piece on the agentic SOC now says 7AI's 130 million dollar Series A was the largest in the AI SOC market, not the largest a cybersecurity company has raised. The previous text is kept as a revision.

## Why it matters
**Grouped keywords.** The Geopolitical Hotspots topic has a keyword that pairs heads of government with events: a president or minister, together with a warning, a summit, a ceasefire or sanctions. The firehose received it as a flat list of words, so every article naming a president qualified. That keyword alone brought 14,587 articles in five days, and the relevance step then had to throw most of them away at a cost per article. The analyst who wrote the keyword now gets what they asked for: 28 president-plus-event pairs, sent exactly as the firehose can read them. Two of the site's 561 keywords change what they fetch; the other 559 send the same request as before.

**Full coverage.** Since 7 Oct the collector has read every page of a keyword's results instead of the first three. That is the behaviour Oliver wants: a sample silently decides what the customer never sees. Two things stopped it working. A window that had fallen behind could not catch up, because the firehose pages newest first and the collector had to read through newer rows before reaching the window, with a budget of 12 pages a run. And a guard refused the bare keyword "AI" because it still had rows after 20 pages in a day. The budget is now large enough to drain a stale window in one cycle and the guard is off. Measured on the firehose: about 33,000 articles a weekday, of which this site already takes in 92 per cent (30,508 of 33,072 on 9 Oct), so the change adds little new volume; it stops windows going stale and stops one keyword from failing on every run.

**aisocnews.com.** Another team member restarted six sites between 11:05 and 11:10 today. The site behind aisocnews.com was one of them, and for the next ten minutes visitors who opened a view that was not in the cache waited for a rebuild on a busy process: 13.5 seconds for the 30-day report. Cached copies are now kept for a day and refreshed in the background, and the three views people open are fetched automatically after a restart. All three answer in about 15 milliseconds from cache.

**The host.** Nine sites each ran the article-scoring models inside their own process with 14 CPU threads. When two or three sites scored a batch at the same moment, 40 or more threads fought over 20 cores and every page on every site waited. Measured per article, 14 threads took 0.37 seconds of wall time but 4.6 seconds of CPU; 2 threads take 0.5 seconds and 0.8 seconds of CPU. The cap is in place on all nine sites, and the load fell from 11 to 13 to between 2 and 4.

**The 7AI sentence.** A reader would have taken "the largest a cybersecurity company has raised at that stage" as a market-wide record. It was true of the AI SOC market. The sentence was written by a person on 6 Sep and reworded by an assistant on 24 Sep; neither checked the scope. Corrected on the page and in the fifteen places the detection timelines had copied it.

## Release notes (copy-ready)
- Keywords that combine groups with `+` now match articles containing one term from each group.
- The firehose collector reads every matching page; no keyword is refused for being broad.
- aisocnews.com pages are served from cache and refreshed behind the scenes, including after a restart.
- Site response times are back to normal after capping the CPU threads the article-scoring models may use.
- Corrected the 7AI funding sentence in the agentic SOC piece on aisocnews.com.

## Demo / walkthrough
Keyword Monitor on bugfixing, Geopolitical Hotspots group, keyword 190: the next collection shows articles that name both a head of government and an event, instead of any article naming a president. aisocnews.com: open the 30-day report view twice; both loads are immediate.

## Positioning notes
None. This is the collector doing what the keyword says, which is the baseline a buyer assumes.

## Limits and what's next
- The firehose accepts at most 8 OR terms a request and cannot take a phrase inside a list, so a quoted phrase in a grouped keyword is matched as its words anywhere in the article, not adjacent. The collector reports which phrases were loosened.
- A keyword whose groups multiply out to more than 64 pairs is refused with a reason, before any request. None of the 561 live keywords is near that; the largest is 50.
- Full coverage means the site stores every article the keywords match, about 320 MB a day, three quarters of it articles the relevance step rejects. Keeping rejected rows for a shorter time is the next item, and needs its own spec because the review screen and the training samples read them.
- The thread cap is per process. The proper fix is one shared scoring service instead of nine copies of the models, which would also return about 7 GB of memory; that needs its own spec.
- Firehose runs are paced to one request a second because the firehose allows 100 a minute per client address and every site here shares one. A long catch-up now takes several runs within a cycle instead of one.
- The aisocnews.com page itself still takes 7 seconds to build when it is rebuilt. Nobody waits for it now, but moving the AI-writing check off the request path or caching the built page in the app is the real fix.
- Filters that would cut volume without reading everything were measured and rejected: the firehose's own topic score does not predict what this site's relevance step approves, and a title filter keeps 79 per cent of AI approvals but only 13 per cent of geopolitics approvals.
