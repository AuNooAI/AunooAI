# Wiley Horizons report generator

This is the generator that produced the Wiley Horizons Q4 2026 package sent on 28 November 2026: an executive brief
and five topic chapters, 243 pages. The same files run from `/home/orochford/tenants/wileytest.aunoo.ai/work/q4_gen/`
on the Wiley site. That folder is production and is never committed, so change the code here, test it, and copy it
there.

## Where it finds things

`paths.py` is the only place folders are named. Three settings, all optional:

| Setting | What it is | Default |
|---|---|---|
| `AUNOO_ROOT` | the site the code runs against: its `app` package, `.env` and Python | two folders above this one |
| `Q4GEN_DATA` | the folder with `t<n>/`, the brief folders and `spend.jsonl` | `out/` beside the code |
| `Q4GEN_FRAMES` | the slide frames `t<n>.pkl` that the chapter renderer fills | `<site>/work/q4_report/pins` |

To run this copy against the Wiley data, from any folder:

    export AUNOO_ROOT=/home/orochford/tenants/wileytest.aunoo.ai Q4GEN_DATA=$AUNOO_ROOT/work/q4_gen/out
    $AUNOO_ROOT/.venv/bin/python scripts/wiley_q4_gen/run_topic.py 6 --estimate

Importing a script does nothing: no folder change, no argument parsing, no file opened. Each script sets itself up
in its `main()`.

## What differs between clients and quarters

- `client_default.json`: the client, the brief's question, the topics in the brief, peers and AI companies.
  `<inputs>/client.json` replaces it when present.
- `quarter_default.json`: the report's label, date windows, last quarter's report date, and for each topic its name,
  source files, site collections and scope. `<data folder>/quarter.json` replaces it when present.

## The steps

- `run_topic.py <n>`: one chapter end to end. `--estimate` prices it first with no model call.
- `run_brief.py`: the executive brief end to end. Its docstring lists every step. `--estimate` prices it.
- `corpus.py`, `steps.py`, `chapter.py`, `background.py`: sources, reading, writing and the code checks.
- `gate.py`: the reasoning check. A model points at a phrase that goes too far and the evidence phrase that shows
  it; code confirms both exist.
- `prune.py <n> --flag`, `chapter_edit.py <n>`: what the check holds is listed for an editor, and the editor's
  decisions are applied. `brief.py decide` does the same for the brief.
- `render_one.py`, `render_brief.py`, `check_export.py`: slides and web pages, and the free export checks.
- `chapter_sources.py`, `chapter_lookback.py`: a finished chapter against primary sources; the Q3 look-back labels.
- `sources.py`: primary-source finder. Its decisions are tested with a stand-in for the web; it has never run live.
- `package/release.py`, `package/send_files.py`: the release step and the mail script.
- `render_copy/wiley_q3/`: the copy of the Q3 slide and web page renderer that `render_one.py` uses.

## The rule for model-written sentences

It is the same for the brief and the chapters. The reasoning check only flags. An editor decides each flag: approve
as written, or reword. A reworded item has not been checked as it now reads, so it is rechecked
(`gate.py run <n> --confirm`, then `chapter_edit.py <n> --close`; `brief.py recheck` for the brief) before it counts
as final. Sending a rewording without that recheck takes an explicit `--accept-unchecked`, which the release
manifest records. Nothing is rewritten or deleted by a model unless `run_topic.py --model-repair` or
`chapter_sources.py --model-repair` is asked for; that is the route four of the Q4 chapters took on 27 November.

## Releasing

    package/release.py --brief-dir <brief folder> --topics-dir <data folder> --out-dir <new client folder>

It builds nothing unless every gate passes, puts only the allowed files in the client folder, and writes
`<client folder>_manifest.json` beside it. `package/send_files.py --manifest <that file>` mails only those files,
and only if they still match the manifest. `--check-only` reports the gates and stops.

## Money

Every paid call goes through `steps.call`. It stops unless `Q4GEN_TOTAL_CAP` is set to the total approved, and it
applies `Q4GEN_TOPIC_CAP` (default $10) to every topic. The ledger is `<data folder>/spend.jsonl`.

## Tests

    cd /tmp && /home/orochford/tenants/bugfixing.aunoo.ai/.venv/bin/python -m pytest /home/orochford/tenants/bugfixing.aunoo.ai/scripts/wiley_q4_gen

36 tests, no site data, no database, no model. `test_checks.py` and `test_recover.py` are older scripts that run
against the Wiley data; run them with the settings above.

## What is not here, and what is not done

- The frozen inputs and outputs (`out/`): full article text and saved model replies. The brief is rebuilt from
  those, so this code alone does not reproduce it, and they have no second copy.
- The slide frames. `render_one.py` still fills a frame saved on 23 November 2026; a new quarter needs new frames
  or a renderer that builds its own.
- A paid run of the flag-only chapter route, and any run for another quarter or client.
- The model names are written in the scripts (`claude-opus-5-5`, `claude-sonnet-5-5`).

Background: `docs/WILEY_Q4_ROOT_CAUSE_ANALYSIS_2026-11-30.md`.
