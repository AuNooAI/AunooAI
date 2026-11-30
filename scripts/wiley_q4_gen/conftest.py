"""Only tests/ is collected. test_checks.py and test_recover.py are run as scripts against the Wiley data, and the
other folders hold code and fixtures, not tests."""
collect_ignore = ["test_checks.py", "test_recover.py"]
collect_ignore_glob = ["render_copy/*", "evals/*", "reference/*", "package/*", "out/*"]
