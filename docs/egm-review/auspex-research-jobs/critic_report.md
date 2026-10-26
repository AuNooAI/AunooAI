# Stage 7: critic review of AUSPEX_RESEARCH_JOBS_SPEC.md

Three reviewers ran in parallel on 26 Oct 2026: the design critic and the structure reviewer, both checked
against `feature-spec-standard.md`, and the style reviewer. The design critic and the structure reviewer
failed the spec, both because it has no "Alternatives considered" section. The style reviewer approved it
with changes.

I (the Elephant) checked the design findings in `app/services/auspex_research_jobs.py`:

- The cancel handler at line 228 writes `cancelled` itself.
- `_persist_row` (line 110) calls the database synchronously.
- History only grows while it holds fewer than 400 events (line 208).
- No endpoint cancels a research job.

## Design: three Majors that matter in production

These cost money or block the server. The paperwork findings are listed separately after them.

1. **Stop no longer stops the run, so its model calls keep running** (design critic). Before the change,
   closing the stream killed the run. Now Stop only stops the browser following it. The job runs planning,
   search, synthesis and the writer to the end: 10 to 20 minutes of paid model calls for a report the user
   cancelled. The `cancelled` status (line 34) is only reached at shutdown. Fix: add
   `POST /research/jobs/{id}/cancel` and have Stop call it, or state that Stop is cosmetic and the cost is
   accepted.
2. **Nothing on the server limits how many runs a user can have going at once** (design critic; stage 5
   found the same). Reloading, opening another tab, or pressing Stop and starting again each leave an earlier
   paid run going. These runs also skip `BackgroundTaskManager`'s slot limit. Fix: refuse a second active job
   per user in `POST /research`, using `list_for(..., active_only=True)`.
3. **The database writes block the event loop** (design critic, listed as a Nit; I raised it to Major).
   `_persist_row` calls `facade.save_background_task` synchronously every 5 s and on every stage change, and
   saves to the chat the same way. The same kind of call on the event loop has frozen tenants before. Fix:
   run the writes with `asyncio.to_thread`.

## Design: other findings

4. **Major: after eviction or a restart, the status reply has no report (line 35).** The answer read from the
   database row carries `report_message_id` but not `report`. A run with no `chat_id` loses its report after
   two hours. Fix: document that the report is read back from the chat message, or store the report text.
5. **Major: a restart can end in two different states (lines 47-50).** On a clean shutdown the cancel handler
   writes `cancelled`. Only a hard kill leaves the row for startup cleanup to mark as failed with
   "Interrupted". The spec only describes the second case.
6. **Nit: replay keeps the first 400 events, not the last 400 (lines 74-76).** On long runs a client that
   reattaches replays old stages. Use a ring buffer instead, or document that replay keeps the oldest events.
7. **Nit: the registry only works in a single process.** The registry is a dictionary in the server's
   memory. With more than one worker process, `/events` returns 404 from the workers that don't hold the job.
   Say so under "What does not change".

## Structure

8. **Blocker by the standard's rule: there is no "Alternatives considered" section.** The only rejected option
   is in the as-built note on line 96: not using `BackgroundTaskManager`. Options never discussed: a durable
   queue or worker, polling without SSE, and resuming after a restart.
9. **Major: there is no "Risks and mitigations" section.** The risks are spread over lines 36, 67-70 and
   75-79. The unbounded queues are presented as a safety property, but the spec never states their memory
   cost when a reader stalls without disconnecting.
10. **Nits.** "What does not change" should be its own H2, holding the goals and non-goals. The design
    reasoning on line 96 belongs in the alternatives section. Lines 94 and 96 are not wrapped. A code span
    is split across lines 38-39. Line 3 points to "As built", but the heading reads "As built (16 Oct 2026)".

## Style

11. **Major: line 96, "Two things worth knowing:".** The phrase says something matters without saying what.
    It opens a single sentence of about 90 words that joins two unrelated facts. Split it into two list items.
12. **Major: line 30, "both existing browsers".** It means the two chat UIs, not web browsers, and they are
    only named on line 54. Lines 67-68 have the same problem.
13. **Nits.** Split lines 20-23 into two list items, and name the route that "predates 14 Oct". Define
    "canonical", and write "has existed on bugfixing since 14 Oct" on line 44. Give the time window on line
    16. Cut the metaphor on line 27. Replace "clean failure" on line 50 with the actual status. Give a number
    for "hundreds of" on line 74. State the queue trade-off on lines 76-78. Make the tests on lines 88-90 a
    list.

## A note on how this stage ran

These reviewers were general-purpose agents told to read their persona files, because the plugin's own
reviewer types only load after a session restart. Unlike the plugin's reviewers, they could read the user's
`CLAUDE.md` files, and the style reviewer applied the user's plain-language rules. Its findings are useful, but
they are not a fully isolated review.
