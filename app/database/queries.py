"""Database reads and small writes used in more than one place."""

from app.models.job import QueuedJob
from app.models.node import ALIVE, NODE_TYPES


def get_meta(db, key: str, default=None):
    """Read one value from the key-value `meta` table (the clock, counters)."""
    row = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def set_meta(db, key: str, value: int) -> None:
    db.execute(
        "INSERT INTO meta VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def add_to_counter(db, key: str) -> None:
    set_meta(db, key, get_meta(db, key, 0) + 1)


def alive_nodes(db) -> list[dict]:
    """Nodes that exist or are being launched, with `gpus` (size) and `used_gpus`."""
    rows = db.execute(
        f"""SELECT n.*, COALESCE(SUM(j.gpus), 0) AS used_gpus
            FROM nodes n LEFT JOIN jobs j ON j.node_id=n.id AND j.state='running'
            WHERE n.state IN {ALIVE} GROUP BY n.id ORDER BY n.id"""
    )
    return [dict(r, gpus=NODE_TYPES[r["node_type"]].gpus) for r in rows]


def queued_jobs(db) -> list[QueuedJob]:
    rows = db.execute(
        "SELECT id, team, gpus, priority, submitted_at FROM jobs WHERE state='queued'"
    )
    return [QueuedJob(**dict(r)) for r in rows]


def running_gpus_by_team(db) -> dict[str, int]:
    rows = db.execute("SELECT team, SUM(gpus) FROM jobs WHERE state='running' GROUP BY team")
    return dict(rows.fetchall())


def start_idle_timer_if_empty(db, node_id: int, now: int) -> None:
    """A job just left this node. If nothing else runs there, it is idle from now."""
    db.execute(
        """UPDATE nodes SET idle_since=? WHERE id=? AND state='ready' AND NOT EXISTS
             (SELECT 1 FROM jobs WHERE node_id=? AND state='running')""",
        (now, node_id, node_id),
    )
