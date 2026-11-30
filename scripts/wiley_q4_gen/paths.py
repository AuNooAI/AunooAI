"""Where the generator finds things. Every script reads its folders from here, so the code can sit anywhere.

    AUNOO_ROOT     the site the code runs against: its `app` package, its .env and its Python environment.
                   Default: two folders above this file (the site, when the code is in <site>/work/q4_gen or
                   <site>/scripts/wiley_q4_gen).
    Q4GEN_DATA     the folder that holds t<n>/, the brief folders and spend.jsonl. Default: out/ beside this file.
    Q4GEN_FRAMES   the folder with the slide frames t<n>.pkl and t<n>.orig.pkl that render_one.py and chapter.py read.
                   Default: <site>/work/q4_report/pins.

Importing this file changes nothing outside Python's import path. A script calls enter_site() at the start of its
main(), which is when the working folder moves to the site and the site's .env is loaded.
"""
import os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.environ.get("AUNOO_ROOT") or os.path.join(HERE, "..", ".."))
DATA = os.path.abspath(os.environ.get("Q4GEN_DATA") or os.path.join(HERE, "out"))
FRAMES = os.path.abspath(os.environ.get("Q4GEN_FRAMES") or os.path.join(ROOT, "work", "q4_report", "pins"))
_venv = os.path.join(ROOT, ".venv", "bin", "python")
PY = _venv if os.path.exists(_venv) else sys.executable

for _p in (ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def topic_dir(n):
    return os.path.join(DATA, f"t{n}")


def child_env():
    """The environment for a step run as a separate command: the same site and data folder as this one."""
    return {**os.environ, "AUNOO_ROOT": ROOT, "Q4GEN_DATA": DATA, "Q4GEN_FRAMES": FRAMES}


_entered = False


def enter_site():
    """Work from the site's folder with its settings loaded. Called by each script's main(), never at import."""
    global _entered
    if _entered:
        return
    os.chdir(ROOT)
    try:
        from dotenv import load_dotenv
        load_dotenv(os.path.join(ROOT, ".env"))
    except ImportError:
        pass
    _entered = True
