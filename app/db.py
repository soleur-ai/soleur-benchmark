"""SQLite minimal (stdlib). Un verrou protège la connexion partagée."""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS campaigns (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  created_at TEXT NOT NULL,
  finished_at TEXT,
  status TEXT NOT NULL,              -- running | done | cancelled
  prompts_version TEXT NOT NULL,
  config_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  campaign_id INTEGER NOT NULL REFERENCES campaigns(id),
  model TEXT NOT NULL,
  harness TEXT NOT NULL,
  prompt_id TEXT NOT NULL,
  domain TEXT NOT NULL,
  repetition INTEGER NOT NULL,
  status TEXT NOT NULL,              -- pending | running | success | error | cancelled
  attempts INTEGER NOT NULL DEFAULT 0,
  started_at TEXT,
  ended_at TEXT,
  latency_s REAL,
  ttft_s REAL,
  tokens_in INTEGER,
  tokens_out INTEGER,
  tokens_estimated INTEGER NOT NULL DEFAULT 0,
  cost_usd REAL,
  response TEXT,
  error TEXT,
  checks_json TEXT,
  passed INTEGER,                    -- 1 / 0 / NULL (note manuelle)
  tokens_per_s REAL,                 -- vitesse de génération (Ollama natif)
  finish_reason TEXT,                -- stop | length (réponse tronquée par le contexte)
  vram_mb INTEGER,
  gpu_pct INTEGER,                   -- part du modèle sur le GPU (< 100 : une partie sur CPU)
  num_ctx INTEGER,                   -- fenêtre de contexte demandée (tokens) ; NULL = non applicable
  files_json TEXT,                   -- harnais : fichiers produits {"files": {chemin: contenu}, "skipped": [...]}
  llm_calls INTEGER,                 -- harnais : nombre d'appels au modèle vus par le proxy
  cpu_pct REAL,                      -- charge moyenne du processeur pendant l'essai (%)
  gpu_util_pct REAL,                 -- utilisation moyenne de la carte graphique NVIDIA pendant l'essai (%)
  vram_peak_mb INTEGER,              -- mémoire vidéo utilisée au plus haut sur la machine (Mo)
  ram_model_mb INTEGER               -- part du modèle en mémoire vive (hors carte graphique), selon Ollama (Mo)
);
CREATE INDEX IF NOT EXISTS idx_runs_campaign ON runs(campaign_id);
-- Avis manuels de la personne de ce PC sur un critère (onglet Comparer). Ceux des autres : branche resultats, dossier avis/.
-- Un avis porte sur une configuration (prompt × modèle × harnais × PC qui a fait les essais), pas sur un essai.
CREATE TABLE IF NOT EXISTS reviews (
  prompt_id TEXT NOT NULL,
  model TEXT NOT NULL,
  harness TEXT NOT NULL,
  pc TEXT NOT NULL,
  criterion TEXT NOT NULL,
  verdict TEXT,                      -- ok | ko | doute | NULL (commentaire seul)
  comment TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL,
  PRIMARY KEY (prompt_id, model, harness, pc, criterion)
);
-- Team notes on one AI judge or one model (not on an answer): Compare › Criteria and the model drawer.
-- One editable note per person (PC) and target; shared like the reviews, in notes/ on the resultats branch.
CREATE TABLE IF NOT EXISTS notes (
  scope TEXT NOT NULL,               -- judge | model
  target TEXT NOT NULL,              -- judge id (config/judge.yaml) or model id
  pc TEXT NOT NULL,
  comment TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL,
  PRIMARY KEY (scope, target, pc)
);
-- AI judge grades (app/judge.py): one per answer and per judge, kept on this PC.
CREATE TABLE IF NOT EXISTS judgments (
  run_id INTEGER NOT NULL,
  judge TEXT NOT NULL,               -- judge model id (config/judge.yaml)
  mode TEXT NOT NULL,                -- api (text only) | harness (the judge ran tools, e.g. in OpenCode)
  criteria_version TEXT,             -- hash of prompts/evaluation.yaml when judged
  created_at TEXT NOT NULL,
  verdict TEXT NOT NULL,             -- pass | partial | fail | n/a | error
  scores_json TEXT NOT NULL,         -- [{id, label, score 1-5 or null}]
  issues_json TEXT NOT NULL,         -- reasons given by the judge
  error TEXT,                        -- why the grade failed (verdict = error)
  answer_cut INTEGER NOT NULL DEFAULT 0,
  tokens_in INTEGER,
  tokens_out INTEGER,
  cost_usd REAL,
  latency_s REAL,
  llm_calls INTEGER,                 -- harness mode: model calls made by the judge (steps)
  steps_json TEXT,                   -- harness mode: [[tokens in, tokens out], ...] of each call
  PRIMARY KEY (run_id, judge)
);
-- One-line profile of a model written by the AI judge from the computed strengths (app/model_summary.py).
CREATE TABLE IF NOT EXISTS model_summaries (
  config TEXT NOT NULL,              -- "<model>|<harness>"
  judge TEXT NOT NULL,
  stats_hash TEXT NOT NULL,          -- hash of the statistics it was written from: another hash = out of date
  created_at TEXT NOT NULL,
  summary TEXT NOT NULL,
  tags_json TEXT NOT NULL,           -- keys "domain:<id>" / "skill:<id>" picked among the computed candidates
  tokens_in INTEGER,
  tokens_out INTEGER,
  cost_usd REAL,
  PRIMARY KEY (config)
);
"""


class DB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(SCHEMA)
            # Bases créées avant l'ajout de la colonne num_ctx : on l'ajoute.
            cols = {r[1] for r in self._conn.execute("PRAGMA table_info(runs)")}
            if "num_ctx" not in cols:
                self._conn.execute("ALTER TABLE runs ADD COLUMN num_ctx INTEGER")
            for col, typ in (("files_json", "TEXT"), ("llm_calls", "INTEGER"), ("cpu_pct", "REAL"), ("gpu_util_pct", "REAL"),
                             ("vram_peak_mb", "INTEGER"), ("ram_model_mb", "INTEGER"),
                             # Chained prompts: the prompt actually sent, with the previous answer filled in.
                             ("prompt_text", "TEXT")):
                if col not in cols:
                    self._conn.execute(f"ALTER TABLE runs ADD COLUMN {col} {typ}")
            # Partage avec l'équipe (app/share.py) : en cours | ok | erreur | non partagé, fichier, message.
            ccols = {r[1] for r in self._conn.execute("PRAGMA table_info(campaigns)")}
            for col in ("share_status", "share_file", "share_error", "machine_json"):
                if col not in ccols:
                    self._conn.execute(f"ALTER TABLE campaigns ADD COLUMN {col} TEXT")
            jcols = {r[1] for r in self._conn.execute("PRAGMA table_info(judgments)")}
            for col, typ in (("llm_calls", "INTEGER"), ("steps_json", "TEXT")):  # judge steps (harness mode)
                if col not in jcols:
                    self._conn.execute(f"ALTER TABLE judgments ADD COLUMN {col} {typ}")
            self._conn.commit()

    def execute(self, sql: str, params: tuple = ()) -> int:
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur.lastrowid

    def executemany(self, sql: str, rows: list[tuple]) -> None:
        with self._lock:
            self._conn.executemany(sql, rows)
            self._conn.commit()

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple = ()) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None
