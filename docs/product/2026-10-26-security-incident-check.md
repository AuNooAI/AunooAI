# Server checked for three October security incidents
_26 October 2026 · hosting server only; no customer-facing change_

**Audience note:** this is internal. It covers a security check of the server that hosts the customer sites, plus some housekeeping on side tools running there. Customers see nothing different, and this file is not for external distribution.

## What shipped

- We checked the server for three high-severity security incidents from October and found none of them had touched it.
- We updated three side tools to fix a curl bug. A fourth, Langflow, is waiting on a fix from Red Hat.
- We removed a broken background container that had crashed and restarted over 12,000 times.

## Why it matters

**LiteLLM attack (21 October).** For about two hours, a poisoned release of LiteLLM, a widely used Python library for calling AI models, stole cloud and AI keys from any machine that installed it. Our customer sites use LiteLLM, so a hit would have meant replacing every API key. We searched every copy on the server, including inside Docker images, and found no poisoned version and no trace of the malware. The keys stay as they are.

**PHP2Shell (21 October).** These bugs let an attacker take over a web server running PHP. Our server doesn't run PHP anywhere, so they don't apply.

**curl bug (14 October).** A malicious server could crash curl, or in rare cases run code, while curl uploads to it. The server's own curl is too old to be affected. Four side tools running in Docker had an affected copy; three are now fixed. None of the four is part of the customer product.

**Broken container.** A background worker for an internal compliance tool had restarted 12,030 times because a program it needed was missing. We removed it and its 2.8 GB image, and took it out of the setup file so it won't come back.

## Release notes (copy-ready)

Internal only.

- Checked the hosting server for the LiteLLM 1.107.0 supply-chain attack: not affected, no keys to rotate.
- Checked for PHP2Shell (CVE-2026-109618, CVE-2026-109619): not applicable, no PHP on the server.
- Patched curl CVE-2026-92392 in Grafana, Caddy and the ciso-assistant backend. Langflow is waiting on Red Hat.
- Removed the crash-looping `huey` container, its image and its compose entry.

## Demo / walkthrough

None. There is no product surface.

## Positioning notes

None. This is routine server hygiene, not a product change.

## Limits and what's next

- Langflow still has the vulnerable curl. It needs a new image once Red Hat releases a fix.
- On Grafana and Caddy we installed the fixed curl inside the running containers, because their published images haven't been rebuilt yet. Recreating either container before then brings the old curl back.
- We checked only the three incidents named. Other October advisories, such as the Linux kernel flaws CISA listed in September, were not part of this pass.
