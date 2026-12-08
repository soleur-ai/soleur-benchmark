"""scripts/clean_test_campaigns.py removes only the fake test campaigns."""
import importlib.util
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_clean_keeps_real_campaigns(tmp_path):
    from app.db import DB
    path = tmp_path / "bench.sqlite"
    DB(path)
    c = sqlite3.connect(path)
    for name, cfg in [("real", '{"models": ["mistral-medium-3.5-128b"]}'), ("judged", "{}"),
                      ("e2e", '{"models": ["good-model", "bad-model"]}'), ("mix", '{"models": ["good-model", "gemma4:e4b"]}')]:
        c.execute("INSERT INTO campaigns (name, created_at, status, prompts_version, config_json) VALUES (?, 'x', 'done', 'v', ?)", (name, cfg))
    c.execute("INSERT INTO runs (campaign_id, model, harness, prompt_id, domain, repetition, status, response)"
              " VALUES (2, 'good-model', 'direct', 'p', 'd', 1, 'success', 'Sorry')")
    c.commit()
    c.close()
    spec = importlib.util.spec_from_file_location("clean", ROOT / "scripts" / "clean_test_campaigns.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert [n for _, n in mod.clean(path)] == ["judged", "e2e"]
    c = sqlite3.connect(path)
    assert [n for (n,) in c.execute("SELECT name FROM campaigns ORDER BY id")] == ["real", "mix"]
    assert c.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0
    assert (tmp_path / "bench.sqlite.bak").is_file()
