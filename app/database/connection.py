"""Opening the database and creating its tables.

Everything that must survive a restart lives here: jobs, nodes, every run of a
job (the cost history is built from these) and the simulated clock.
"""

import sqlite3
from pathlib import Path

# Raise this when the tables change. Old code then refuses the newer database.
SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value INTEGER NOT NULL);

CREATE TABLE IF NOT EXISTS jobs(
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  team         TEXT NOT NULL,
  client_key   TEXT NOT NULL,
  gpus         INTEGER NOT NULL,
  estimate_s   INTEGER NOT NULL,
  priority     TEXT NOT NULL,
  state        TEXT NOT NULL,  -- queued | running | succeeded | failed | cancelled
  node_id      INTEGER REFERENCES nodes(id),
  submitted_at INTEGER NOT NULL,
  started_at   INTEGER,
  finished_at  INTEGER,
  UNIQUE(team, client_key)     -- the database itself forbids duplicate submits
);
CREATE INDEX IF NOT EXISTS jobs_by_state ON jobs(state);
CREATE INDEX IF NOT EXISTS jobs_by_node ON jobs(node_id, state);

CREATE TABLE IF NOT EXISTS nodes(
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  token         TEXT NOT NULL UNIQUE,  -- sent to the provider with the launch
  provider_id   TEXT,
  node_type     TEXT NOT NULL,
  team          TEXT NOT NULL,         -- fixed for the node's whole life
  state         TEXT NOT NULL,  -- requested | booting | ready | terminated | failed | aborted
  launched_at   INTEGER NOT NULL,
  ready_at      INTEGER,
  idle_since    INTEGER,
  terminated_at INTEGER
);
CREATE INDEX IF NOT EXISTS nodes_by_state ON nodes(state);

-- One row each time a job runs on a node.
CREATE TABLE IF NOT EXISTS runs(
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id     INTEGER NOT NULL REFERENCES jobs(id),
  node_id    INTEGER NOT NULL REFERENCES nodes(id),
  started_at INTEGER NOT NULL,
  ended_at   INTEGER
);

-- When the provider said "no capacity", wait before asking again.
CREATE TABLE IF NOT EXISTS backoff(
  node_type TEXT PRIMARY KEY,
  failures  INTEGER NOT NULL,
  retry_at  INTEGER NOT NULL
);
"""


def connect(path: str) -> sqlite3.Connection:
    """Open the database at `path`, creating it if needed. ":memory:" is for tests."""
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, check_same_thread=False)
    db.row_factory = sqlite3.Row
    if path != ":memory:":
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")  # a committed change survives a power cut

    has_meta = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
    ).fetchone()
    if has_meta:
        row = db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        if row and row[0] != SCHEMA_VERSION:
            # Protects against rolling back to old code on a newer database.
            raise RuntimeError(f"database schema {row[0]}, this code needs {SCHEMA_VERSION}")
    db.executescript(SCHEMA)
    with db:
        db.execute("INSERT OR IGNORE INTO meta VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
    return db
