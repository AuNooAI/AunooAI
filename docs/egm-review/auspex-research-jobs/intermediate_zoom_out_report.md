# Stage 8: second zoom-out review of AUSPEX_RESEARCH_JOBS_SPEC.md

Reviewer: `zoom_out` persona, standard `zoom-out-standard.md`, run on 26 Oct 2026. It read the spec and the
reports from stages 5 to 7, then judged which of the roughly 35 proposed fixes are worth making.
Verdict: passes with changes. The job design itself is right.

## Fixes worth building (code changes, ship them together)

1. **A cancel endpoint, called by the Stop button.** Pressing Stop used to kill the run. Now the run carries on
   and keeps paying for model calls. `job.task.cancel()` already reaches the existing handler that marks the
   job `cancelled` (`auspex_research_jobs.py:228`), so the change is small.
2. **One active job per user, checked in `POST /research`.** Return 409 with the active `job_id`, using
   `list_for(username, active_only=True)`, and let the browser follow `/events` for that job. This also gives
   the `ui-next` panel a way back to a run after a reload, without building one separately.

The two fixes depend on each other. Without the limit, a reload can still start a second paid run. Without
cancel, a user who pressed Stop cannot start again for up to 20 minutes.

## Spec edits worth one sentence each

3. Name `detection_jobs.py` and say why research did not reuse it: it has no database row, no owner check,
   no chat save and no status after eviction.
4. Restart behaviour. A clean shutdown marks the job `cancelled`, and a hard kill ends as failed with
   "Interrupted". After a restart or two hours, the status reply comes from the database row with no report
   (the report is in the chat), and `/events` returns 404.
5. The shapes of the final events, `done` and `error`, which every client depends on.
6. Move the reason for not using `BackgroundTaskManager` up from line 96 into the body.
7. Define "the two chat UIs" and "the restart gate's jobs signal". Say the registry is single-process.

## Downgraded or rejected

- **Moving the database writes off the event loop: not part of this spec.** `BackgroundTaskManager` makes the
  same synchronous write for every other task, and `deep_research_service.py` makes 14 synchronous database
  calls. If the earlier event-loop freezes justify a fix, it belongs in the facade, as its own change. I (the
  Elephant) had raised this to Major in stage 7 and accept the downgrade.
- **Formal Alternatives and Risks sections: not needed.** Edits 3, 4 and 6 hold the real content. Fixes 1 and
  2 remove the two real risks.
- **A ring buffer for the replay history, and multi-process support: rejected.** Neither has a real need.
- **Storing the report when there is no `chat_id`: not needed.** Both browsers always send a `chat_id`.
- **Most of stage 6's field-level detail: keep it out of the spec.** That covers progress scales, character
  limits, the write throttle, the poll limit, error codes and similar. The code and its 12 tests pin these
  down, and in the spec they would go out of date.

## Wider pattern

Four separate job registries now exist: `detection_jobs.py`, `auspex_research_jobs.py`,
`incident_days.py:688` and `market_voice_profiles.py:29`. Merging them is not worth it today. Whoever adds the
fifth should build a shared one.
