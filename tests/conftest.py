"""Loaded by pytest before any test module: no test may touch this PC's data or share results.

app/state.py opens the database and turns sharing on once, at its first import, from the environment.
If a test imports it before the e2e fixture sets DATA_DIR and AUTO_SHARE, the tests would write to
data/bench.sqlite and push their fake campaigns to the public `resultats` branch. Setting both here,
before anything is imported, makes that impossible whatever the order the tests run in.
"""
import os
import shutil
import tempfile

_DATA = tempfile.mkdtemp(prefix="soleur-tests-data-")
os.environ["DATA_DIR"] = _DATA
os.environ["AUTO_SHARE"] = "0"
os.environ["LANGUAGETOOL_URL"] = ""  # no test calls the public spell checker


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_DATA, ignore_errors=True)
