"""Cost report: GPU-hours and cost per team for a time window.

Attribution rule: a node belongs to one team for its whole life, so that team
pays the node's whole bill. The bill is split into two parts:

    busy_cost      node price x share of its GPUs that were running jobs
    overhead_cost  everything else: booting, idle time, unused GPUs and the
                   10-minute minimum

Nodes that never became ready, and orphan nodes, are "(unattributed)": no
team could have avoided them.

Window rules: only the part inside [start, end) counts. When the 10-minute
minimum applies, the extra seconds are billed right after termination. A node
that is still alive is counted up to "now".

Summed over all time, the report equals the provider's bill.
"""

from app.models.node import MIN_BILLED_S, NODE_TYPES, UNATTRIBUTED


def overlap(a_start: int, a_end: int, b_start: int, b_end: int) -> int:
    return max(0, min(a_end, b_end) - max(a_start, b_start))


def cost_report(db, now: int, start: int, end: int) -> dict:
    teams: dict[str, dict] = {}

    def row(team):
        return teams.setdefault(
            team, {"gpu_hours": 0.0, "busy_cost": 0.0, "overhead_cost": 0.0, "total_cost": 0.0}
        )

    payer_of = {}
    for node in db.execute("SELECT * FROM nodes WHERE state != 'aborted'"):
        if node["state"] == "requested":
            continue  # not confirmed by the provider yet
        never_ready = node["ready_at"] is None and node["state"] in ("failed", "terminated")
        payer = UNATTRIBUTED if node["state"] == "failed" and never_ready else node["team"]
        payer_of[node["id"]] = payer

        if node["terminated_at"] is None:
            billed_until = now
        else:
            billed_until = max(node["terminated_at"], node["launched_at"] + MIN_BILLED_S)
        seconds = overlap(node["launched_at"], billed_until, start, end)
        if seconds:
            cost = seconds / 3600 * NODE_TYPES[node["node_type"]].price_per_hour
            row(payer)["total_cost"] += cost

    runs = db.execute(
        """SELECT r.started_at, r.ended_at, j.gpus, j.team, n.id AS node_id, n.node_type
           FROM runs r JOIN jobs j ON j.id=r.job_id JOIN nodes n ON n.id=r.node_id"""
    )
    for run in runs:
        ended_at = now if run["ended_at"] is None else run["ended_at"]
        hours = overlap(run["started_at"], ended_at, start, end) / 3600
        if not hours:
            continue
        node_type = NODE_TYPES[run["node_type"]]
        row(run["team"])["gpu_hours"] += run["gpus"] * hours
        row(payer_of[run["node_id"]])["busy_cost"] += (
            node_type.price_per_hour * run["gpus"] / node_type.gpus * hours
        )

    for values in teams.values():
        values["overhead_cost"] = values["total_cost"] - values["busy_cost"]

    totals = {
        key: sum(t[key] for t in teams.values())
        for key in ("gpu_hours", "busy_cost", "overhead_cost", "total_cost")
    }
    return {
        "teams": {name: _rounded(values) for name, values in sorted(teams.items())},
        "totals": _rounded(totals),
    }


def _rounded(values: dict) -> dict:
    return {key: round(value, 4) for key, value in values.items()}
