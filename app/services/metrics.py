"""Metrics for Prometheus, in its text format. Written by hand to avoid a dependency."""

from app.database.queries import get_meta
from app.models.job import JOB_STATES
from app.models.node import ALIVE
from app.services.broker import Broker
from app.services.costs import cost_report


def metrics_text(broker: Broker, tick_errors: int, seconds_since_tick: float) -> str:
    db, now = broker.db, broker.now
    lines = []

    def add(name, kind, value, labels=""):
        if not any(line.startswith(f"# TYPE {name} ") for line in lines):
            lines.append(f"# TYPE {name} {kind}")
        lines.append(f"{name}{labels} {value}")

    def count(sql, *args):
        return db.execute(sql, args).fetchone()[0] or 0

    for state in JOB_STATES:
        add("broker_jobs", "gauge", count("SELECT COUNT(*) FROM jobs WHERE state=?", state),
            f'{{state="{state}"}}')

    oldest = db.execute("SELECT MIN(submitted_at) FROM jobs WHERE state='queued'").fetchone()[0]
    add("broker_oldest_queued_seconds", "gauge", now - oldest if oldest is not None else 0)
    add("broker_nodes_alive", "gauge", count(f"SELECT COUNT(*) FROM nodes WHERE state IN {ALIVE}"))
    add("broker_spend_dollars_total", "counter",
        cost_report(db, now, 0, now)["totals"]["total_cost"])
    add("broker_capacity_errors_total", "counter", get_meta(db, "capacity_errors_total", 0))
    add("broker_boot_failures_total", "counter",
        count("SELECT COUNT(*) FROM nodes WHERE state='failed' AND ready_at IS NULL"))
    add("broker_orphan_nodes_total", "counter", get_meta(db, "orphans_total", 0))
    add("broker_tick_errors_total", "counter", tick_errors)
    add("broker_seconds_since_successful_tick", "gauge", round(seconds_since_tick, 1))
    return "\n".join(lines) + "\n"
