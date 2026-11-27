"""Test the real container: submit a job, restart the container, check nothing
was lost. Runs anywhere Docker runs, Windows included.

    python scripts/smoke_test.py

It uses its own Compose project and deletes it (and its volume) afterwards, so
it does not touch your normal data.
"""

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROJECT = "job-broker-smoke"
PORT = os.environ.get("SMOKE_PORT", "8765")
URL = f"http://127.0.0.1:{PORT}"

# Variables set here win over .env in Compose, so a local .env cannot change this test.
ENV = {
    **os.environ,
    "HOST_PORT": PORT,
    "SIM_SPEED": "0",
    "ALLOW_CLOCK_CONTROL": "true",
    "IMAGE_TAG": os.environ.get("IMAGE_TAG", "smoke"),
    "DATABASE_URL": "sqlite:////data/broker.db",
    "PROVIDER_DATABASE_URL": "sqlite:////data/provider.db",
}


def compose(*args: str, check: bool = True, quiet: bool = False) -> None:
    output = subprocess.DEVNULL if quiet else None
    subprocess.run(["docker", "compose", "-p", PROJECT, *args], cwd=ROOT, env=ENV,
                   check=check, stdout=output, stderr=output)


def request(method: str, path: str, body: dict | None = None) -> str:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(URL + path, data=data, method=method,
                                 headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as response:
        return response.read().decode()


def get(path: str):
    return json.loads(request("GET", path))


def post(path: str, body: dict):
    return json.loads(request("POST", path, body))


def wait_until_ready() -> None:
    for _ in range(60):
        try:
            request("GET", "/readyz")
            return
        except OSError:  # not listening yet, or answering 503
            time.sleep(1)
    raise RuntimeError("the service did not become ready within 60 seconds")


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def main() -> None:
    try:
        compose("up", "-d", "--build")
        wait_until_ready()

        job = {"team": "smoke", "client_key": "smoke-1", "gpus": 1, "estimated_minutes": 30}
        post("/v1/jobs", job)
        for _ in range(4):  # long enough to get through a failed boot or a short outage
            post("/v1/clock/advance", {"seconds": 960})
        expect(get("/v1/jobs/1")["state"] == "running", "the job should be running")
        nodes_before, clock_before = get("/v1/nodes"), get("/v1/clock")

        compose("restart", "broker")
        wait_until_ready()

        expect(get("/v1/jobs/1")["state"] == "running", "the job changed state in the restart")
        expect(get("/v1/nodes") == nodes_before, "the nodes changed in the restart")
        expect(get("/v1/clock") == clock_before, "the clock moved in the restart")
        expect(post("/v1/jobs", job)["id"] == 1, "the same client_key made a second job")
        expect("smoke" in get("/v1/reports/cost")["teams"], "the team has no cost")
        expect('broker_jobs{state="running"} 1' in request("GET", "/metrics"),
               "the metrics do not show the running job")
        compose("exec", "-T", "broker", "python", "-m", "app.services.backup",
                "/data/backups/smoke")
        print("SMOKE TEST PASSED")
    except BaseException:
        compose("logs", "--tail=50", "broker", check=False)
        raise
    finally:
        compose("down", "-v", check=False, quiet=True)


if __name__ == "__main__":
    sys.exit(main())
