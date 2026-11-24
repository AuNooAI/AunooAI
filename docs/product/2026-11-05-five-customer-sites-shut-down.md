# Five customer sites shut down
_2026-11-05 · server housekeeping: oviva, sunstar, peri, panaya and abm, plus the already-stopped wiley site_

This note is internal only, and not for sending to customers. Nothing new shipped. We switched off five customer sites and everything that ran or alerted for them. The only customer-facing effect is that those sites, and any reports or connectors built on them, are gone.

## What shipped

Nothing new. These sites are now offline:
- oviva.aunoo.ai (Oviva brand monitoring)
- sunstar.aunoo.ai (Sunstar market monitoring)
- peri.aunoo.ai (PERI trial)
- panaya.aunoo.ai (Panaya demo market)
- abm.aunoo.ai

wiley.aunoo.ai had already been switched off before today. Today we only cleared what it had left behind.

## Why it matters

- **Anyone who visits these addresses now gets a refused connection.** That includes the bookmarks and links we sent out. A refused connection looks like the site no longer exists, rather than like an error page.
- **The PERI weekly brief has stopped.** It went out by email every Monday, and nobody will receive it from now on.
- **The Oviva and Panaya connectors in Claude no longer work.**
- **The monitoring emails and Discord messages for these sites have stopped.** The uptime alerts and the daily health checks no longer name them, so the alerts that remain are only for sites still in use.
- **The data is kept.** The databases still exist and are still backed up every night, so we can bring any of these sites back with its history.

## Release notes (copy-ready)

Internal only:
- oviva, sunstar, peri, panaya and abm are offline from 5 November 2026. We kept their data.
- The PERI Monday brief and every scheduled job for these sites have stopped.
- Uptime alerts, health checks and certificate renewals no longer cover these sites.

## Demo / walkthrough

None. There is no product surface to show.

## Positioning notes

None. This is housekeeping, not a product change.

## Limits and what's next

- **Nobody told the customers.** We stopped the sites without notifying anyone. If someone at Oviva, Sunstar, PERI or Panaya still had access, they will find the site gone.
- **Bringing a site back takes about five steps on the server:** turn the service on, re-enable its scheduled jobs and its uptime probe, re-add it to two health-check lists, re-enable its web address, and renew its certificate. An AI can do this in about ten minutes per site. The steps are listed in `docs/changes.md` under 5 November.
- **The domain names still point at our server.** If a site is gone for good, someone could also remove its DNS record and delete its certificate. We did neither.
- **The data still takes up space and backup time.** The databases are still backed up every night. If a site will never come back, we could export it once and drop the database.
