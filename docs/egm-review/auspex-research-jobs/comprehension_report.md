# Stage 6: comprehension test of AUSPEX_RESEARCH_JOBS_SPEC.md

Reviewer: `comprehension` persona, standard `re-implementation-standard.md`, run on 26 Oct 2026.
Verdict: fail. Three Blockers, seven Majors, five Nits.

The test asks one question: could an engineer who has never seen the code rebuild the feature from the spec
alone? Most findings are details the code has and the spec leaves out. Those details matter for this
standard, but the spec was written as a design note and an as-built record, so it is not a full rebuild guide.
I (the Elephant) checked Blockers 1 and 3 in `app/routes/auspex_routes.py`. `GET /jobs/{id}` falls back to
`status_from_row`. `/events` uses `_job_or_404`, which reads memory only. No endpoint cancels a research job.

## Blockers

1. **After a restart, the status endpoint and the events endpoint behave differently (lines 37-40, 69-70).**
   `GET /jobs/{id}` falls back to the `background_tasks` row. That answer has no `report`, carries
   `from_db: true`, and splits the stage and message back out of `current_item`. `GET /jobs/{id}/events` and
   `GET /jobs` read memory only, so after a restart or two hours they return 404 and an empty list. Line 49's
   "clean failure" depends on that fallback, and the spec does not describe it.
2. **The final events are not defined (lines 29-31, 58).** A successful run ends with
   `{"done": true, "job_id"}`. A failed or cancelled run ends with `{"error", "stage": "error", "job_id"}`.
   Clients are told to watch for these but are never given their shape.
3. **"The user did not stop it" is undefined (lines 58-60).** There is no cancel endpoint. In both browsers,
   Stop only stops following the stream. The job runs to the end and saves its report to the chat anyway. The
   spec does not say whether Stop should end the job.

## Major

4. **The status JSON is incomplete (lines 33-36).** These fields are missing from the spec: `job_id`,
   `username`, `report_message_id`, `report_chars`, and the timestamps `created_at`, `started_at` and
   `finished_at`. `progress` runs from 0 to 1 and never goes down. The error codes are 401, 403 and 404.
   "Admin" means the session's `role` is `admin`.
5. **The list endpoint is under-specified (lines 40-41).** It returns `{"jobs": [...]}`, oldest first, without
   reports. It only knows jobs held in this process's memory.
6. **The `background_tasks` row is vague (lines 46-50).** `current_item` holds `"<stage>: <message>"`, cut to
   200 characters. Progress is stored from 0 to 100, while the API reports 0 to 1. The `result` field is
   written only when the job ends. The job writes the row at most once every 5 s, except when the stage
   changes or the job starts or ends. If a write fails, the job logs it and carries on.
7. **The polling rules are missing (lines 58-60).** Both browsers give up after 45 minutes. A 404 means the run
   is gone. Other errors are retried. A job is only marked `cancelled` when the server cancels its task, for
   example at shutdown.
8. **Failures to save to the chat are not covered (lines 42-45).** If either save fails, the job logs a warning
   and carries on. If the run produced no final report, the job saves the text it collected from the writer's
   chunks. The question is saved when the job starts running, not when the request arrives.
9. **The 400-event limit is ambiguous (lines 74-79).** The registry keeps the first 400 events, not the last
   400. Later events still reach live readers but drop out of replay.
10. **Terms are used without a definition.** These need a definition or a link: the restart gate's "jobs"
    signal, "the existing startup reconciliation" (in `database_query_facade.py`), "canonical", "bugfixing",
    "wileytest", "sites whose route predates 14 Oct", "both existing browsers" (meaning the two chat UIs), and
    `BackgroundTaskManager`'s three slots.

## Nits

11. The first event also carries `status` and `chat_id` (line 31).
12. The replayed writing event carries `replayed: true`, so clients can tell old text from new (line 38).
13. The registry list (line 83) leaves out `user_name` and `status_from_row`, and `status` is a method on the
    job, not a function.
14. `tests/test_auspex_research_routes.py` is missing from the Files section (line 88 vs 94).
15. Add one sentence on how a new reader joins without missing or repeating events: it copies the history
    and subscribes in one step, with no await in between (lines 77-78).
