"""Settings, read from environment variables or a .env file.

Every field below can be set with an environment variable of the same name in
capitals, for example IDLE_TIMEOUT_S=600. Times are in simulated seconds.
"""

import os
from dataclasses import dataclass, fields
from pathlib import Path

SQLITE_PREFIX = "sqlite:///"


@dataclass(frozen=True)
class Settings:
    # --- Storage (only SQLite is supported) ---
    # sqlite:///var/broker.db is relative to the working directory,
    # sqlite:////data/broker.db (four slashes) is an absolute path.
    database_url: str = "sqlite:///var/broker.db"
    # The fake cloud provider keeps its own file, because a real cloud keeps
    # running (and billing) while the broker is stopped.
    provider_database_url: str = "sqlite:///var/provider.db"
    provider_seed: int = 1

    # --- Node limits ---
    max_nodes: int = 10
    # No team may hold more than this many node slots, so one team's burst
    # always leaves room for others. Running jobs are never interrupted.
    max_nodes_per_team: int = 8
    # Node slots are scarcer than money in a burst. Once a team holds this many
    # nodes, each new one is at least as big as everything it already holds.
    grow_after_nodes: int = 3

    # --- Scheduling ---
    idle_timeout_s: int = 300  # terminate a node that has been idle this long
    aging_s: int = 3600  # after this wait, a job is ranked one priority level higher
    starvation_s: int = 1200  # after this wait, smaller jobs may not overtake a job

    # --- Backing off after CapacityUnavailable (doubles on each failure) ---
    backoff_base_s: int = 30
    backoff_max_s: int = 300

    # --- HTTP service and simulated clock ---
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    log_level: str = "INFO"
    # Simulated seconds per real second. 0 = the clock only moves through the API.
    sim_speed: float = 1.0
    tick_real_s: float = 1.0
    allow_clock_control: bool = False

    @property
    def db_path(self) -> str:
        return sqlite_path(self.database_url)

    @property
    def provider_db_path(self) -> str:
        return sqlite_path(self.provider_database_url)

    @classmethod
    def from_env(cls, env=None) -> "Settings":
        """Build settings from environment variables. Unset or empty means default."""
        env = os.environ if env is None else env
        values = {}
        for field in fields(cls):
            raw = env.get(field.name.upper(), "").strip()
            if raw == "":
                continue
            if field.type is bool:
                values[field.name] = raw.lower() in ("1", "true", "yes")
            else:
                values[field.name] = field.type(raw)  # int("5"), float("2"), str("x")
        settings = cls(**values)
        settings.validate()
        return settings

    def validate(self) -> None:
        """Fail at startup on a bad value, not hours later."""
        if not 1 <= self.max_nodes_per_team <= self.max_nodes <= 10:
            raise ValueError("need 1 <= MAX_NODES_PER_TEAM <= MAX_NODES <= 10")
        if min(self.idle_timeout_s, self.sim_speed) < 0 or self.tick_real_s <= 0:
            raise ValueError("timeouts and speeds must not be negative")
        sqlite_path(self.database_url)
        sqlite_path(self.provider_database_url)


def sqlite_path(url: str) -> str:
    """Turn a database URL into a file path.

        sqlite:///var/broker.db    ->  var/broker.db
        sqlite:////data/broker.db  ->  /data/broker.db
    """
    if not url.startswith(SQLITE_PREFIX) or url == SQLITE_PREFIX:
        scheme = url.split(":", 1)[0]  # never print the rest: it may hold a password
        raise ValueError(
            f"database URL must look like {SQLITE_PREFIX}path/to/file.db "
            f"(only SQLite is supported), got a '{scheme}' URL"
        )
    return url[len(SQLITE_PREFIX):]


def load_dotenv(path: str = ".env") -> None:
    """Copy KEY=value lines from a .env file into the environment.

    Variables that are already set win, so the real environment can always
    override the file. If the file does not exist, nothing happens.
    """
    file = Path(path)
    if not file.is_file():
        return
    for line in file.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if value[:1] in ("'", '"'):
            value = value[1:].split(value[0], 1)[0]  # quoted: take what is inside
        else:
            value = value.split(" #", 1)[0].strip()  # unquoted: drop a trailing comment
        os.environ.setdefault(key, value)
