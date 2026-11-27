"""Replay a trace of job submissions through the broker on a simulated clock.

    python scripts/replay_trace.py            # full comparison, about 1.5 minutes
    python scripts/replay_trace.py --quick    # chosen policy, one seed, a few seconds
    python scripts/replay_trace.py other_trace.csv --seeds 1 2 3 4 5

The broker only ever sees the estimate. This file plays the part of the jobs:
it remembers `actual_minutes` and reports each job finished at that time.
"""

import argparse
import csv
import heapq
import json
import logging
import math
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # so "import app" works when this file is run directly

from app.config import Settings
from app.database.connection import connect
from app.database.queries import get_meta
from app.models.job import VALID_GPUS
from app.models.timestamps import parse_time
from app.provider.fake import FakeProvider
from app.services.broker import Broker
from app.services.costs import cost_report

DEFAULT_TRACE = ROOT / "data" / "01a_trace.csv"

STEP_S = 30  # the scheduler ticks at least this often
MAX_SIM_S = 60 * 24 * 3600  # stop if jobs are still unfinished after 60 days


@dataclass(frozen=True)
class TraceJob:
    key: str
    submitted_at: int
    team: str
    gpus: int
    estimated_minutes: int
    actual_minutes: int
    priority: str
    outcome: str


def load_trace(path: str) -> tuple[list[TraceJob], dict]:
    """Read and clean the trace. Returns (jobs in time order, report of fixes)."""
    jobs, seen = [], set()
    report = {"rows": 0, "invalid_gpus": [], "duplicates_dropped": 0,
              "non_utc_offsets": 0, "out_of_order": 0}
    previous = None
    with open(path, newline="") as handle:
        for line, row in enumerate(csv.DictReader(handle), start=2):
            report["rows"] += 1
            submitted_at = parse_time(row["submitted_at"])
            if not row["submitted_at"].endswith(("Z", "+00:00")):
                report["non_utc_offsets"] += 1
            if previous is not None and submitted_at < previous:
                report["out_of_order"] += 1
            previous = submitted_at

            gpus = int(row["gpus"])
            if gpus not in VALID_GPUS:
                report["invalid_gpus"].append({"line": line, "gpus": gpus})
                continue
            # Identical rows are treated as one client retrying: the trace has no
            # client key, so this is an assumption (see RUNBOOK.md).
            key = "|".join([str(submitted_at)] + [row[c] for c in (
                "team", "gpus", "estimated_minutes", "actual_minutes", "priority", "outcome")])
            if key in seen:
                report["duplicates_dropped"] += 1
                continue
            seen.add(key)
            jobs.append(TraceJob(key, submitted_at, row["team"], gpus,
                                 int(row["estimated_minutes"]), int(row["actual_minutes"]),
                                 row["priority"], row["outcome"]))
    return sorted(jobs, key=lambda j: j.submitted_at), report


def simulate(jobs: list[TraceJob], settings: Settings, seed: int, dedicated: bool = True,
             **provider_options) -> dict:
    start = jobs[0].submitted_at
    provider = FakeProvider(seed=seed, **provider_options)
    broker = Broker(connect(":memory:"), provider, settings, start_time=start,
                    dedicated=dedicated)

    running_ends = []  # heap of (end time, job id, started_at)
    trace_by_id: dict[int, TraceJob] = {}
    scheduled: set[tuple[int, int]] = set()  # (job id, started_at) already in the heap
    next_job, now, peak_nodes = 0, start, 0

    while True:
        broker.tick(now)  # first move the clock, so events below get this time
        changed = False
        while running_ends and running_ends[0][0] <= now:
            _, job_id, started_at = heapq.heappop(running_ends)
            job = broker.get_job(job_id)
            if job["state"] != "running" or job["started_at"] != started_at:
                continue  # that run was lost with its node
            outcome = trace_by_id[job_id].outcome
            if outcome == "cancelled":
                broker.cancel(job_id)
            else:
                broker.complete(job_id, outcome)
            changed = True
        while next_job < len(jobs) and jobs[next_job].submitted_at <= now:
            item = jobs[next_job]
            created, _ = broker.submit(item.team, item.key, item.gpus,
                                       item.estimated_minutes, item.priority)
            trace_by_id[created["id"]] = item
            next_job += 1
            changed = True
        if changed:
            broker.tick(now)

        # Learn about newly started jobs and note when each will end.
        started = broker.db.execute("SELECT id, started_at FROM jobs WHERE state='running'")
        for job_id, started_at in started.fetchall():
            if (job_id, started_at) not in scheduled:
                scheduled.add((job_id, started_at))
                end = started_at + trace_by_id[job_id].actual_minutes * 60
                heapq.heappush(running_ends, (end, job_id, started_at))

        alive = len(broker.nodes())
        peak_nodes = max(peak_nodes, alive)
        unfinished = broker.db.execute(
            "SELECT COUNT(*) FROM jobs WHERE state IN ('queued','running')"
        ).fetchone()[0]
        if next_job == len(jobs) and not unfinished and not alive:
            break
        if now - start > MAX_SIM_S:
            raise RuntimeError(f"{unfinished} jobs still unfinished after 60 simulated days")

        # Jump to whatever happens next.
        candidates = [now + STEP_S]
        if next_job < len(jobs):
            candidates.append(jobs[next_job].submitted_at)
        if running_ends:
            candidates.append(running_ends[0][0])
        now = max(now + 1, min(candidates))

    return _summarise(broker, provider, now, peak_nodes)


