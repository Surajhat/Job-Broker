# GPU Job Broker

For detail, follow [RUNBOOK.md](RUNBOOK.md).

A small service that takes GPU jobs from teams, runs them on rented machines, switches machines off when nobody needs them, and tells you what each team spent. The cloud and the clock are both simulated, so a whole week of jobs replays in a few seconds.

To try it, run `python scripts/dev.py setup`, then `python scripts/dev.py run`, and open http://127.0.0.1:8000/docs. The same commands work on Windows, macOS and Linux (on Windows, type `py` if `python` isn't found). `python scripts/dev.py check` runs the tests, and `make` works as a shortcut on Linux and macOS.

## Ports

The API uses port 8000. To change it, edit `.env` (copy it from `.env.example` first): `API_PORT` is the port when you run it without Docker, and `HOST_PORT` is the port on your machine for Docker Compose. Inside the container it always listens on 8000, so you only ever change `HOST_PORT` for Docker.

## Database

Set `DATABASE_URL` in your environment or in a `.env` file (see `.env.example`) and the broker uses that database. If you don't set it, `docker compose up` uses a database inside the container, kept on a Docker volume, so your jobs and cost history survive restarts and rebuilds. Run locally without Docker, it falls back to a file in `./var/`. Only SQLite URLs are supported for now, for example `sqlite:////data/broker.db`.

## APIs

| Endpoint | What it does |
|---|---|
| `POST /v1/jobs` | Submit a job: team, GPUs (1, 2, 4 or 8), estimated minutes, priority and a `client_key`. The same key twice gives you the same job back, not a second one |
| `GET /v1/jobs/{id}` | See a job and where it is |
| `POST /v1/jobs/{id}/cancel` | Cancel a job that is waiting or running |
| `POST /v1/jobs/{id}/complete` | Mark a running job as succeeded or failed |
| `GET /v1/queue` | Jobs still waiting |
| `GET /v1/nodes` | Machines that are up, and how busy each one is |
| `GET /v1/reports/cost` | GPU hours and cost per team, optionally between two dates |
| `GET /healthz`, `/readyz`, `/metrics` | For monitoring |

## How I approached it

The brief has four groups of people asking for different things. I picked one to treat as a hard rule: security. A machine only ever runs one team's jobs, even after it goes idle, because a slow job can be fixed later and a data leak can't.

Everything else is a balance. Most jobs start within 10 minutes, since a machine boots in 4 to 8, but a big burst can't beat the limit of 10 machines and I don't pretend it can. Each team pays for the machines it used, idle time included, so Finance can see where the money went. Expected problems like "no capacity right now" are retried automatically, so nobody gets paged for them.

To keep it fair, the team using the least goes first. Priority only counts inside a team, so marking everything high doesn't help anyone jump the line.

I kept it simple on purpose. It's one process and one SQLite file, and nothing important lives only in memory, so it can be restarted at any time without losing jobs or cost history.

## The algorithm

A loop runs every second and does four things:

1. Check in with the cloud. Machines that finished booting become ready. If a machine died, its jobs go back in the queue.
2. Start waiting jobs on machines that have room, least busy team first.
3. If jobs are still waiting, rent a machine for them: the smallest that fits, or a bigger one if that team already has a few, so a burst doesn't use up every slot. Never more than 10 machines, and never more than 8 for one team.
4. Switch off any machine that has been empty for 5 minutes.

If the cloud has no capacity, the broker waits a little longer each time before asking again. Before renting a machine it writes down what it's about to do, so if it crashes halfway it can work out what happened when it starts again.

## Tools

- Claude (Claude Code) for coding and for working out the approach. It went through the brief and the trace data with me, and I used the `grill-me` skill to have it question my plan before any code was written. It also wrote the tests and the docs.
- Obsidian for planning notes
- Postman for testing the API
- Docker Compose to run it, GitHub Actions for CI
