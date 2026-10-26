# Auspex deep research as a background job — spec

Status: built 16 Oct 2026 on bugfixing (canonical) and wileytest. Stop and the one-run limit were added
on 26 Oct 2026 and are live on bugfixing, dalet, jabra, peri and wileytest. See "As built" at the end.

## The problem

A deep research run lives inside one HTTP response. The browser POSTs to
`/api/auspex/research` and reads a Server-Sent Events stream for ten to twenty minutes while the
server plans, searches, reads batches of articles and writes the report. When that connection
closes for any reason, Starlette cancels the generator and the run dies without a log line.

Seen on wileytest on 16 Oct 2026:

- 12:43 run: another session restarted the service while the writer was streaming. nginx logged
  "upstream prematurely closed connection"; the report was lost.
- 14:40 run: the browser closed the connection at 14:46:30, six minutes in, with no page
  navigation around it. The server had just started relevance scoring. No synthesis or writer
  call ever happened and nothing was logged.

The same design has two more effects:

- The restart gate (`scripts/restart_when_quiet.sh`, which waits until a site is idle before
  restarting it) cannot see a research run. Research writes no `auspex_messages` row and no
  `background_tasks` row until the report is done.
- On sites whose `/api/auspex/research` route was older than the 14 Oct chat-save change, the
  report was never saved to the chat, so a reload lost it even after a successful run.

## What changes

The run becomes a server-side job. The HTTP response only follows it, and closing the response
does not stop the run.

"The two chat UIs" below means the floating chat on every Jinja page (`static/js/auspex-chat.js`)
and the Auspex panel in the new Explore UI (`ui-next/src/shell/auspex/`).

1. **`POST /api/auspex/research`** starts a job and returns the same SSE stream as before, so
   the two chat UIs keep working unchanged. The first event is
   `{"stage": "job", "job_id": "<uuid>"}`. If the client goes away, only the stream stops; the
   job keeps running to the end and saves its report.
   A user may have one run going at a time. If they already have one, the server answers 409
   with `detail` = `{message, job_id, chat_id, query, started_at}` for the run that is going.
2. **`GET /api/auspex/research/jobs/{job_id}`** returns the job's status as JSON:
   `status` (pending, running, completed, failed, cancelled), `stage`, `message`, `progress`,
   `query`, `topic`, `chat_id`, timestamps, `error`, and `report` once completed. Only the user
   who started the job (or an admin) can read it.
3. **`GET /api/auspex/research/jobs/{job_id}/events`** is the same SSE stream, reattachable. It
   replays the stage events so far, then a single `{"stage": "writing", "chunk": "<text so
   far>"}` if the writer has started, then follows live.
4. **`GET /api/auspex/research/jobs?chat_id=N&active=1`** lists the caller's jobs, so a page
   that loads a chat with a run in progress can reattach.
5. **`POST /api/auspex/research/jobs/{job_id}/cancel`** stops the run and its model calls. The
   same owner-or-admin rule applies. The job ends `cancelled` with the error "Stopped by the
   user.", and the reply is its status. Stopping a job that has already finished changes nothing.
6. **The report is saved to the chat** when `chat_id` is given: the question as a `user`
   message when the job starts, the report as an `assistant` message when it completes, both with
   `metadata.deep_research = true` and the job id. This has existed on bugfixing since 14 Oct
   and now runs inside the job, so it happens whether or not anyone is watching.
7. **A `background_tasks` row** named `deep_research` tracks the job (status, stage in
   `current_item`, progress, report length and chat message id in `result`). The restart gate
   counts `running` and `pending` rows in that table as busy, so it now waits for research.

### Final events

Every stream ends with exactly one of these. Both chat UIs depend on them.

- Success: `{"done": true, "job_id": "<uuid>"}`.
- Failure or cancel: `{"stage": "error", "error": "<message>", "job_id": "<uuid>"}`.

### Restarts and expiry

- A clean shutdown cancels the job's task, which marks the job `cancelled` and writes the row.
- A hard kill leaves the row `running`. The startup cleanup in the next process closes it as
  `failed` with an error starting "Interrupted".
