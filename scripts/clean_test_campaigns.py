"""Remove the fake campaigns that the test suite wrote to this PC's database before tests/conftest.py existed.

Run it from the repository root, with the app stopped:
    python scripts/clean_test_campaigns.py            (uses DATA_DIR, else data/)
    python scripts/clean_test_campaigns.py path/to/bench.sqlite

Deleted: campaigns named judged / cut / plain, and campaigns that only use the fake test models.
A campaign with at least one real model is kept. A backup is written next to the database (.bak).
"""
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

FAKE_MODELS = {"good-model", "bad-model", "native-model", "nope", "extra-model:3b"}
FAKE_NAMES = {"judged", "cut", "plain"}


def fake_campaigns(db: sqlite3.Connection) -> list[tuple[int, str]]:
    found = []
    for cid, name, cfg in db.execute("SELECT id, name, config_json FROM campaigns"):
        used = set(json.loads(cfg or "{}").get("models") or [])
        used |= {m for (m,) in db.execute("SELECT DISTINCT model FROM runs WHERE campaign_id=?", (cid,))}
        if name in FAKE_NAMES or (used and used <= FAKE_MODELS):
            found.append((cid, name))
    return found


def clean(db_path: Path) -> list[tuple[int, str]]:
    shutil.copy(db_path, db_path.with_name(db_path.name + ".bak"))
    db = sqlite3.connect(db_path)
    found = fake_campaigns(db)
    for cid, _ in found:
        db.execute("DELETE FROM judgments WHERE run_id IN (SELECT id FROM runs WHERE campaign_id=?)", (cid,))
        db.execute("DELETE FROM runs WHERE campaign_id=?", (cid,))
        db.execute("DELETE FROM campaigns WHERE id=?", (cid,))
    db.commit()
    db.close()
    return found


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(os.environ.get("DATA_DIR") or "data") / "bench.sqlite"
    if not path.is_file():
        sys.exit(f"Database not found: {path} (run from the repository root, or give its path)")
    found = clean(path)
    for cid, name in found:
        print(f"deleted campaign {cid}: {name}")
    print(f"{len(found)} fake campaign(s) deleted. Backup: {path}.bak")


if __name__ == "__main__":
    main()
