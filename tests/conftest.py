"""Shared test helpers. Tests use a fake provider with failures switched off
unless a test turns them on, so each test controls what goes wrong."""

import pytest

from app.config import Settings
from app.database.connection import connect
from app.provider.fake import FakeProvider
from app.services.broker import Broker

BOOTED = 480  # every healthy node is ready after this many seconds


class World:
    """A broker, its provider, and a clock that tests move by hand."""

    def __init__(self, db_path=":memory:", provider_path=":memory:", boot_failure_rate=0,
                 outage_start_rate=0, **settings):
        self.settings = Settings(**settings)
        self.db_path = db_path
        self.provider = FakeProvider(provider_path, boot_failure_rate=boot_failure_rate,
                                     outage_start_rate=outage_start_rate)
        self.broker = Broker(connect(db_path), self.provider, self.settings)
        self._keys = 0

    def submit(self, team="a", gpus=1, priority="normal", minutes=60):
        self._keys += 1
        job, _ = self.broker.submit(team, f"key-{self._keys}", gpus, minutes, priority)
        self.broker.tick(self.broker.now)
        return job["id"]

    def advance(self, seconds, step=30):
        end = self.broker.now + seconds
        while self.broker.now < end:
            self.broker.tick(min(self.broker.now + step, end))

    def state(self, job_id):
        return self.broker.get_job(job_id)["state"]


@pytest.fixture
def world():
    return World()
