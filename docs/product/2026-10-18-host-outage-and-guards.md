# Shared host outage on 18 October, and what now stops a repeat
_2026-10-18 · all customer sites on the shared host, plus saas/badaura_

**Audience note:** this is an internal incident summary. Nothing in it is a new product feature.
Do not send it to customers as written. If a customer asks, the release-notes block below is the
part safe to adapt.

## What shipped
- Each of the large services now has its own memory limit. When one grows too far, it slows
  itself down and then restarts, so it can no longer stall every site.
- An alert reaches us on Discord and by email when the server's memory stays high. That gives
  days of warning instead of none.
- Nightly database backups, copied off the server. Before today there were none.

## Why it matters
- **The outage.** From about 09:40 to 11:15 on Sunday 18 October, every customer site on the
  shared server stopped responding.
  - **Before:** the server's memory filled up slowly over two days, and nothing warned us. When it
    was full, the server spent its time shuffling data on and off disk instead of serving pages.
    No single program crashed, so no alarm fired.
  - **Now:** each big service has a ceiling, and an alert fires when memory stays above 85% for
    30 minutes. Memory took two days to climb from 67% to 91%, so this alert would have warned us
    on Friday.
  - **Who feels it:** analysts using the customer sites, and anyone using badaura.
- **The backups.**
  - **Before:** no copy of any customer database existed anywhere. The server's disks were also
    running without their usual spare, so one more disk failure would have lost every customer's
    data for good.
  - **Now:** every database is copied each night at 01:30, and the existing 04:00 transfer
    carries the copies off the server. The server keeps seven days of them.
  - **Who feels it:** every customer, though only on the day something goes wrong.
- **False alarms in the evening.** Two alerts fired after recovery, and neither was a customer
  problem.
  - One was a check still watching a service we had switched off on purpose. We removed the check.
  - The other was a bot trying to read secret files from an old, unused address,
    n8n.aunoo.ai. Nothing ran behind that address, so the bot got nothing, but each try counted
    as a server error. We took the address off the server and deleted its certificate.
  - **Who feels it:** us. An alert should mean something real is wrong, and now it does.
- **How bad it was for customers.** The server logs from the outage window show no customer
  browser sessions. It was a Sunday morning, and the visits we can see came from us. Article
  collection runs only every 12–24 hours per topic, so collection on wiley and oviva missed
  nothing.

## Release notes (copy-ready) — internal only
- Sunday 18 Oct, 09:40–11:15 CEST: the shared server ran out of memory and stopped responding.
  We restored service by restarting the server.
- We added per-service memory limits and a memory alert, so a slow build-up is caught early.
- Nightly database backups now run and are copied off the server.

## Demo / walkthrough
None. There is nothing a user sees.

## Positioning notes
None. This is basic operating hygiene, not something to market.

## Limits and what's next
- **No restore test yet.** We haven't yet restored a backup into a test database to prove the
  backups work. Until we have, treat them as unproven. The first full nightly run is at 01:30 on
  19 Oct.
- **We don't know what the off-site copy keeps.** We can't see the server that collects them. If
  it keeps only the latest copy, a bad backup would overwrite the last good one. Someone needs to
  check it keeps dated copies.
- **The server's disks still have no spare.** One more disk failure loses the server. Adding a
  third disk, or rebuilding as a two-disk mirror, is a separate job.
- **The apps still grow.** The limits contain the growth but don't fix it. The new per-service
  memory figures will show which services grow, so we can fix them one at a time.
- **One leftover check still fails.** The off-site server still checks saasmvp every few
  minutes, and saasmvp is off on purpose. Each check logs one error. Someone has to turn it off
  on that server, because it can't be changed from this one.
- **Room is still tight.** The server already ran at 71–81% memory before this week. Every new
  service or worker we add uses up headroom we don't have much of.
