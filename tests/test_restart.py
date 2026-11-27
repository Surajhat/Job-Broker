"""Restart safety: a second Broker on the same files stands for a restart."""

import pytest

from app.services.costs import cost_report

from .conftest import BOOTED, World


@pytest.fixture
def paths(tmp_path):
    return str(tmp_path / "broker.db"), str(tmp_path / "provider.db")


class Crash(BaseException):
    """Stands for the process dying: nothing in the broker catches it."""


def test_jobs_nodes_clock_and_costs_survive_a_restart(paths):
    before = World(*paths)
    running = before.submit(gpus=8)
    before.advance(BOOTED)
    waiting = before.submit(team="b")
    now = before.broker.now
    report = cost_report(before.broker.db, now, 0, now)
    nodes = before.broker.nodes()
    before.broker.db.close()

    after = World(*paths)
    assert after.broker.now == now
    assert after.broker.nodes() == nodes
    assert (after.state(running), after.state(waiting)) == ("running", "queued")
    assert cost_report(after.broker.db, now, 0, now) == report
    after.advance(BOOTED)
    assert after.state(waiting) == "running"
    assert len(after.provider.all_nodes(after.broker.now)) == 2  # nothing launched twice


@pytest.mark.parametrize("provider_got_the_call", [True, False])
def test_crash_during_launch_leaves_no_duplicate_or_lost_node(paths, provider_got_the_call):
    world = World(*paths)
    real_launch = world.provider.launch_node

    def launch_then_crash(*args):
        if provider_got_the_call:
            real_launch(*args)
        raise Crash

    world.provider.launch_node = launch_then_crash
    with pytest.raises(Crash):
        world.submit()
    world.broker.db.close()

    restarted = World(*paths)
    restarted.advance(BOOTED + 30)
    now = restarted.broker.now
    assert len(restarted.provider.list_nodes(now)) == 1
    assert len(restarted.broker.nodes()) == 1
    assert restarted.state(1) == "running"


def test_crash_between_terminate_and_save(paths):
    world = World(*paths, idle_timeout_s=60)
    job = world.submit()
    world.advance(BOOTED)
    world.broker.complete(job, "succeeded")

    def crash(*_args, **_kwargs):
        raise Crash

    world.broker.scheduler._set_node = crash
    with pytest.raises(Crash):
        world.advance(60)
    world.broker.db.close()

    restarted = World(*paths)
    restarted.advance(30)
    assert restarted.broker.nodes() == []


def test_newer_database_schema_is_refused(paths):
    world = World(*paths)
    with world.broker.db:
        world.broker.db.execute("UPDATE meta SET value=99 WHERE key='schema_version'")
    world.broker.db.close()
    with pytest.raises(RuntimeError, match="schema"):
        World(*paths)