- Once the process no longer holds the job (after a restart, or two hours after it finished),
  the status endpoint answers from the `background_tasks` row. That answer has no `report`; it
  carries `report_message_id`, and the report is in that chat message. `/events` returns 404.

### Why a new registry

Two existing pieces were close but not used:

- `BackgroundTaskManager.run_task` has three admission slots shared with keyword checks, topic
  reports and forecast jobs. A 15-minute research run should neither wait for a slot nor hold
  one, so the job writes its row directly through `facade.save_background_task`.
- `app/services/emerging_topics/detection_jobs.py` runs emerging-topic detections the same way,
  but it has no database row, no owner check, no chat save and no status once a job leaves
  memory. Research needs all four.

### Browser behaviour

In both chat UIs:

- Remember the `job_id` from the first event.
- If the stream ends without `done` or an `error` event and the user did not stop it, poll the
  status endpoint every three seconds until the job is terminal, then show the report or the
  error. A dropped connection no longer looks like a failed run.
- Stop calls the cancel endpoint, then closes the stream. Switching chats or starting a new one
  only closes the stream, and the run still saves its report.
- On a 409 for a run in the same chat, follow that run's `/events`. For a run in another chat,
  say that a run is already going and that its report will be saved in that chat.

The floating chat also reattaches when a chat with a running job is opened: it shows the
progress panel and follows `/events`. Its progress panel has its own Stop button.

### What does not change

- The research pipeline itself (`DeepResearchService.conduct_research`) and its event shapes.
- A job is not resumed after a restart; it is reported as cancelled or interrupted and has to be
  run again.
- The job registry is a dictionary in one process's memory. With more than one worker process,
  `/events` and `/cancel` would return 404 from workers that do not hold the job. Every site runs
  one process today.

## Event storage and memory

The writer streams the report in hundreds of small `chunk` events. The registry keeps them
as one growing string (`report_text`), not as events, and keeps the other events (at most 400)
for replay. Each live subscriber has its own `asyncio.Queue`; a slow or dead subscriber never
blocks the job because the queue is unbounded and the subscriber is dropped when its generator
closes. Finished jobs stay in memory for two hours, then only the `background_tasks` row and the
chat messages remain.

## Files

- `app/services/auspex_research_jobs.py` — the registry: `start`, `events`, `status`, `get`,
  `list_for`, `cancel`.
- `app/routes/auspex_routes.py` — the five endpoints above and the one-run check.
- `static/js/auspex-chat.js` — job id capture, poll-on-drop, reattach on chat load, Stop, 409.
- `ui-next/src/shell/auspex/api.ts` and `AuspexPanel.tsx` — job id capture, poll-on-drop, Stop,
  409.
- `tests/test_auspex_research_jobs.py` — a fake research generator drives the registry: replay
  plus live tail, a subscriber leaving does not stop the job, failure path, chat save on
  completion, status after completion carries the report, cancel while running, cancel before
  the task starts, cancel after it finished.
- `tests/test_auspex_research_routes.py` — the endpoints, including the 409, cancel and its
  owner check.

## As built (16 Oct 2026)

Commit bb9bfacb on bugfixing (branch fix/ingest-pipeline-spec), React bundle ac632296. Copied to
wileytest the same day. Twelve tests. Details, verification and propagation in `docs/changes.md`
under 16 Oct 2026.

Differences from the text above: none in behaviour. The floating chat used to treat the job's own
`error` event as a JSON-parse warning and drop it, because the throw sat inside the parse `try`.
The read-loop refactor fixed that.

## Stop and one run per user (26 Oct 2026)

Commit 9f0994e9. An Elephant-Goldfish review of this spec (reports in
`docs/egm-review/auspex-research-jobs/`) found that Stop no longer stopped the run, so a stopped
run kept making paid model calls for up to 20 minutes, and that nothing stopped a user starting
several runs. The cancel endpoint, the 409 and the Stop buttons fix both. The two depend on each
other: without the limit a reload starts a second paid run, and without cancel a user who pressed
Stop could not start again until the first run ended. Eighteen tests now.
