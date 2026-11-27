import time

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.backup import backup


@pytest.fixture
def settings(tmp_path):
    return Settings(database_url=f"sqlite:///{tmp_path}/broker.db",
                    provider_database_url=f"sqlite:///{tmp_path}/provider.db",
                    sim_speed=0, allow_clock_control=True)


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings, run_ticker=False)) as test_client:
        yield test_client


JOB = {"team": "vision", "client_key": "k1", "gpus": 2, "estimated_minutes": 30}


def test_submit_get_cancel(client):
    created = client.post("/v1/jobs", json=JOB)
    assert created.status_code == 201
    job_id = created.json()["id"]
    assert client.post("/v1/jobs", json=JOB).status_code == 200
    assert client.post("/v1/jobs", json=JOB | {"gpus": 4}).status_code == 409
    assert client.get(f"/v1/jobs/{job_id}").json()["state"] == "queued"
    assert len(client.get("/v1/queue").json()) == 1
    assert client.post(f"/v1/jobs/{job_id}/cancel").json()["state"] == "cancelled"
    assert client.get("/v1/jobs/999").status_code == 404


@pytest.mark.parametrize("change", [
    {"gpus": 3}, {"priority": "urgent"}, {"estimated_minutes": 0}, {"team": ""}, {"typo": 1}])
def test_bad_requests(client, change):
    assert client.post("/v1/jobs", json=JOB | change).status_code == 422


def test_run_a_job_and_read_costs(client):
    job_id = client.post("/v1/jobs", json=JOB).json()["id"]
    for _ in range(4):  # allow for a failed boot or a short capacity outage
        client.post("/v1/clock/advance", json={"seconds": 960})
    assert client.get("/v1/nodes").json()[0]["used_gpus"] == 2
    done = client.post(f"/v1/jobs/{job_id}/complete", json={"outcome": "succeeded"})
    assert done.json()["state"] == "succeeded"
    assert client.get("/v1/reports/cost").json()["teams"]["vision"]["total_cost"] > 0
    assert client.get("/v1/reports/cost?start=nonsense").status_code == 422


def test_health_ready_and_metrics(client):
    assert client.get("/healthz").status_code == 200
    assert client.get("/readyz").status_code == 200
    text = client.get("/metrics").text
    assert 'broker_jobs{state="queued"} 0' in text
    assert "broker_seconds_since_successful_tick" in text


def test_clock_control_is_off_by_default(tmp_path):
    safe = Settings(database_url=f"sqlite:///{tmp_path}/a.db",
                    provider_database_url=f"sqlite:///{tmp_path}/b.db")
    with TestClient(create_app(safe, run_ticker=False)) as client:
        assert client.post("/v1/clock/advance", json={"seconds": 5}).status_code == 404


def test_ticker_moves_the_clock_and_stops_cleanly(tmp_path):
    fast = Settings(database_url=f"sqlite:///{tmp_path}/a.db",
                    provider_database_url=f"sqlite:///{tmp_path}/b.db",
                    sim_speed=1000, tick_real_s=0.01)
    app = create_app(fast)
    with TestClient(app) as client:
        start = app.state.broker.now
        deadline = time.monotonic() + 5
        while app.state.broker.now == start and time.monotonic() < deadline:
            time.sleep(0.01)  # the one real wait: this tests the real-time ticker
        assert app.state.broker.now > start
        assert client.get("/readyz").status_code == 200


def test_backup_can_be_restored(client, settings, tmp_path):
    client.post("/v1/jobs", json=JOB)
    written = backup(settings, str(tmp_path / "backup"))
    restored = Settings(database_url=f"sqlite:///{written[0]}",
                        provider_database_url=f"sqlite:///{written[1]}", sim_speed=0)
    with TestClient(create_app(restored, run_ticker=False)) as other:
        assert other.get("/v1/jobs/1").json()["client_key"] == "k1"

