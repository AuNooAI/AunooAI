"""The tests need no site data, no database and no model. They point the generator at an empty scratch data folder
before any of its modules is imported, and they never change the working folder."""
import os, sys, tempfile

GEN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["Q4GEN_DATA"] = tempfile.mkdtemp(prefix="q4gen_test_data_")
os.environ.pop("Q4GEN_INPUTS", None); os.environ.pop("Q4GEN_BRIEF_OUT", None); os.environ.pop("Q4GEN_TOTAL_CAP", None)
for p in (GEN, os.path.join(GEN, "package")):
    if p not in sys.path:
        sys.path.insert(0, p)
