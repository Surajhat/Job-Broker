"""Scheduling decisions as plain functions: no database, no provider, no clock.

They take simple objects and return a decision, so each rule can be read and
tested on its own. scheduler.py carries the decisions out.

The fairness rules:
  1. Between teams: the team using the least goes first. Priority is NOT
     compared between teams, so marking everything "high" gains nothing.
  2. Within a team: higher priority first, then oldest. A job that has waited
     `aging_s` is ranked one level higher, so low priority is not starved.
  3. Smaller jobs may overtake a job that does not fit yet, but only until it
     has waited `starvation_s`. After that the team's nodes drain for it.
  4. No team may hold more than `max_nodes_per_team` node slots.
"""

from app.config import Settings
from app.models.job import PRIORITIES, QueuedJob
from app.models.node import NODE_TYPES, NodeSpace


def queue_order(job: QueuedJob, now: int, settings: Settings):
    """Sort key for jobs of one team (rule 2)."""
    rank = PRIORITIES[job.priority]
    if now - job.submitted_at >= settings.aging_s:
        rank += 1
    return (-rank, job.submitted_at, job.id)


def best_fit(job: QueuedJob, nodes: list[NodeSpace], dedicated: bool) -> NodeSpace | None:
    """The fitting node with the least free room, which keeps big gaps for big jobs.

    With `dedicated` (the security rule) a job only fits its own team's nodes.
    """
    fitting = [
        n for n in nodes
        if n.free_gpus >= job.gpus and (not dedicated or n.team == job.team)
    ]
    return min(fitting, key=lambda n: (n.free_gpus, n.node_id or 0), default=None)


def next_placement(queued: list[QueuedJob], ready: list[NodeSpace], running_gpus: dict[str, int],
                   now: int, settings: Settings, dedicated: bool = True):
    """Pick one (job, node) to start now, or None. Call again after applying it."""
    by_team: dict[str, list[QueuedJob]] = {}
    for job in queued:
        by_team.setdefault(job.team, []).append(job)

    def team_order(team):  # rule 1; ties go to the team that has waited longest
        return (running_gpus.get(team, 0), min(j.submitted_at for j in by_team[team]), team)

    for team in sorted(by_team, key=team_order):
        for job in sorted(by_team[team], key=lambda j: queue_order(j, now, settings)):
            node = best_fit(job, ready, dedicated)
            if node:
                return job, node
            if now - job.submitted_at >= settings.starvation_s:
                break  # rule 3: nobody behind this job in the team may overtake it
    return None


def uncovered_jobs(queued: list[QueuedJob], space: list[NodeSpace], now: int,
                   settings: Settings, dedicated: bool = True) -> list[QueuedJob]:
    """Queued jobs that do not fit in free room on nodes we already have or are booting.

    Counting booting nodes stops us launching twice for the same job.
    """
    space = [NodeSpace(n.node_id, n.team, n.node_type, n.free_gpus) for n in space]  # copy
    left_over = []
    for job in sorted(queued, key=lambda j: queue_order(j, now, settings)):
        node = best_fit(job, space, dedicated)
        if node:
            node.free_gpus -= job.gpus
        else:
            left_over.append(job)
    return left_over


def node_type_preference(jobs: list[QueuedJob], min_gpus: int = 0) -> list[str]:
    """Node types to try for one team's uncovered jobs, best choice first.

    Best: the smallest type that holds all waiting demand, or `min_gpus` if
    that is larger (gpu-l if nothing is big enough). The rest are fallbacks,
    cheapest first, that at least fit the first job. `jobs` must already be in
    queue order.
    """
    demand = max(sum(job.gpus for job in jobs), min_gpus)
    by_size = sorted(NODE_TYPES.values(), key=lambda t: t.gpus)
    best = next((t for t in by_size if t.gpus >= demand), by_size[-1])
    others = [t for t in by_size if t != best and t.gpus >= jobs[0].gpus]
    return [best.name] + [t.name for t in sorted(others, key=lambda t: t.price_per_hour)]
