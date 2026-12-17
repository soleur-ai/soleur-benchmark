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


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_DATA, ignore_errors=True)


import contextlib  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402

_REAL_GET, _REAL_STREAM = httpx.get, httpx.stream


@pytest.fixture(autouse=True)
def _stream_through_fake_get(monkeypatch):
    """app/cloud.py streams the live model list (httpx.stream, to stop at the size cap). Tests fake that call by
    replacing httpx.get with a function returning an httpx.Response: while httpx.get is replaced, httpx.stream yields
    that response, whose body is then read chunk by chunk as a real stream would be. Otherwise the real one runs."""
    @contextlib.contextmanager
    def stream(method, url, **kw):
        if httpx.get is _REAL_GET:
            with _REAL_STREAM(method, url, **kw) as r:
                yield r
            return
        yield httpx.get(url, **kw)
    monkeypatch.setattr(httpx, "stream", stream)
