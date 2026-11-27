import pytest

from app.models.errors import Conflict, InvalidRequest

from .conftest import BOOTED


def test_same_key_does_not_create_a_second_job(world):
    first, created = world.broker.submit("a", "k", 1, 30)
    again, created_again = world.broker.submit("a", "k", 1, 30)
    assert created and not created_again
    assert first["id"] == again["id"]
    assert len(world.broker.queue()) == 1


def test_same_key_with_different_details_is_refused(world):
    world.broker.submit("a", "k", 1, 30)
    with pytest.raises(Conflict):
        world.broker.submit("a", "k", 2, 30)


def test_keys_are_separate_for_each_team(world):
    first, _ = world.broker.submit("a", "k", 1, 30)
    second, created = world.broker.submit("b", "k", 1, 30)
    assert created and first["id"] != second["id"]


@pytest.mark.parametrize("gpus", [0, 3, 16])
def test_invalid_gpu_counts_are_refused(world, gpus):
    with pytest.raises(InvalidRequest):
        world.broker.submit("a", "k", gpus, 30)


def test_queued_to_running_to_succeeded(world):
    job = world.submit()
    assert world.state(job) == "queued"
    world.advance(BOOTED)
    assert world.state(job) == "running"
    world.broker.complete(job, "succeeded")
    world.broker.complete(job, "succeeded")  # repeated report is harmless
    assert world.state(job) == "succeeded"
    with pytest.raises(Conflict):
        world.broker.cancel(job)


def test_cancel_while_queued_and_ignore_late_report(world):
    job = world.submit()
    world.broker.cancel(job)
    world.advance(BOOTED)
    assert world.state(job) == "cancelled"
    with pytest.raises(Conflict):
        world.broker.complete(job, "succeeded")


def test_cancel_while_running_frees_the_gpus(world):
    first = world.submit(gpus=8)
    world.advance(BOOTED)
    second = world.submit(gpus=8)
    world.broker.cancel(first)
    world.broker.tick(world.broker.now)
    assert world.state(second) == "running"


def test_idle_node_is_terminated_after_the_timeout(world):
    job = world.submit()
    world.advance(BOOTED)
    world.broker.complete(job, "succeeded")
    world.advance(world.settings.idle_timeout_s - 30)
    assert len(world.broker.nodes()) == 1
    world.advance(30)
    assert world.broker.nodes() == []
    assert world.provider.list_nodes(world.broker.now) == []
