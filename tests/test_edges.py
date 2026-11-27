"""Edge cases: bad input below the API, rare provider states, and the parts that
keep the service running when something goes wrong."""

import json
import logging
import sys
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.logs import JsonFormatter
from app.main import create_app
from app.models.errors import InvalidRequest
from app.models.timestamps import parse_time
from app.provider.fake import FakeProvider
from app.scheduler.ticker import Ticker
from app.services.costs import cost_report

from .conftest import BOOTED, World


def files(tmp_path, **changes):
    return Settings(database_url=f"sqlite:///{tmp_path}/broker.db",
                    provider_database_url=f"sqlite:///{tmp_path}/provider.db", **changes)


# ------------------------------------------------------------ job lifecycle

@pytest.mark.parametrize("args", [
    ("", "k", 1, 30, "normal"),
    ("a", "", 1, 30, "normal"),
    ("a", "k", 1, 0, "normal"),
    ("a", "k", 1, 30, "urgent"),
])
def test_the_service_refuses_bad_jobs_without_help_from_the_api(world, args):
    with pytest.raises(InvalidRequest):
        world.broker.submit(*args)


def test_unknown_outcome_is_refused_and_cancelling_twice_is_fine(world):
    job = world.submit()
    with pytest.raises(InvalidRequest):
        world.broker.complete(job, "maybe")
    world.broker.cancel(job)
    assert world.broker.cancel(job)["state"] == "cancelled"


def test_parallel_submits_with_one_key_make_one_job(tmp_path):
    world = World(str(tmp_path / "b.db"), str(tmp_path / "p.db"))
    results = []

    def send():
        results.append(world.broker.submit("a", "same-key", 1, 30))

    threads = [threading.Thread(target=send) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert [created for _, created in results].count(True) == 1
    assert len({job["id"] for job, _ in results}) == 1


# ------------------------------------------------------- provider and costs

def test_a_node_the_provider_has_no_record_of_is_treated_as_lost(world):
    job = world.submit()
    world.advance(BOOTED)
    assert world.state(job) == "running"
    with world.provider.db:
        world.provider.db.execute("DELETE FROM nodes")
    world.broker.tick(world.broker.now + 30)
    assert world.state(job) == "queued"


def test_a_launch_the_provider_never_confirmed_costs_nothing(world):
    with world.broker.db:
        world.broker.db.execute(
            """INSERT INTO nodes(token, node_type, team, state, launched_at)
               VALUES ('t', 'gpu-l', 'a', 'requested', 0)"""
        )
    assert cost_report(world.broker.db, 3600, 0, 3600)["totals"]["total_cost"] == 0


def test_provider_launch_is_safe_to_retry_and_checks_its_input():
    provider = FakeProvider(boot_failure_rate=0, outage_start_rate=0)
    first = provider.launch_node("gpu-s", "same-token", 0)
    assert provider.launch_node("gpu-s", "same-token", 60) == first
    assert len(provider.all_nodes(60)) == 1
    with pytest.raises(ValueError):
        provider.launch_node("gpu-xl", "other-token", 0)
    provider.terminate_node("p-999", 0)  # unknown node: nothing happens
    assert provider.total_bill(3600) == pytest.approx(1.0)  # one gpu-s alive for an hour


def test_a_time_without_an_offset_is_utc():
    assert parse_time("2025-03-03T00:00:00") == parse_time("2025-03-03T00:00:00Z")


# ---------------------------------------------------- keeping it running

def test_log_lines_are_json_with_the_details_as_fields():
    record = logging.LogRecord("broker", logging.WARNING, __file__, 1, "tick_failed", None, None)
    record.details = {"job_id": 3}
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        record.exc_info = sys.exc_info()
    line = json.loads(JsonFormatter().format(record))
    assert (line["event"], line["level"], line["job_id"]) == ("tick_failed", "WARNING", 3)
    assert "boom" in line["error"]


def test_the_ticker_keeps_going_after_a_failed_tick():
    world = World(tick_real_s=0.01, sim_speed=100)
    real_tick, calls = world.broker.tick, []

    def flaky_tick(now):
        calls.append(now)
        if len(calls) == 1:
            raise RuntimeError("one bad tick")
        real_tick(now)

    world.broker.tick = flaky_tick
    ticker = Ticker(world.broker)
    ticker.start()
    deadline = time.monotonic() + 5
    while len(calls) < 3 and time.monotonic() < deadline:
        time.sleep(0.01)
    ticker.stop()
    assert ticker.errors == 1
    assert len(calls) >= 3
    assert not ticker.is_alive()


def test_health_checks_fail_when_the_scheduler_stops(tmp_path):
    app = create_app(files(tmp_path, tick_real_s=0.01, sim_speed=0))
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        ticker = app.state.ticker
        ticker.stop()
        assert client.get("/healthz").status_code == 503
        ticker.last_success -= 120  # as if the last good tick was two minutes ago
        assert client.get("/readyz").status_code == 503


def test_cost_window_must_be_in_order_and_the_clock_is_shown(tmp_path):
    with TestClient(create_app(files(tmp_path, sim_speed=0), run_ticker=False)) as client:
        backwards = "/v1/reports/cost?start=2026-01-02T00:00:00Z&end=2026-01-01T00:00:00Z"
        assert client.get(backwards).status_code == 422
        assert client.get("/v1/clock").json()["sim_speed"] == 0
