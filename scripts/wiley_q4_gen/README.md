# Wiley Q4 2026 report generator (copy for version control)

This is a copy of the generator that produced the Wiley Horizons Q4 2026 package sent on 28 November 2026. The
working copy runs from `/home/orochford/tenants/wileytest.aunoo.ai/work/q4_gen/`, which is a production folder and
is never committed. This copy exists so the code has a history and a second home.

Copied 30 November 2026. If the working copy changes, copy the changed files here and commit.

## What is here

- `run_brief.py`: the executive brief end to end. Its docstring lists every step and its order.
- `run_topic.py`: one topic chapter end to end.
- `brief.py`, `gate.py`, `render_brief.py`, `check_export.py`: the brief's steps, the reasoning check that only
  flags, the renderer and the free export checks.
- `corpus.py`, `steps.py`, `chapter.py`, `topics.py`, `render_one.py`, `prune.py`: the chapter side. It is still
  written for Wiley Q4 and will not run for another quarter or client without work.
- `chapter_sources.py`, `chapter_edit.py`, `chapter_lookback.py`: checking a finished chapter against primary
  sources, applying an editor's decisions, and relabelling the Q3 look-back.
- `sources.py`: primary-source finder. Written, not yet tested.
- `client_default.json`: the client settings (name, question, topics, peers).
- `test_checks.py`, `test_recover.py`, `metrics.py`, `evals.py`, `replay.py`: the free checks and measurements.
- `package/`: the scripts that assembled the 243-page package and mailed it to Oliver. `ready.py` runs first and
  stops the build unless the brief and all five chapters are final.
- `render_copy/wiley_q3/`: the copy of the Q3 slide and web page renderer that `render_one.py` uses.

## What is not here

- The frozen inputs and outputs (`out/`), which hold full article text and the saved model replies. The brief is
  rebuilt from those, so this code alone does not reproduce it.

## Running it

Do not run this copy: `chapter.py` stops with a message if it is started from anywhere but the working folder,
because half the scripts write beside themselves and the other half read the working folder. The working copy
runs only on the Wiley site, with that site's Python environment, and every paid call needs the spend limits
set (`Q4GEN_TOTAL_CAP`, `Q4GEN_TOPIC_CAP`). Run `run_brief.py --estimate` first. Background and the reasons for the
design are in `docs/WILEY_Q4_ROOT_CAUSE_ANALYSIS_2026-11-30.md`.
