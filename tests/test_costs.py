import pytest

from app.models.node import UNATTRIBUTED
from app.services.costs import cost_report

from .conftest import BOOTED, World


def report(world, start=0, end=10**9):
    return cost_report(world.broker.db, world.broker.now, start, end)


def test_report_equals_the_provider_bill_with_failures():
    world = World(boot_failure_rate=0.3, outage_start_rate=0.1)
    jobs = [world.submit(team=t, gpus=g) for t in "abc" for g in (1, 2, 4, 8)]
    world.advance(3600)
    for job in jobs:
        if world.state(job) == "running":
            world.broker.complete(job, "succeeded")
    world.advance(7200)
    bill = world.provider.total_bill(world.broker.now)
    assert report(world)["totals"]["total_cost"] == pytest.approx(bill, abs=0.001)


def test_busy_plus_overhead_for_one_job(world):
    job = world.submit(gpus=1)  # a gpu-s at $1 per hour
    world.advance(BOOTED, step=480)  # ready, and the job starts, at 480 s
    world.advance(3600, step=3600)
    world.broker.complete(job, "succeeded")
    world.advance(world.settings.idle_timeout_s, step=300)
    team = report(world)["teams"]["a"]
    assert team["gpu_hours"] == pytest.approx(1)
    assert team["busy_cost"] == pytest.approx(1)
    assert team["overhead_cost"] == pytest.approx((480 + 300) / 3600, abs=1e-4)


def test_ten_minute_minimum(world):
    world.provider.launch_node("gpu-s", "t", 0)
    world.advance(60)  # the broker removes this orphan within the first minute
    assert report(world)["teams"][UNATTRIBUTED]["total_cost"] == pytest.approx(600 / 3600, abs=1e-4)


def test_failed_boot_is_not_charged_to_a_team():
    world = World(boot_failure_rate=1)
    job = world.submit()
    world.advance(870)
    world.broker.cancel(job)
    world.advance(60)
    result = report(world)
    assert result["teams"][UNATTRIBUTED]["total_cost"] == pytest.approx(900 / 3600, abs=1e-4)
    assert "a" not in result["teams"]


def test_splitting_the_window_loses_and_double_counts_nothing(world):
    world.submit(gpus=4)
    world.advance(5000)
    whole = report(world, 0, 5000)["totals"]
    first, second = report(world, 0, 1234)["totals"], report(world, 1234, 5000)["totals"]
    for key in whole:
        assert first[key] + second[key] == pytest.approx(whole[key], abs=0.001)
