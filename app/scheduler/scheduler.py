"""The scheduler loop. Each run() does four steps, in this order:

    1. sync    make our node records match what the provider says
    2. place   start queued jobs on ready nodes that have room
    3. launch  ask for new nodes for jobs that still have nowhere to go
    4. reap    give back nodes that have been idle too long

The decisions (who goes first, which node, which size) are in policy.py. This
file carries them out and keeps the database in step with the provider.
"""

import logging
import uuid

from app.config import Settings
from app.database.queries import (
    add_to_counter,
    alive_nodes,
    queued_jobs,
    running_gpus_by_team,
)
from app.logs import log_event
from app.models.node import ALIVE, UNATTRIBUTED, NodeSpace
from app.provider.fake import CapacityUnavailable
from app.scheduler import policy


class Scheduler:
    def __init__(self, db, provider, settings: Settings, dedicated: bool = True):
        """`dedicated=False` lets teams share nodes (see Broker for why)."""
        self.db = db
        self.provider = provider
        self.settings = settings
        self.dedicated = dedicated
        self.now = 0  # set at the start of each run()

    def run(self, now: int) -> None:
        """Called by Broker.tick(), which holds the lock."""
        self.now = now
        self._sync()
        self._place()
        self._launch()
        self._reap()

    # --------------------------------------------------------------- 1. sync

    def _sync(self) -> None:
        theirs = {n.token: n for n in self.provider.list_nodes(self.now)}
        ours = self.db.execute(f"SELECT * FROM nodes WHERE state IN {ALIVE}").fetchall()

        for node in ours:
            # A node missing from the live list may have failed or been taken
            # away, so ask for it directly to learn when its billing stopped.
            real = theirs.get(node["token"]) or self.provider.find_node(node["token"], self.now)
            if real is None:
                if node["state"] == "requested":
                    # We stopped after saving the plan but before the provider
                    # got the call. Nothing exists, so nothing is billed.
                    self._set_node(node["id"], state="aborted", terminated_at=self.now)
                else:
                    self._lose_node(node, "terminated", self.now)
            elif real.status in ("failed", "terminated"):
                self._lose_node(node, real.status, real.ended_at)
            else:
                if node["state"] == "requested":  # we stopped just after the launch call
                    self._set_node(node["id"], state="booting", provider_id=real.node_id)
                    node = dict(node, state="booting")
                if real.status == "ready" and node["state"] == "booting":
                    self._set_node(node["id"], state="ready", ready_at=self.now,
                                   idle_since=self.now)
                    log_event("node_ready", node_id=node["id"], team=node["team"])

        self._remove_orphans(theirs)

    def _lose_node(self, node, state: str, ended_at: int) -> None:
        """A node failed to boot or vanished. Its jobs go back to the queue."""
        with self.db:
            self.db.execute("UPDATE nodes SET state=?, terminated_at=? WHERE id=?",
                            (state, ended_at, node["id"]))
            self.db.execute("UPDATE runs SET ended_at=? WHERE node_id=? AND ended_at IS NULL",
                            (ended_at, node["id"]))
            # submitted_at is kept, so a requeued job keeps its place in line.
            self.db.execute(
                """UPDATE jobs SET state='queued', node_id=NULL, started_at=NULL
                   WHERE node_id=? AND state='running'""",
                (node["id"],),
            )
        log_event("node_lost", node_id=node["id"], team=node["team"], state=state)

    def _remove_orphans(self, theirs: dict) -> None:
        """Terminate nodes the provider has that we have no record of.

        This assumes one broker owns the whole provider account. They are still
        recorded (as unattributed) so the cost report matches the bill.
        """
        for token, real in theirs.items():
            if self.db.execute("SELECT 1 FROM nodes WHERE token=?", (token,)).fetchone():
                continue
            self.provider.terminate_node(real.node_id, self.now)
            with self.db:
                self.db.execute(
                    """INSERT INTO nodes(token, provider_id, node_type, team, state,
                                         launched_at, terminated_at)
                       VALUES (?,?,?,?,'terminated',?,?)""",
                    (token, real.node_id, real.node_type, UNATTRIBUTED, real.launched_at,
                     real.ended_at or self.now),
                )
                add_to_counter(self.db, "orphans_total")
            log_event("orphan_node_removed", logging.WARNING, provider_id=real.node_id)

    def _set_node(self, node_id: int, **changes) -> None:
        columns = ", ".join(f"{name}=?" for name in changes)  # names come from this file only
        with self.db:
            self.db.execute(f"UPDATE nodes SET {columns} WHERE id=?",
                            (*changes.values(), node_id))

    # -------------------------------------------------------------- 2. place

    def _free_space(self, *states) -> list[NodeSpace]:
        return [
            NodeSpace(n["id"], n["team"], n["node_type"], n["gpus"] - n["used_gpus"])
            for n in alive_nodes(self.db) if n["state"] in states
        ]

    def _place(self) -> None:
        """Start jobs one at a time until nothing else fits."""
        while queued := queued_jobs(self.db):
            choice = policy.next_placement(
                queued, self._free_space("ready"), running_gpus_by_team(self.db),
                self.now, self.settings, self.dedicated,
            )
            if choice is None:
                return
            job, node = choice
            with self.db:
                self.db.execute(
                    "UPDATE jobs SET state='running', node_id=?, started_at=? WHERE id=?",
                    (node.node_id, self.now, job.id),
                )
                self.db.execute("INSERT INTO runs(job_id, node_id, started_at) VALUES (?,?,?)",
                                (job.id, node.node_id, self.now))
                self.db.execute("UPDATE nodes SET idle_since=NULL WHERE id=?", (node.node_id,))
            log_event("job_started", job_id=job.id, team=job.team, node_id=node.node_id,
                      waited_s=self.now - job.submitted_at)

    # ------------------------------------------------------------- 3. launch

    def _launch(self) -> None:
        """Launch nodes one at a time until every queued job has a place, or we cannot."""
        while True:
            queued = queued_jobs(self.db)
            if not queued:
                return
            # Booting nodes count as space, so one job never causes two launches.
            waiting = policy.uncovered_jobs(queued, self._free_space(*ALIVE), self.now,
                                            self.settings, self.dedicated)
            if not waiting:
                return
            slots = {}  # node slots held per team
            for node in alive_nodes(self.db):
                slots[node["team"]] = slots.get(node["team"], 0) + 1

            # The team holding the fewest slots gets the next one.
            teams = sorted({j.team for j in waiting}, key=lambda t: (slots.get(t, 0), t))
            if self.dedicated:
                teams = [t for t in teams if slots.get(t, 0) < self.settings.max_nodes_per_team]

            for team in teams:
                # Count again each time: a slot freed above may still be unused.
                at_limit = len(alive_nodes(self.db)) >= self.settings.max_nodes
                if at_limit and not self._free_a_slot():
                    return
                if self._launch_for(team, [j for j in waiting if j.team == team]):
                    break  # demand changed, so work it out again
            else:
                return  # no team could launch anything

    def _free_a_slot(self) -> bool:
        """At the node limit, give back an idle node that has no job to run.

        Without this, one team's idle node could block another team until the
        idle timeout passed.
        """
        queued = queued_jobs(self.db)
        for node in alive_nodes(self.db):
            if node["state"] != "ready" or node["used_gpus"]:
                continue
            space = NodeSpace(node["id"], node["team"], node["node_type"], node["gpus"])
            if not any(policy.best_fit(j, [space], self.dedicated) for j in queued):
                self._terminate(node, reason="slot_needed")
                return True
        return False

    def _launch_for(self, team: str, jobs: list) -> bool:
        held = [n for n in alive_nodes(self.db) if n["team"] == team]
        # Jobs arriving one at a time would otherwise each get a tiny node and
        # use up every slot (see grow_after_nodes in config.py).
        grow = len(held) >= self.settings.grow_after_nodes
        min_gpus = sum(n["gpus"] for n in held) if grow else 0

        for node_type in policy.node_type_preference(jobs, min_gpus):
            wait = self.db.execute("SELECT * FROM backoff WHERE node_type=?",
                                   (node_type,)).fetchone()
            if wait and self.now < wait["retry_at"]:
                continue
            if self._request_node(team, node_type):
                return True
        return False

    def _request_node(self, team: str, node_type: str) -> bool:
        # Save what we are about to do BEFORE calling the provider. If we crash
        # during the call, _sync finds the node again using the token.
        token = uuid.uuid4().hex
        with self.db:
            node_id = self.db.execute(
                """INSERT INTO nodes(token, node_type, team, state, launched_at)
                   VALUES (?,?,?,'requested',?)""",
                (token, node_type, team, self.now),
            ).lastrowid
        try:
            provider_id = self.provider.launch_node(node_type, token, self.now)
        except CapacityUnavailable:
            self._back_off(node_id, node_type)
            return False
        self._set_node(node_id, state="booting", provider_id=provider_id)
        with self.db:
            self.db.execute("DELETE FROM backoff WHERE node_type=?", (node_type,))
        log_event("node_launched", node_id=node_id, team=team, node_type=node_type)
        return True

    def _back_off(self, node_id: int, node_type: str) -> None:
        row = self.db.execute("SELECT failures FROM backoff WHERE node_type=?",
                              (node_type,)).fetchone()
        failures = (row["failures"] if row else 0) + 1
        delay = min(self.settings.backoff_base_s * 2 ** (failures - 1),
                    self.settings.backoff_max_s)
        with self.db:
            self.db.execute("DELETE FROM nodes WHERE id=?", (node_id,))  # never existed
            self.db.execute("INSERT OR REPLACE INTO backoff VALUES (?,?,?)",
                            (node_type, failures, self.now + delay))
            add_to_counter(self.db, "capacity_errors_total")
        log_event("capacity_unavailable", logging.WARNING, node_type=node_type,
                  retry_in_s=delay)

    # --------------------------------------------------------------- 4. reap

    def _reap(self) -> None:
        for node in alive_nodes(self.db):
            if (node["state"] == "ready" and not node["used_gpus"]
                    and self.now - node["idle_since"] >= self.settings.idle_timeout_s):
                self._terminate(node, reason="idle")

    def _terminate(self, node: dict, reason: str) -> None:
        # Provider first: if we crash in between, _sync sees it is gone. The other
        # order could leave a node billing that we believe is terminated.
        self.provider.terminate_node(node["provider_id"], self.now)
        self._set_node(node["id"], state="terminated", terminated_at=self.now)
        log_event("node_terminated", node_id=node["id"], team=node["team"], reason=reason)
