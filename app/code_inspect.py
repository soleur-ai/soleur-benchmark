"""Inspection of code answers by the app, for the AI judge (prompts/evaluation.yaml, `harness: app`): SQL schema,
shell scripts, CI/CD pipeline. Same reason as app/page_inspect.py: inside OpenCode the judge needed 7 to 18 steps,
55,000 to 275,000 input tokens per grade (0.17 to 0.67 $ with GLM 5.3, 09/12/2026); here the app measures once and
the judge reads the report in one direct call.

The code comes from a model: it is NEVER run. SQL goes into an in-memory SQLite (no file can be written, see
checks.run_sqlite); shell scripts only go through `bash -n` (parse) and shellcheck, the pipeline through a YAML
parser and actionlint (static analysers). A tool that is not installed is reported as "not checked".
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import yaml

from . import page_inspect
from .checks import run_sqlite

MAX_LINES = 15
_BLOCK = re.compile(r"```([\w+-]*)[^\n]*\n(.*?)```", re.S)


def _lines(title: str, items: list[str]) -> list[str]:
    if not items:
        return []
    more = f" (+{len(items) - MAX_LINES} more)" if len(items) > MAX_LINES else ""
    return [f"{title}{more}:"] + [f"  - {x}" for x in items[:MAX_LINES]]


def _files(run: dict) -> dict[str, str]:
    try:
        files = (json.loads(run.get("files_json") or "{}") or {}).get("files") or {}
    except (ValueError, AttributeError):
        return {}
    return {str(k): v for k, v in files.items() if isinstance(v, str)}


def _tool(cmd: list[str], content: str, suffix: str, timeout: int = 30) -> tuple[int | None, str]:
    """A static tool on the content saved in a temporary file. (exit code, output); (None, why) if not run."""
    exe = shutil.which(cmd[0])
    if not exe:
        return None, f"not checked ({cmd[0]} is not installed on this PC)"
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / ("file" + suffix)
        path.write_text(content, encoding="utf-8")
        try:
            r = subprocess.run([exe, *cmd[1:], str(path)], capture_output=True, text=True, timeout=timeout, cwd=d)
        except (OSError, subprocess.TimeoutExpired) as e:
            return None, f"not checked ({e.__class__.__name__})"
    return r.returncode, (r.stdout + r.stderr).replace(str(path), "<file>")


# ---------- SQL (eng-sql) ----------
def sql_report(text: str) -> str:
    base, n, errors = run_sqlite(text)
    out = [f"SQLite in memory (PostgreSQL syntax converted where SQLite has an equivalent: SERIAL, ENUM, casts, "
           f"CREATE TYPE removed...; an error may come from a PostgreSQL-only feature, check it in the code): "
           f"{n} statement(s), {len(errors)} error(s)"]
    out += _lines("Errors", [f"{stmt}… → {msg}" for stmt, msg in errors])
    tables = [r[0] for r in base.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                          "AND name NOT LIKE 'sqlite_%' ORDER BY rowid")]
    rows = []
    for t in tables:
        q = t.replace('"', '""')
        count = base.execute(f'SELECT COUNT(*) FROM "{q}"').fetchone()[0]
        fks = [f"{r[3]}→{r[2]}.{r[4] or 'id'}" for r in base.execute(f'PRAGMA foreign_key_list("{q}")')]
        idx = [r[1] for r in base.execute(f'PRAGMA index_list("{q}")')]
        rows.append(f"{t}: {count} row(s); foreign keys: {', '.join(fks) or 'none'}; "
                    f"{len(idx)} index(es)")
    out += _lines("Tables in creation order", rows) if rows else ["Tables: NONE created"]
    if len(rows) > MAX_LINES:  # every table name at least, the judge needs them for the coverage criterion
        out.append("All tables: " + ", ".join(tables))
    broken = base.execute("PRAGMA foreign_key_check").fetchall()
    out += [f"Foreign key check (PRAGMA foreign_key_check): {len(broken)} row(s) pointing to nothing"]
    out += _lines("Rows pointing to nothing", sorted({f"{r[0]} row {r[1]} → {r[2]}" for r in broken}))
    sql = "\n".join(b for _, b in _BLOCK.findall(text)) or text
    out.append(f"Constraints written: {len(re.findall(r'CHECK\s*\(', sql, re.I))} CHECK, "
               f"{len(re.findall(r'\bUNIQUE\b', sql, re.I))} UNIQUE, "
               f"{len(re.findall(r'\bNOT NULL\b', sql, re.I))} NOT NULL, "
               f"{len(re.findall(r'CREATE\s+(?:UNIQUE\s+)?INDEX', sql, re.I))} CREATE INDEX; "
               f"BEGIN/COMMIT: {'yes' if re.search(r'\bBEGIN\b', sql, re.I) and re.search(r'\bCOMMIT\b', sql, re.I) else 'NO'}")
    base.close()
    return "\n".join(out)


# ---------- Shell scripts (ops-deploy-scripts) ----------
def scripts_of(run: dict) -> dict[str, str]:
    """{name: script}: the .sh files a harness wrote, otherwise the bash/sh blocks of the reply, named after the
    last *.sh mentioned before each block (script1.sh, script2.sh... when none is)."""
    found = {k: v for k, v in _files(run).items() if k.endswith(".sh")}
    if found:
        return found
    text = run.get("response") or ""
    out, pos = {}, 0
    for m in _BLOCK.finditer(text):
        lang, body = m.group(1).lower(), m.group(2)
        if lang in ("bash", "sh", "shell", "zsh") or (not lang and body.lstrip().startswith("#!")):
            # the name in the first comment lines of the script ("# deploy.sh: ..."), else just before the block
            head = [x for x in body.splitlines()[:8] if x.lstrip().startswith("#")]
            names = (re.findall(r"[\w./-]+\.sh\b", "\n".join(head))
                     or re.findall(r"[\w./-]+\.sh\b", text[pos:m.start()])[-1:])
            name = names[0].split("/")[-1] if names else f"script{len(out) + 1}.sh"
            out[name if name not in out else f"{len(out) + 1}-{name}"] = body
        pos = m.end()
    return out


def shell_report(run: dict) -> str:
    scripts = scripts_of(run)
    if not scripts:
        return "The app found no shell script in the answer (no .sh file, no bash block)."
    out = []
    for name, body in scripts.items():
        code_lines = [x for x in body.splitlines() if x.strip()]
        out.append(f"{name}: {len(body.splitlines())} lines ({len(code_lines)} not empty); shebang: "
                   f"{body.splitlines()[0] if body.startswith('#!') else 'NONE'}; "
                   f"set -euo pipefail: {'yes' if re.search(r'set -[a-z]*e[a-z]*u[a-z]*o pipefail|set -euo pipefail', body) else 'NO'}")
        rc, msg = _tool(["bash", "-n"], body, ".sh")
        out.append("  bash -n (parse only, never run): " + ("ok" if rc == 0 else msg.strip()[:300] if rc is None
                                                           else "SYNTAX ERROR: " + msg.strip()[:300]))
        rc, msg = _tool(["shellcheck", "-f", "gcc", "-s", "bash"], body, ".sh")
        if rc is None:
            out.append(f"  shellcheck: {msg}")
        else:
            warnings = [re.sub(r"^<file>:", "line ", x) for x in msg.splitlines() if x.strip()]
            out.append(f"  shellcheck: {len(warnings)} finding(s)")
            out += [f"    - {w[:200]}" for w in warnings[:MAX_LINES]]
        exits = sorted(set(re.findall(r"\bexit\s+(\d+)", body)))
        out.append(f"  exit codes written: {', '.join(exits) or 'none'}; reads arguments: "
                   f"{'yes' if re.search(r'\$\{?[1-9#@]', body) else 'no'}; trap: {'yes' if 'trap ' in body else 'no'}")
    return "\n".join(out)


# ---------- CI/CD pipeline (ops-cicd) ----------
def _pin(ref: str) -> str:
    if re.fullmatch(r"[0-9a-f]{40}", ref):
        return "pinned by SHA"
    if re.fullmatch(r"v?\d+\.\d+\.\d+", ref):
        return "exact version"
    return "NOT PINNED"


def pipeline_of(run: dict) -> tuple[str, str] | None:
    for k, v in _files(run).items():
        if k.endswith((".yml", ".yaml")):
            return k, v
    for lang, body in _BLOCK.findall(run.get("response") or ""):
        if lang.lower() in ("yml", "yaml") or re.search(r"^jobs:", body, re.M):
            return "pipeline.yml", body
    return None


def ci_report(run: dict, previous: dict | None) -> str:
    found = pipeline_of(run)
    if not found:
        return "The app found no YAML pipeline in the answer (no .yml file, no yaml block)."
    name, body = found
    out = [f"Pipeline {name}: {len(body.splitlines())} lines"]
    try:
        doc = yaml.safe_load(body)
    except yaml.YAMLError as e:
        return "\n".join(out + [f"YAML: INVALID ({_short(str(e))})"])
    if not isinstance(doc, dict):
        return "\n".join(out + ["YAML: valid but not a mapping (no workflow)"])
    on = doc.get("on", doc.get(True))  # YAML 1.1 reads the key `on` as True
    out.append(f"YAML: valid · triggers: {json.dumps(on, default=str)[:300]}")
    out.append(f"Top-level permissions: {json.dumps(doc.get('permissions'), default=str) if 'permissions' in doc else 'NONE'}"
               f" · concurrency: {'yes' if 'concurrency' in doc else 'no'}")
    jobs = doc.get("jobs") if isinstance(doc.get("jobs"), dict) else {}
    for jid, job in jobs.items():
        job = job if isinstance(job, dict) else {}
        steps = job.get("steps") if isinstance(job.get("steps"), list) else []
        extra = [f"needs {job['needs']}" if job.get("needs") else "", f"if {job['if']}" if job.get("if") else "",
                 f"environment {json.dumps(job['environment'], default=str)}" if job.get("environment") else "",
                 "permissions" if job.get("permissions") else "", f"timeout {job['timeout-minutes']}"
                 if job.get("timeout-minutes") else ""]
        out.append(f"Job {jid}: {len(steps)} step(s); " + "; ".join(x for x in extra if x))
    uses = re.findall(r"uses:\s*['\"]?([\w./-]+)@([\w.-]+)", body)
    counted = {f"{a}@{r}": uses.count((a, r)) for a, r in uses}
    out += _lines("Actions used", [f"{k}: {_pin(k.rsplit('@', 1)[1])}" + (f" (x{n})" if n > 1 else "")
                                   for k, n in counted.items()])
    secrets = sorted(set(re.findall(r"secrets\.([\w-]+)", body)))
    out.append(f"Secrets used: {', '.join(secrets) or 'none'}")
    if previous:
        prev = scripts_of(previous)
        called = sorted(set(re.findall(r"[\w./-]+\.sh\b", body)))
        out.append(f"Scripts of the previous step: {', '.join(prev) or 'none found'} · scripts called by the pipeline:"
                   f" {', '.join(called) or 'NONE'}")
    rc, msg = _tool(["actionlint", "-no-color", "-oneline"], body, ".yml")
    if rc is None:
        out.append(f"actionlint: {msg}")
    else:
        findings = [re.sub(r"^<file>:", "line ", x) for x in msg.splitlines() if x.strip()]
        out.append(f"actionlint: {len(findings)} finding(s)")
        out += [f"  - {f[:200]}" for f in findings[:MAX_LINES]]
    return "\n".join(out)


def _short(text: str, n: int = 200) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n - 1] + "…"


def _sql_of(run: dict) -> str:
    """The SQL of an answer: its .sql files, else the code blocks of its text, else the whole text."""
    sql_files = [v for k, v in _files(run).items() if k.endswith(".sql")]
    text = "\n".join(sql_files) if sql_files else run.get("response") or ""
    blocks = re.findall(r"```(?:sql)?[^\n]*\n(.*?)```", text, re.S | re.I)
    return "\n".join(blocks) if blocks else text


# ---------- Entry point ----------
def inspection(kind: str, run: dict, previous: dict | None) -> str:
    """The report given to the judge for one answer. kind = `inspect` in prompts/evaluation.yaml: page, compare and
    print are HTML pages (app/page_inspect.py), sql, shell and ci are code."""
    if kind == "sql":
        return sql_report(_sql_of(run))
    if kind == "sql_seed":  # inserts of a chained step: run after the schema written at the previous step
        if previous is None:
            return "The schema of the previous step was not found: the inserts are run alone.\n" + sql_report(_sql_of(run))
        return ("The schema of the previous step (the task) is run first, then the inserts of this answer.\n"
                + sql_report(_sql_of(previous) + "\n" + _sql_of(run)))
    if kind == "shell":
        return shell_report(run)
    if kind == "ci":
        return ci_report(run, previous)
    return page_inspect.inspection(kind, run, previous)
