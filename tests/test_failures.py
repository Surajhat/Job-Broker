from app.provider.fake import CapacityUnavailable, FakeProvider

from .conftest import BOOTED, World


def test_no_capacity_backs_off_then_recovers(world):
    world.provider.outage_start_rate = 1  # every block has an outage
    job = world.submit()
    world.advance(600)
    assert world.state(job) == "queued"
    assert world.broker.nodes() == []
    errors = world.broker.db.execute(
        "SELECT value FROM meta WHERE key='capacity_errors_total'").fetchone()[0]
    assert errors < 20  # backing off, not retrying on every tick

    world.provider.outage_start_rate = 0
    world.advance(300 + BOOTED)
    assert world.state(job) == "running"


def test_other_node_type_is_used_when_one_is_unavailable(world):
    world.provider.has_capacity = lambda node_type, now: node_type != "gpu-s"
    job = world.submit(gpus=1)
    assert world.broker.nodes()[0]["node_type"] == "gpu-m"
    world.advance(BOOTED)
    assert world.state(job) == "running"


def test_existing_nodes_keep_working_during_an_outage(world):
    first = world.submit(gpus=1)
    world.advance(BOOTED)
    world.broker.complete(first, "succeeded")
    world.provider.has_capacity = lambda *_: False
    second = world.submit(gpus=1)
    assert world.state(second) == "running"


def test_failed_boot_is_replaced():
    world = World(boot_failure_rate=1)
    job = world.submit()
    world.advance(870)
    assert world.state(job) == "queued"
    world.provider.boot_failure_rate = 0
    world.advance(60 + BOOTED)
    assert world.state(job) == "running"
    assert world.broker.db.execute(
        "SELECT COUNT(*) FROM nodes WHERE state='failed'").fetchone()[0] == 1


def test_jobs_on_a_vanished_node_are_requeued_and_run_again(world):
    job = world.submit()
    world.advance(BOOTED)
    node = world.broker.nodes()[0]
    world.provider.terminate_node(node["provider_id"], world.broker.now)
    world.broker.tick(world.broker.now + 30)
    assert world.state(job) == "queued"
    world.advance(BOOTED)
    assert world.state(job) == "running"
    assert world.broker.db.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 2


def test_orphan_node_is_removed(world):
    world.provider.launch_node("gpu-l", "unknown-to-broker", world.broker.now)
    world.advance(30)
    assert world.provider.list_nodes(world.broker.now) == []


def test_same_seed_gives_the_same_outages():
    def pattern(seed):
        provider = FakeProvider(seed=seed, outage_start_rate=0.2)
        return [provider.has_capacity("gpu-l", t) for t in range(0, 60_000, 600)]

    assert pattern(1) == pattern(1)
    assert pattern(1) != pattern(2)
    assert not all(pattern(1))
    assert issubclass(CapacityUnavailable, Exception)