def percentile(values: list[float], percent: int) -> float:
    """Nearest-rank percentile: always one of the real values."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(percent / 100 * len(ordered)) - 1)]


def wait_stats(waits_s: list[int]) -> dict:
    minutes = [w / 60 for w in waits_s]
    return {
        "jobs": len(minutes),
        "p50": percentile(minutes, 50),
        "p90": percentile(minutes, 90),
        "p99": percentile(minutes, 99),
        "max": max(minutes),
        "within_10min_pct": 100 * sum(m <= 10 for m in minutes) / len(minutes),
    }


def _summarise(broker: Broker, provider: FakeProvider, now: int, peak_nodes: int) -> dict:
    # Wait = submit until first start. A job cancelled while queued would have
    # no start, but the replay only cancels jobs after they ran.
    rows = broker.db.execute(
        """SELECT j.team, MIN(r.started_at) - j.submitted_at AS wait
           FROM jobs j JOIN runs r ON r.job_id=j.id GROUP BY j.id"""
    ).fetchall()
    teams = sorted({r["team"] for r in rows})
    report = cost_report(broker.db, now, 0, now + 3600)
    return {
        "waits": {t: wait_stats([r["wait"] for r in rows if r["team"] == t]) for t in teams}
        | {"ALL": wait_stats([r["wait"] for r in rows])},
        "cost": report,
        "provider_bill": round(provider.total_bill(now + 3600), 4),
        "nodes_launched": len(provider.all_nodes(now)),
        "peak_nodes": peak_nodes,
        "capacity_errors": get_meta(broker.db, "capacity_errors_total", 0),
    }


# ---------------------------------------------------------------- command line

POLICIES = {
    # name: (settings changes, dedicated nodes)
    "chosen: one team per node, 5 min idle": ({}, True),
    "alternative: shared nodes (BREAKS security rule)": ({}, False),
    "idle timeout 0 min": ({"idle_timeout_s": 0}, True),
    "idle timeout 10 min": ({"idle_timeout_s": 600}, True),
    "idle timeout 20 min": ({"idle_timeout_s": 1200}, True),
    "no per-team slot cap": ({"max_nodes_per_team": 10}, True),
    "size nodes for waiting jobs only (first design)": ({"grow_after_nodes": 10}, True),
}


def compare(jobs, seeds, policies=POLICIES) -> dict:
    results = {}
    for name, (changes, dedicated) in policies.items():
        runs = [simulate(jobs, Settings(**changes), seed, dedicated) for seed in seeds]
        results[name] = runs
    return results


def print_report(cleaning: dict, results: dict, seeds: list[int]) -> None:
    print("Trace cleaning:", json.dumps(cleaning))

    chosen = next(iter(results.values()))[0]
    print(f"\n## Chosen policy, seed {seeds[0]}: wait in minutes")
    print(f"{'team':10}{'jobs':>6}{'p50':>8}{'p90':>8}{'p99':>8}{'max':>8}{'<=10min':>9}")
    for team, s in chosen["waits"].items():
        print(f"{team:10}{s['jobs']:6}{s['p50']:8.1f}{s['p90']:8.1f}{s['p99']:8.1f}"
              f"{s['max']:8.1f}{s['within_10min_pct']:8.0f}%")

    print(f"\n## Chosen policy, seed {seeds[0]}: cost")
    print(f"{'team':15}{'GPU-hours':>11}{'busy $':>10}{'overhead $':>12}{'total $':>10}")
    for team, c in (chosen["cost"]["teams"] | {"TOTAL": chosen["cost"]["totals"]}).items():
        print(f"{team:15}{c['gpu_hours']:11.1f}{c['busy_cost']:10.2f}"
              f"{c['overhead_cost']:12.2f}{c['total_cost']:10.2f}")
    print(f"provider bill: ${chosen['provider_bill']:.2f}   "
          f"nodes launched: {chosen['nodes_launched']}   peak alive: {chosen['peak_nodes']}   "
          f"capacity errors: {chosen['capacity_errors']}")

    print(f"\n## Policy comparison, mean of seeds {seeds} (wait in minutes, all teams)")
    print(f"{'policy':50}{'cost $':>9}{'p50':>7}{'p90':>7}{'p99':>8}{'<=10min':>9}")
    for name, runs in results.items():
        def mean(get, runs=runs):
            return statistics.mean(get(r) for r in runs)

        print(f"{name:50}{mean(lambda r: r['provider_bill']):9.0f}"
              f"{mean(lambda r: r['waits']['ALL']['p50']):7.1f}"
              f"{mean(lambda r: r['waits']['ALL']['p90']):7.1f}"
              f"{mean(lambda r: r['waits']['ALL']['p99']):8.1f}"
              f"{mean(lambda r: r['waits']['ALL']['within_10min_pct']):8.0f}%")

    if len(results) < 2:
        return
    print("\n## p90 wait per team, chosen vs shared (mean of seeds)")
    names = list(results)[:2]
    for team in chosen["waits"]:
        values = [statistics.mean(r["waits"][team]["p90"] for r in results[n]) for n in names]
        print(f"{team:10} chosen {values[0]:7.1f}   shared {values[1]:7.1f}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("trace", nargs="?", default=str(DEFAULT_TRACE))
    parser.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    parser.add_argument("--quick", action="store_true", help="one seed, no comparison")
    args = parser.parse_args()
    seeds = args.seeds[:1] if args.quick else args.seeds
    policies = dict(list(POLICIES.items())[:1]) if args.quick else POLICIES
    logging.getLogger("broker").setLevel(logging.CRITICAL)  # only the report matters here
    jobs, cleaning = load_trace(args.trace)
    print_report(cleaning, compare(jobs, seeds, policies), seeds)


if __name__ == "__main__":
    main()
