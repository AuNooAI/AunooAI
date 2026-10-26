# Stage 5: zoom-out review of AUSPEX_RESEARCH_JOBS_SPEC.md

Reviewer: `zoom_out` persona, standard `zoom-out-standard.md`, run on 26 Oct 2026.
Verdict: passes with changes. No Blockers, two Majors, four Nits.

I (the Elephant) checked the two Majors against the code. `app/services/emerging_topics/detection_jobs.py`
exists, dates from commit a38e79a8 (10 Sep 2026), and uses an `asyncio.Condition`, keeps 20 jobs and sends a
heartbeat. `auspex_research_jobs.list_for(..., active_only=True)` exists, and the only caller is the list route.

## Findings

1. **Major: a second job registry sits next to an existing one (lines 72-90).**
   `detection_jobs.py` solves the same problem: an SSE stream that died when the browser dropped it. The spec
   never mentions it. The new registry works differently: a queue for each subscriber instead of one shared
   condition, jobs kept for two hours instead of the last 20, and no heartbeat. A later fix to one registry
   will not reach the other. The spec should name the existing registry, say why it was not reused, and say
   whether the two will be merged.

2. **Major: "one run per user" breaks now that runs survive a reload (lines 67-68).**
   The guard only applies within one page, so it starts empty after a reload. The Explore panel in `ui-next`
   does not reattach on load, so a user who reloads it can start a second 10-20 minute run while the first is
   still paying for model calls. `POST /research` could call `list_for(user, active_only=True)` and then
   refuse the new run or reattach to the old one. Otherwise the spec should state this cost risk and accept it.

3. **Nit: the browser has two ways to recover (lines 37-40, 57-62).** When the stream drops, the browser polls
   the status endpoint. When a chat loads, the floating chat follows `/events` instead. The spec should say why
   both exist. The reason is that `/events` streams the report live after a reload.

4. **Nit: the memory section is written at code level (lines 74-79, 96).** It names `report_text`, the
   400-event cap and per-subscriber queues. The design decisions fit in one sentence each. The note about the
   parse `try` on line 96 belongs in `docs/changes.md`.

5. **Nit: the spec does not say what the status endpoint returns after two hours (lines 33-36, 78-79).** The
   code's `status_from_row` suggests it falls back to the `background_tasks` row. The spec should say so,
   because clients that poll depend on it.

6. **Nit: the 12:43 restart incident is handled, not prevented (lines 14-15 vs 69-70).** The restart gate now
   waits for research runs, and the run fails cleanly instead of silently. A restart still kills the run. The
   problem section should say this, so readers do not assume both incidents are fixed the same way.

## Accepted as is

- Writing the `background_tasks` row directly instead of through `BackgroundTaskManager.run_task`. A 15-minute
  run should neither wait for nor hold one of its three shared slots.
- No resume after a restart. Building one now would be work for a need nobody has shown.
