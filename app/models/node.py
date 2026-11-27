"""Nodes: the rented machines, and the provider's fixed price list."""

from dataclasses import dataclass


@dataclass(frozen=True)
class NodeType:
    name: str
    gpus: int
    price_per_hour: float


NODE_TYPES = {
    t.name: t
    for t in (
        NodeType("gpu-s", 1, 1.00),
        NodeType("gpu-m", 4, 4.50),
        NodeType("gpu-l", 8, 8.50),
    )
}

MIN_BILLED_S = 600  # every node is billed for at least 10 minutes

# requested -> booting -> ready -> terminated
# Other endings: failed (never booted), aborted (the launch call never happened).
ALIVE = ("requested", "booting", "ready")

# Owner written on nodes that no team should pay for: orphans, and (in the cost
# report) failed boots. The API does not allow brackets in team names, so no
# real team can have this name.
UNATTRIBUTED = "(unattributed)"


@dataclass
class NodeSpace:
    """Free room on one node, as the scheduling rules see it."""

    node_id: int | None
    team: str
    node_type: str
    free_gpus: int
