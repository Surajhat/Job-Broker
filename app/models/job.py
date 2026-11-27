"""Jobs: what a team asks for."""

from dataclasses import dataclass

VALID_GPUS = (1, 2, 4, 8)

# Higher number = served first (only within one team, see scheduler/policy.py).
PRIORITIES = {"low": 0, "normal": 1, "high": 2}

# queued -> running -> succeeded | failed | cancelled
# A job on a node that is lost goes from running back to queued.
JOB_STATES = ("queued", "running", "succeeded", "failed", "cancelled")
FINISHED = ("succeeded", "failed", "cancelled")


@dataclass
class QueuedJob:
    """The parts of a waiting job that the scheduling rules need."""

    id: int
    team: str
    gpus: int
    priority: str
    submitted_at: int
