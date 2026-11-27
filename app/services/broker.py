"""The broker: what teams can do with jobs, plus the simulated clock.

All state is in the database and nothing important is kept in memory, which is
why stopping and starting the service is safe.
"""

import threading

from app.config import Settings
from app.database.queries import alive_nodes, get_meta, set_meta, start_idle_timer_if_empty
from app.logs import log_event
from app.models.errors import Conflict, InvalidRequest, NotFound
from app.models.job import FINISHED, PRIORITIES, VALID_GPUS
from app.scheduler.scheduler import Scheduler


class Broker:
    def __init__(self, db, provider, settings: Settings, start_time: int = 0,
                 dedicated: bool = True):
        """`start_time` is used only for a new database; otherwise the saved
        clock carries on. `dedicated=False` lets teams share nodes: that breaks
        the security rule and exists only so the replay can measure what the
        rule costs. The HTTP service has no setting for it."""
        self.db = db
        self.settings = settings
        self.scheduler = Scheduler(db, provider, settings, dedicated)
        # Every public method takes this lock, so API requests and the ticker
        # thread never change state at the same time.
        self.lock = threading.RLock()
        with self.db:
            if get_meta(db, "now") is None:
                set_meta(db, "now", start_time)

    # ------------------------------------------------------------------ clock

    @property
    def now(self) -> int:
        with self.lock:  # the database connection is shared between threads
            return get_meta(self.db, "now")

    def tick(self, now: int) -> None:
        """Move the clock to `now` (never backwards) and run the scheduler once."""
        with self.lock:
            with self.db:
                set_meta(self.db, "now", max(now, self.now))  # saved before it is used
            self.scheduler.run(self.now)

    # ---------------------------------------------------------- job lifecycle

    def submit(self, team: str, client_key: str, gpus: int, estimated_minutes: int,
               priority: str = "normal") -> tuple[dict, bool]:
        """Returns (job, created). A repeated client_key returns the first job."""
        if not team or not client_key:
            raise InvalidRequest("team and client_key are required")
        if gpus not in VALID_GPUS:
            raise InvalidRequest(f"gpus must be one of {VALID_GPUS}")
        if estimated_minutes <= 0:
            raise InvalidRequest("estimated_minutes must be positive")
        if priority not in PRIORITIES:
            raise InvalidRequest(f"priority must be one of {list(PRIORITIES)}")

        wanted = (gpus, estimated_minutes * 60, priority)
        with self.lock:
            existing = self.db.execute(
                "SELECT * FROM jobs WHERE team=? AND client_key=?", (team, client_key)
            ).fetchone()
            if existing:
                if (existing["gpus"], existing["estimate_s"], existing["priority"]) != wanted:
                    raise Conflict("client_key was already used for a different job")
                return dict(existing), False
            with self.db:
                job_id = self.db.execute(
                    """INSERT INTO jobs(team, client_key, gpus, estimate_s, priority,
                                        state, submitted_at)
                       VALUES (?,?,?,?,?,'queued',?)""",
                    (team, client_key, *wanted, self.now),
                ).lastrowid
            log_event("job_queued", job_id=job_id, team=team, gpus=gpus)
            return self.get_job(job_id), True

    def get_job(self, job_id: int) -> dict:
        with self.lock:
            row = self.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise NotFound(f"no job {job_id}")
        return dict(row)

    def cancel(self, job_id: int) -> dict:
        with self.lock:
            job = self.get_job(job_id)
            if job["state"] == "cancelled":
                return job  # cancelling twice is fine
            if job["state"] in FINISHED:
                raise Conflict(f"job already {job['state']}")
            self._finish(job, "cancelled")
            return self.get_job(job_id)

    def complete(self, job_id: int, outcome: str) -> dict:
        """The (simulated) job reports that it ended."""
        if outcome not in ("succeeded", "failed"):
            raise InvalidRequest("outcome must be succeeded or failed")
        with self.lock:
            job = self.get_job(job_id)
            if job["state"] == outcome:
                return job  # a repeated report is fine
            if job["state"] != "running":
                raise Conflict(f"job is {job['state']}, not running")
            self._finish(job, outcome)
            return self.get_job(job_id)

    def _finish(self, job: dict, state: str) -> None:
        now = self.now
        with self.db:
            self.db.execute("UPDATE jobs SET state=?, finished_at=? WHERE id=?",
                            (state, now, job["id"]))
            if job["state"] == "running":
                self.db.execute("UPDATE runs SET ended_at=? WHERE job_id=? AND ended_at IS NULL",
                                (now, job["id"]))
                start_idle_timer_if_empty(self.db, job["node_id"], now)
        log_event("job_finished", job_id=job["id"], team=job["team"], state=state)

    # --------------------------------------------------------------- queries

    def queue(self) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY id")
            return [dict(r) for r in rows]

    def nodes(self) -> list[dict]:
        """Alive nodes, with the number of GPUs in use on each."""
        with self.lock:
            return alive_nodes(self.db)
