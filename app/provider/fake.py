"""A fake cloud provider.

It keeps its own database, separate from the broker's, because a real cloud
keeps running (and billing) while the broker is stopped.

Randomness is derived from (seed, what is being decided), not from one shared
random stream. So the same seed gives the same capacity outages at the same
simulated times, even when two scheduling policies make different calls.

Additions to the interface in the exercise (an assumption, but real clouds
have both): launch_node takes a client token that makes retries safe,
list_nodes returns the live nodes, and find_node looks up any one node.
"""

import random
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from app.models.node import MIN_BILLED_S, NODE_TYPES

BOOT_MIN_S, BOOT_MAX_S = 240, 480  # ready after 4 to 8 minutes
BOOT_FAILURE_REPORT_S = 900  # a failed boot is reported after 15 minutes
BOOT_FAILURE_RATE = 0.03

# Capacity outages come in bursts: time is cut into blocks, and an outage that
# starts in one block lasts for 1 to MAX_OUTAGE_BLOCKS blocks.
OUTAGE_BLOCK_S = 600
OUTAGE_START_RATE = 0.02
MAX_OUTAGE_BLOCKS = 4


class CapacityUnavailable(Exception):
    """The provider has no machine of this type to give right now."""


@dataclass(frozen=True)
class ProviderNode:
    node_id: str
    token: str
    node_type: str
    status: str  # pending | ready | failed | terminated
    launched_at: int
    ended_at: int | None  # billing stops here (before the 10-minute minimum)


class FakeProvider:
    def __init__(self, path=":memory:", seed=1, boot_failure_rate=BOOT_FAILURE_RATE,
                 outage_start_rate=OUTAGE_START_RATE):
        self.seed = seed
        self.boot_failure_rate = boot_failure_rate
        self.outage_start_rate = outage_start_rate
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.db:
            self.db.execute(
                """CREATE TABLE IF NOT EXISTS nodes(
                     seq INTEGER PRIMARY KEY AUTOINCREMENT,
                     token TEXT NOT NULL UNIQUE,
                     node_type TEXT NOT NULL,
                     launched_at INTEGER NOT NULL,
                     ready_at INTEGER,          -- NULL if the boot will fail
                     terminated_at INTEGER)"""
            )

    def _random(self, *key) -> random.Random:
        return random.Random(":".join(str(part) for part in (self.seed, *key)))

    def has_capacity(self, node_type: str, now: int) -> bool:
        block = now // OUTAGE_BLOCK_S
        # Look back for an outage that started earlier and still covers this block.
        for age in range(MAX_OUTAGE_BLOCKS):
            rng = self._random("outage", node_type, block - age)
            if rng.random() < self.outage_start_rate and rng.randint(1, MAX_OUTAGE_BLOCKS) > age:
                return False
        return True

    def launch_node(self, node_type: str, token: str, now: int) -> str:
        """Start a node. Calling again with the same token returns the same node."""
        existing = self.db.execute("SELECT seq FROM nodes WHERE token=?", (token,)).fetchone()
        if existing:
            return f"p-{existing['seq']}"
        if node_type not in NODE_TYPES:
            raise ValueError(f"unknown node type {node_type}")
        if not self.has_capacity(node_type, now):
            raise CapacityUnavailable(node_type)

        launch_number = self.db.execute("SELECT COUNT(*) FROM nodes").fetchone()[0]
        rng = self._random("boot", launch_number)
        fails = rng.random() < self.boot_failure_rate
        ready_at = None if fails else now + rng.randint(BOOT_MIN_S, BOOT_MAX_S)
        with self.db:
            cursor = self.db.execute(
                "INSERT INTO nodes(token, node_type, launched_at, ready_at) VALUES (?,?,?,?)",
                (token, node_type, now, ready_at),
            )
        return f"p-{cursor.lastrowid}"

    def terminate_node(self, node_id: str, now: int) -> None:
        """Give a node back. Safe to call more than once."""
        row = self.db.execute("SELECT * FROM nodes WHERE seq=?", (int(node_id[2:]),)).fetchone()
        if row is None or self._view(row, now).ended_at is not None:
            return
        with self.db:
            self.db.execute("UPDATE nodes SET terminated_at=? WHERE seq=?", (now, row["seq"]))

    def list_nodes(self, now: int) -> list[ProviderNode]:
        """Nodes that are alive (and billing) at `now`."""
        rows = self.db.execute(
            """SELECT * FROM nodes WHERE terminated_at IS NULL
               AND (ready_at IS NOT NULL OR launched_at > ?) ORDER BY seq""",
            (now - BOOT_FAILURE_REPORT_S,),
        )
        return [self._view(row, now) for row in rows]

    def find_node(self, token: str, now: int) -> ProviderNode | None:
        """Any node, alive or not, by the token it was launched with."""
        row = self.db.execute("SELECT * FROM nodes WHERE token=?", (token,)).fetchone()
        return self._view(row, now) if row else None

    def all_nodes(self, now: int) -> list[ProviderNode]:
        return [self._view(r, now) for r in self.db.execute("SELECT * FROM nodes ORDER BY seq")]

    @staticmethod
    def _view(row, now: int) -> ProviderNode:
        ended_at = row["terminated_at"]
        boot_failed_at = row["launched_at"] + BOOT_FAILURE_REPORT_S
        if ended_at is not None:
            status = "terminated"
        elif row["ready_at"] is None and now >= boot_failed_at:
            status, ended_at = "failed", boot_failed_at
        elif row["ready_at"] is not None and now >= row["ready_at"]:
            status = "ready"
        else:
            status = "pending"
        return ProviderNode(f"p-{row['seq']}", row["token"], row["node_type"],
                            status, row["launched_at"], ended_at)

    def total_bill(self, now: int) -> float:
        """What the provider would charge up to `now`. Used to check our report."""
        total = 0.0
        for node in self.all_nodes(now):
            if node.ended_at is None:
                seconds = now - node.launched_at
            else:
                seconds = max(node.ended_at - node.launched_at, MIN_BILLED_S)
            total += seconds / 3600 * NODE_TYPES[node.node_type].price_per_hour
        return total
