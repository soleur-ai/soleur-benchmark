"""Reports the app writes for the AI judge on code answers (app/code_inspect.py) and printable pages
(app/page_inspect.print_report). The code of the answer is never run: SQLite in memory, bash -n, static tools."""
import json
import shutil

import pytest

from app import code_inspect as C


def run(response="", files=None):
    return {"response": response, "files_json": json.dumps({"files": files}) if files else None}


SQL = """```sql
CREATE TYPE status AS ENUM ('a', 'b');
CREATE TABLE owners (id SERIAL PRIMARY KEY, email TEXT NOT NULL UNIQUE);
CREATE TABLE pets (id SERIAL PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES owners(id), kg INT CHECK (kg > 0));
CREATE INDEX ix_pets_owner ON pets(owner_id);
INSERT INTO owners (email) VALUES ('a@x.fr');
INSERT INTO pets (owner_id, kg) VALUES (1, 3), (7, 4);
INSERT INTO nowhere VALUES (1);
ATTACH DATABASE '/tmp/evil.db' AS evil;
```"""


def test_sql_run_in_memory_with_errors_rows_and_dangling_keys():
    out = C.inspection("sql", run(SQL), None)
    assert "2 error(s)" in out and "nowhere" in out and "evil" in out  # ATTACH refused: nothing written on disk
    assert "owners: 1 row(s); foreign keys: none" in out
    assert "pets: 2 row(s); foreign keys: owner_id→owners.id; 1 index(es)" in out
    assert "1 row(s) pointing to nothing" in out and "pets row 2 → owners" in out
    assert "1 CHECK, 1 UNIQUE, 2 NOT NULL, 1 CREATE INDEX; BEGIN/COMMIT: NO" in out
    # a .sql file written by a harness wins over the reply
    assert "owners" not in C.inspection("sql", run("see file", {"db.sql": "CREATE TABLE t (id INT);"}), None)


def test_sql_seed_runs_the_schema_of_the_previous_step_first():
    schema = run("Schema:\n```sql\nCREATE TABLE owners (id INTEGER PRIMARY KEY, email TEXT);\n```\nDesign notes.")
    seed = run("```sql\nBEGIN;\nINSERT INTO owners (email) VALUES ('a@x.fr'), ('b@x.fr');\nCOMMIT;\n```")
    out = C.inspection("sql_seed", seed, schema)
    assert "0 error(s)" in out and "owners: 2 row(s)" in out and "previous step" in out
    alone = C.inspection("sql_seed", seed, None)
    assert "not found" in alone and "no such table" in alone


SCRIPTS = """Here are the scripts.
```bash
#!/bin/bash
set -euo pipefail

# deploy.sh: deploy to an environment
env=$1
echo $env
exit 2
```
Then the smoke test, smoke_test.sh:
```bash
#!/bin/bash
if [ "$x" = 1 ; then
```"""


def test_shell_scripts_named_parsed_never_run():
    out = C.inspection("shell", run(SCRIPTS), None)
    assert "deploy.sh: 7 lines (6 not empty)" in out and "set -euo pipefail: yes" in out and "exit codes written: 2" in out
    assert "smoke_test.sh: 2 lines" in out and "set -euo pipefail: NO" in out
    if shutil.which("bash"):
        assert "bash -n (parse only, never run): ok" in out and "SYNTAX ERROR" in out
    if shutil.which("shellcheck"):
        assert "SC2086" in out  # echo $env without quotes
    assert C.inspection("shell", run("no script"), None).startswith("The app found no shell script")


def test_missing_tool_reported_not_guessed(monkeypatch):
    monkeypatch.setattr(C.shutil, "which", lambda name: None)
    out = C.inspection("shell", run(SCRIPTS), None)
    assert "shellcheck: not checked (shellcheck is not installed on this PC)" in out


PIPELINE = """```yaml
name: CI
on:
  pull_request:
  push:
    tags: ['v*']
permissions:
  contents: read
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@60edb5dd545a775178f52524783378180af0d1f8
      - run: ./deploy.sh staging && ./smoke_test.sh
        env: {TOKEN: "${{ secrets.DEPLOY_TOKEN }}"}
  prod:
    needs: test
    environment: production
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
```"""


def test_pipeline_triggers_pins_and_previous_scripts():
    out = C.inspection("ci", run(PIPELINE), run(SCRIPTS))
    assert "YAML: valid" in out and '"tags": ["v*"]' in out and 'Top-level permissions: {"contents": "read"}' in out
    assert "Job prod: 1 step(s); needs test; environment \"production\"" in out
    assert "actions/checkout@v4: NOT PINNED (x2)" in out and "actions/setup-node@60edb5dd" in out
    assert "pinned by SHA" in out and "Secrets used: DEPLOY_TOKEN" in out
    assert "Scripts of the previous step: deploy.sh, smoke_test.sh" in out and "./deploy.sh, ./smoke_test.sh" in out
    assert "YAML: INVALID" in C.inspection("ci", run("```yaml\njobs: [a\n```"), None)


FLYER = """<!DOCTYPE html><html lang="en"><head><style>
@page { size: A5 portrait; margin: 5mm; }
body { font-family: 'Nunito', sans-serif; font-size: 11pt; color: #1F3F6E; }
.small { font-size: 8pt; } .poster { height: 250mm; width: 140mm; }
</style></head><body><div class="poster"><p class="small">Fee: €2.90</p></div></body></html>"""


def test_print_report_paper_small_text_and_overflow():
    out = C.inspection("print", run(FLYER), None)
    assert "@page: size A5 portrait; margin 5mm" in out and "Paper: 148 x 210 mm" in out
    assert ".small: font-size 8pt (~8.0 pt)" in out and "body: font-size" not in out
    assert ".poster: height 250mm (~250 mm) > paper 210 mm" in out and "width 140mm" not in out
    assert "Fonts named in the CSS: Nunito · loaded: no @font-face" in out
    assert "Accordion" not in out  # nothing interactive on a flyer: no noise for the judge
    assert "@page: NONE" in C.inspection("print", run(FLYER.replace("@page", "@media print")), None)


@pytest.mark.parametrize("kind", ["page", "print", "compare"])
def test_no_html_page_said_plainly(kind):
    assert C.inspection(kind, run("no page here"), None).startswith("The app found no HTML page")
