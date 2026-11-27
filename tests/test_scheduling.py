from app.config import Settings
from app.models.job import QueuedJob
from app.models.node import NodeSpace
from app.scheduler import policy

from .conftest import BOOTED, World


def queued(job_id, team="a", gpus=1, priority="normal", at=0):
    return QueuedJob(job_id, team, gpus, priority, at)


def space(node_id, team="a", free=8):
    return NodeSpace(node_id, team, "gpu-l", free)


def pick(jobs, nodes, running=None, now=0):
    choice = policy.next_placement(jobs, nodes, running or {}, now, Settings())
    return choice[0].id if choice else None


def test_two_teams_never_share_a_node(world):
    world.submit(team="a")
    world.submit(team="b")
    world.advance(BOOTED)
    assert sorted(n["team"] for n in world.broker.nodes()) == ["a", "b"]


def test_a_node_is_not_reused_by_another_team_even_when_empty(world):
    first = world.submit(team="a")
    world.advance(BOOTED)
    node_of_a = world.broker.get_job(first)["node_id"]
    world.broker.complete(first, "succeeded")
    second = world.submit(team="b")
    world.advance(BOOTED)
    assert world.broker.get_job(second)["node_id"] != node_of_a


def test_team_using_less_goes_first_even_against_high_priority():
    jobs = [queued(1, "busy", priority="high"), queued(2, "quiet", priority="low", at=5)]
    nodes = [space(1, "busy"), space(2, "quiet")]
    assert pick(jobs, nodes, running={"busy": 4}) == 2


def test_priority_then_age_within_a_team():
    jobs = [queued(1, priority="low"), queued(2, at=1), queued(3, priority="high", at=2)]
    assert pick(jobs, [space(1)], now=10) == 3


def test_waiting_long_raises_the_rank():
    jobs = [queued(1, priority="low", at=0), queued(2, priority="normal", at=3000)]
    assert pick(jobs, [space(1)], now=3599) == 2
    assert pick(jobs, [space(1)], now=3600) == 1


def test_small_job_may_overtake_only_for_a_while():
    jobs = [queued(1, gpus=8, at=0), queued(2, gpus=1, at=10)]
    nodes = [space(1, free=4)]
    assert pick(jobs, nodes, now=60) == 2
    assert pick(jobs, nodes, now=Settings().starvation_s) is None


def test_one_team_cannot_take_every_slot():
    world = World()
    for _ in range(100):
        world.broker.submit("greedy", f"g{_}", 8, 60)
    world.advance(60)
    assert len(world.broker.nodes()) == world.settings.max_nodes_per_team
    other = world.submit(team="other")
    world.advance(BOOTED)
    assert world.state(other) == "running"


def test_node_limit_is_never_passed_and_idle_slot_is_handed_over():
    world = World(max_nodes=2, max_nodes_per_team=2, idle_timeout_s=10_000)
    jobs = [world.submit(team="a", gpus=8) for _ in range(2)]
    waiting = world.submit(team="b")
    assert len(world.broker.nodes()) == 2
    world.advance(BOOTED)
    world.broker.complete(jobs[0], "succeeded")
    world.advance(BOOTED + 30)
    assert world.state(waiting) == "running"
    assert len(world.broker.nodes()) == 2


def test_a_burst_of_single_gpu_jobs_gets_bigger_nodes():
    world = World()
    for _ in range(40):
        world.submit(team="burst")
    # 8 slots of 1-GPU nodes would give 8 GPUs. Growing gives 1+1+1+4+8+8+8+8.
    assert sum(n["gpus"] for n in world.broker.nodes()) == 39


def test_a_booting_node_is_not_launched_twice(world):
    world.submit()
    world.advance(120)
    assert len(world.broker.nodes()) == 1


def test_node_type_preference():
    assert policy.node_type_preference([queued(1)]) == ["gpu-s", "gpu-m", "gpu-l"]
    assert policy.node_type_preference([queued(1), queued(2)])[0] == "gpu-m"
    assert policy.node_type_preference([queued(1, gpus=8)]) == ["gpu-l"]
    assert policy.node_type_preference([queued(1)], min_gpus=6)[0] == "gpu-l"
