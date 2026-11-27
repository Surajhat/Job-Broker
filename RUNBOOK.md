# Runbook

This is the long version; the README has the short one. It's for whoever has to run the broker, change it, or explain it. Parts 1 to 7 are about running it. Part 8 onwards is how it works and why.

## Read this first

Only ever run one broker. It owns the database and runs the scheduler, so a second copy would launch every node twice.

All the state lives in two SQLite files. `broker.db` has the jobs, nodes, cost history and the simulated clock. `provider.db` is the fake cloud's own memory. Locally they're in `./var/`. Under Docker Compose they're at `/data` on the `broker-data` volume.

While the broker is down, nothing gets scheduled and nothing gets terminated, but nodes that are already up keep billing. A long outage costs money as well as time.

Restarting it is always safe, and there are tests for that.

## 1. Running it on your machine

You need Python 3.10 or newer. These commands work the same on Windows, macOS and Linux:

```bash
python scripts/dev.py setup    # creates .venv and installs the pinned packages
python scripts/dev.py check    # lint, all tests, and a quick replay. Takes about 10 seconds
python scripts/dev.py run      # starts the API on http://127.0.0.1:8000
```

On Linux and macOS, `make setup`, `make check` and `make run` do the same. On Windows, type `py` instead of `python` if `python` isn't found. Run `python scripts/dev.py` on its own to see every command.

Open http://127.0.0.1:8000/docs for an interactive page where you can try every call. Stop the service with Ctrl+C. It finishes the tick it's on, then exits.

By default one simulated second passes per real second, which is slow to watch. For a demo, start it like this:

```bash
SIM_SPEED=0 ALLOW_CLOCK_CONTROL=true python scripts/dev.py run
```

On Windows, put `SIM_SPEED=0` and `ALLOW_CLOCK_CONTROL=true` in `.env` instead, because that inline syntax only works in bash. Now the clock only moves when you tell it to, through `POST /v1/clock/advance`. Part 4 uses this.

If port 8000 is taken, set `API_PORT` in `.env` (or `HOST_PORT` for Docker Compose).

### On Windows

Everything above works in PowerShell or cmd, because `scripts/dev.py` and the smoke test are plain Python with nothing Linux specific. Docker Desktop runs the container the same way it runs on Linux. CI runs lint, every test and a replay on Windows as well as Linux, on Python 3.10 and 3.12.

Two things are different. Put settings in `.env` rather than in front of a command. And to try the API, use the page at `/docs` or Postman, because the `curl` examples in part 4 are written for bash and Windows PowerShell mangles their quotes.

I don't have a Windows machine, so before the first CI run the Windows support was checked by running everything on files converted to Windows line endings, the way Git checks them out on Windows. That covered lint, the tests, the replay, a `.env` with Windows line endings and a container build.

## 2. Settings, `.env` and the database

Every setting has a default, and you can change any of them with an environment variable of the same name. The easiest way is a `.env` file:

```bash
cp .env.example .env
```

Then edit it. When the same setting appears in more than one place, your shell wins over `.env`, and `.env` wins over the default. Put comments on their own line, or at least after a space and `#`.

### The database

`DATABASE_URL` says where the broker keeps its data. Only SQLite is supported, and the URL is `sqlite:///` followed by a path:

- `sqlite:///var/broker.db` (three slashes) is relative to the folder you start it from
- `sqlite:////data/broker.db` (four slashes) is an absolute path

If you don't set it, you get `./var/broker.db` locally and `/data/broker.db` on the volume under Compose. `PROVIDER_DATABASE_URL` works the same way for the fake cloud's file.

Anything that isn't a SQLite URL is refused at startup with a message that says so. The message names the scheme but not the rest of the URL, so a password in it won't end up in the logs. Postgres isn't supported because the whole design assumes one instance (see part 8).

### Every setting

| Variable | Default | What it does |
|---|---|---|
| `DATABASE_URL` | `sqlite:///var/broker.db` | Where jobs, nodes and cost history live |
| `PROVIDER_DATABASE_URL` | `sqlite:///var/provider.db` | Where the fake cloud keeps its nodes |
| `PROVIDER_SEED` | `1` | Seed for the fake cloud's outages and failed boots |
| `MAX_NODES` | `10` | Nodes alive at once. The provider's limit is 10 |
| `MAX_NODES_PER_TEAM` | `8` | Most nodes one team can hold |
| `GROW_AFTER_NODES` | `3` | Once a team has this many nodes, new ones are at least as big as all of them together |
| `IDLE_TIMEOUT_S` | `300` | Terminate a node after it has been empty this long |
| `AGING_S` | `3600` | After waiting this long, a job moves up one priority level |
| `STARVATION_S` | `1200` | After waiting this long, smaller jobs from the same team stop overtaking it |
| `BACKOFF_BASE_S` | `30` | First wait after a "no capacity" error. Doubles each time |
| `BACKOFF_MAX_S` | `300` | Longest wait between tries |
| `API_HOST` | `127.0.0.1` | Address to listen on (`0.0.0.0` inside the container) |
| `API_PORT` | `8000` | Port to listen on |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `SIM_SPEED` | `1` | Simulated seconds per real second. `0` freezes the clock |
| `TICK_REAL_S` | `1` | Real seconds between scheduler ticks |
| `ALLOW_CLOCK_CONTROL` | `false` | Adds `POST /v1/clock/advance`. For demos and tests only |

Two more are only read by Docker Compose: `HOST_PORT` (the port on your machine, default 8000) and `IMAGE_TAG` (default `dev`).

Bad node limits stop the service at startup instead of failing later. Changing anything needs a restart.

## 3. Running it with Docker Compose

```bash
docker compose up -d --build    # build and start
docker compose ps               # is it up and healthy?
docker compose logs -f broker   # follow the logs
docker compose stop broker      # stop it (nodes keep billing)
```

The data goes on a named volume called `broker-data`, mounted at `/data`. It survives `restart`, `stop`, rebuilds and `docker compose down`. It does not survive `docker compose down -v`, because `-v` deletes volumes. Don't type that on a machine you care about.

Compose reads `.env` too. If `DATABASE_URL` is set there, the container uses it. If not, it uses `/data/broker.db` on the volume. One thing to watch: the path is inside the container, and everything apart from `/data` is read only. With a path outside `/data` the broker fails at startup with `OSError: [Errno 30] Read-only file system` in the logs, and Docker keeps restarting it until you fix the setting.

Only the settings listed under `environment:` in `docker-compose.yml` reach the container. To change another one, add a line there in the same style.

The container runs as an ordinary user with a read only filesystem and no extra Linux capabilities. The port is bound to `127.0.0.1` only, because the API has no authentication yet.

## 4. Using the API, step by step

Start it in demo mode (see part 1) and follow along. The responses below are real, just trimmed.

Submit a job:

```bash
curl -X POST localhost:8000/v1/jobs -H 'content-type: application/json' \
  -d '{"team":"nlp","client_key":"finetune-7","gpus":4,"estimated_minutes":90,"priority":"high"}'
```

```json
{"id":1,"team":"nlp","client_key":"finetune-7","gpus":4,"estimate_s":5400,"priority":"high",
 "state":"queued","node_id":null,"submitted_at":"2026-11-27T06:16:04Z","started_at":null,"finished_at":null}
```

That's a 201. The fields are `team` (lower case letters, digits, `-` and `_`), `client_key` (any string you choose, unique per team), `gpus` (1, 2, 4 or 8), `estimated_minutes` and `priority` (`low`, `normal` or `high`, default `normal`).

Send exactly the same thing again and you get the same job back with a 200. Change a detail but keep the key and you get:

```json
{"detail":"client_key was already used for a different job"}
```

with a 409. Ask for 3 GPUs and you get a 422 with `gpus must be one of (1, 2, 4, 8)`.

On the next tick (within a second, or as soon as you move the clock) the broker launches a node for the job. You can see it with `curl localhost:8000/v1/nodes`, along with `used_gpus` for each node. Waiting jobs are at `/v1/queue`.

Move the clock 10 minutes so the node finishes booting:

```bash
curl -X POST localhost:8000/v1/clock/advance -H 'content-type: application/json' -d '{"seconds":600}'
curl localhost:8000/v1/jobs/1
```

```json
{"id":1, ... ,"state":"running","node_id":1,"submitted_at":"2026-11-27T06:16:04Z","started_at":"2026-11-27T06:24:34Z", ...}
```

It waited eight and a half minutes. Thirty seconds of that was waiting for the first tick, and the rest was the node booting. Now say it finished:

```bash
curl -X POST localhost:8000/v1/jobs/1/complete -H 'content-type: application/json' -d '{"outcome":"succeeded"}'
```

Cancelling it now gets a 409 (`job already succeeded`). Cancelling a queued or running job works, and cancelling twice is harmless.

Move the clock another 10 minutes, so the idle node gets terminated, and ask for the cost:

```bash
curl 'localhost:8000/v1/reports/cost'
```

```json
{"start":"1970-01-01T00:00:00Z","end":"2026-11-27T06:36:04Z",
 "teams":{"nlp":{"gpu_hours":0.1,"busy_cost":0.1125,"overhead_cost":0.975,"total_cost":1.0875}},
 "totals":{"gpu_hours":0.1,"busy_cost":0.1125,"overhead_cost":0.975,"total_cost":1.0875}}
```

You can check that by hand. A `gpu-m` costs $4.50 an hour. The job used all 4 GPUs for 90 seconds, which is 0.1 GPU hours and $0.1125. The node lived for 870 seconds (480 before the job could start, 90 running it, and 300 idle until the reaper took it), which is $1.0875. The other $0.975 is overhead.

Pass `start` and `end` as ISO times to get one window, for example `?start=2026-11-27T00:00:00Z&end=2026-11-28T00:00:00Z`. Without them you get everything up to the simulated now.

### Errors

| Status | When |
|---|---|
| 404 | No job with that id |
| 409 | A `client_key` reused with different details, cancelling a finished job, or completing a job that isn't running |
| 422 | Anything invalid: GPUs, priority, a missing or misspelt field, a bad time in the cost report |

## 5. Tests, the replay and CI

```bash
python scripts/dev.py test           # 74 tests, about 5 seconds
python scripts/dev.py replay-quick   # replay the trace once with my settings, a few seconds
python scripts/dev.py replay         # replay with every policy and three seeds, about 1.5 minutes
python scripts/dev.py smoke          # build the container, restart it, check nothing was lost. About a minute
```

Each one also works as `make test`, `make replay` and so on, on Linux and macOS.

The smoke test needs Docker, and works on Windows with Docker Desktop. If any check fails, it prints the container's last log lines. It uses its own Compose project and deletes its own volume afterwards, so it won't touch your data. Your shell settings beat `.env`, so a local `.env` can't change what it tests.

You can also run the replay directly, on any trace with the same columns: `python scripts/replay_trace.py other.csv --seeds 1 2 3 4 5`.

CI is in `.github/workflows/ci.yml`. On every push and pull request it runs `python scripts/dev.py check` (lint, the tests and a quick replay) on Linux and Windows, with Python 3.10 and 3.12, then the container smoke test on Linux. When you push a tag like `v1.2.0`, it also builds the image and pushes it to GitHub's container registry as `ghcr.io/<owner>/<repo>:v1.2.0`. I've run the same steps locally but the workflow hasn't run on GitHub yet.

## 6. Day to day

### Is it healthy?

- `GET /healthz` says whether the process can answer and the ticker thread is still alive. If it fails, restart it.
- `GET /readyz` checks the database can be read and that the scheduler has had a good tick in the last 30 seconds. Docker's health check uses this one.
- `GET /metrics` is for Prometheus: jobs by state, the oldest queued job's wait, nodes alive, total spend, capacity errors, failed boots, orphan nodes, tick errors and seconds since the last good tick.

Docker restarts a container that exits, but not one that's merely unhealthy. That's why the alerts in part 7 matter.

### Logs

Logs are one JSON object per line, so you can search them by field. These are the events worth knowing:

| Event | Meaning |
|---|---|
| `job_queued`, `job_started`, `job_finished` | A job changed state. `job_started` includes how long it waited |
| `node_launched`, `node_ready`, `node_terminated` | A node changed state. `node_terminated` says whether it was idle or its slot was needed |
| `node_lost` | A node failed to boot or vanished. Its jobs went back to the queue |
| `capacity_unavailable` | The provider had none of that node type. The broker will try again later |
| `orphan_node_removed` | The provider had a node the broker didn't know about. It's been terminated |
| `tick_failed` | A scheduler tick crashed. The error is attached. Ticking carries on |

### Useful commands

```bash
curl -s localhost:8000/v1/queue                 # who is waiting
curl -s localhost:8000/v1/nodes                 # who holds the nodes
curl -s 'localhost:8000/v1/reports/cost?start=2026-11-01T00:00:00Z'
docker compose logs --tail=100 broker | grep -v '"INFO"'   # only warnings and errors
```

### Backup and restore

Back up at least once a day and always before an upgrade. It's safe while the broker is running:

```bash
docker compose exec broker python -m app.services.backup /data/backups/$(date +%F-%H%M)
docker compose cp broker:/data/backups ./backups
```

Don't skip the second line. A backup that sits on the same volume won't help you if you lose the volume. Locally the backup command is `.venv/bin/python -m app.services.backup backups/today` (`.venv\Scripts\python` on Windows).

To restore, swap `STAMP` for the backup folder's name:

```bash
docker compose stop broker
docker compose run --rm --no-deps broker sh -c \
  'rm -f /data/*.db-wal /data/*.db-shm && cp /data/backups/STAMP/*.db /data/'
docker compose up -d broker
```

A restore takes you back in time, so any jobs submitted after the backup are gone and teams have to send them again. Their client keys make that safe. With a real cloud provider you'd restore only `broker.db`, because the provider keeps its own truth and the broker's first tick terminates nodes it doesn't recognise. `provider.db` is restored here only because the provider is fake.

### Releasing, upgrading and rolling back

1. Merge to the main branch. CI runs everything, including the smoke test.
2. Tag the commit `vX.Y.Z` and push the tag. CI publishes the image.
3. On the server, take a backup, point `image:` in `docker-compose.yml` at the registry, then run `IMAGE_TAG=vX.Y.Z docker compose pull broker && IMAGE_TAG=vX.Y.Z docker compose up -d --no-build`.
4. Check `/readyz`, `/metrics`, and the logs for `tick_failed`.

Compose stops the old container before starting the new one, so the API is down for a few seconds. Clients should retry their submits, which is safe because of client keys.

To roll back, do step 3 with the previous tag. If the release changed the database schema, the old code refuses to start and prints `database schema N, this code needs M`. In that case restore the backup from step 3. There are no automatic migrations yet.

## 7. Alerts and what to do about them

The platform team is small, so only two alerts page anyone, and only for problems that won't fix themselves. Capacity errors and failed boots are expected and handled, so they don't alert at all. Save these rules as `alerts.yml` and load them into Prometheus. I haven't tested them against a real Prometheus.

```yaml
groups:
  - name: job-broker
    rules:
      - alert: BrokerDown
        expr: up{job="job-broker"} == 0
        for: 5m
        labels: {severity: page}
        annotations: {summary: "Broker not reachable; nodes may be billing unmanaged"}

      - alert: SchedulerStalled
        expr: broker_seconds_since_successful_tick > 120
        for: 3m
        labels: {severity: page}
        annotations: {summary: "No successful scheduler tick"}

      - alert: JobsStuckInQueue
        # Longer than the worst burst wait in the replay (about 90 minutes).
        expr: broker_oldest_queued_seconds > 7200
        for: 10m
        labels: {severity: ticket}
        annotations: {summary: "A job has waited over 2 hours"}

      - alert: OrphanNodeFound
        expr: increase(broker_orphan_nodes_total[1h]) > 0
        labels: {severity: ticket}
        annotations: {summary: "The provider had a node the broker did not know"}

      - alert: SpendRateHigh
        # 10 gpu-l nodes cost $85 an hour. Set this from the real budget.
        expr: increase(broker_spend_dollars_total[6h]) > 360
        labels: {severity: ticket}
        annotations: {summary: "Over $60 an hour on average for 6 hours"}
```

### BrokerDown (pages)

Run `docker compose ps` and `docker compose logs --tail=100 broker`. Then `docker compose up -d broker`. A bad setting or a schema mismatch is printed at startup, so the logs usually tell you straight away. If you can't get it back soon, go to the provider's console and terminate idle nodes by hand. The broker notices when it comes back.

### SchedulerStalled (pages)

Look for `tick_failed` in the logs, which carries the error. Check the disk the volume is on, because a full disk stops every write. Restart with `docker compose restart broker`. If it comes back, roll back to the previous release and keep the logs.

### JobsStuckInQueue (ticket)

`/v1/queue` shows which team is waiting and `/v1/nodes` shows who holds the slots. Lots of `capacity_unavailable` in the logs means the provider has nothing to give: the broker keeps retrying, so tell the team. If one team is at its 8 node cap, or all 10 slots are busy, that's a burst doing what bursts do, and you should ask the owner whether to cancel something. If there are free slots and no errors, it's a bug. Keep the logs and a backup.

### OrphanNodeFound (ticket)

The broker has already terminated it. The question is why it existed. Was a backup restored, did someone run a second broker, or did someone launch a node by hand?

### SpendRateHigh (ticket)

Pull the cost report for the last 6 hours. If `overhead_cost` is high, nodes are sitting idle or half empty. A shorter `IDLE_TIMEOUT_S` is the first thing to try.

### Other problems

| You see | Likely cause |
|---|---|
| `database URL must look like sqlite:///...` | `DATABASE_URL` isn't a SQLite URL |
| `Read-only file system` at startup in the container | `DATABASE_URL` points outside `/data` |
| `database schema 2, this code needs 1` | Older code on a newer database. Restore the backup taken before the upgrade |
| `address already in use` | Something else has the port. Change `API_PORT`, or `HOST_PORT` for Compose |
| The clock never moves | `SIM_SPEED=0`. That's demo mode |
| `/v1/clock/advance` returns 404 | `ALLOW_CLOCK_CONTROL` is off, which is the default |

## 8. How it works

### The parts

```
app/
  main.py      starts everything: settings, database, scheduler thread, web server
  config.py    every setting, read from the environment or .env
  api/         the HTTP endpoints
  scheduler/   the tick (scheduler.py), the rules it follows (policy.py), the clock thread
  provider/    the fake cloud
  services/    job lifecycle (broker.py), cost report, metrics, backup
  models/      plain data: jobs, nodes, errors, time formats
  database/    the SQLite tables and shared queries
scripts/       dev.py (every command), replay_trace.py, smoke_test.py (the container test)
tests/         74 tests, about 5 seconds
```

If you're reading the code for the first time, start with `scheduler/policy.py`, then `scheduler/scheduler.py` from `run()`.

`app/main.py` builds everything at startup. It opens the database, creates the fake provider and the `Broker`, starts the ticker thread, and hands the web server the routes from `app/api/`.

`Broker` (`app/services/broker.py`) handles what teams do: submit, cancel, complete, and the read only views. It also owns the simulated clock. `Broker.tick(now)` saves the new time, then asks the `Scheduler` (`app/scheduler/scheduler.py`) to do one round.

The scheduler does the work, but every decision about who goes first, which node and which size comes from small functions in `app/scheduler/policy.py`. They never touch the database, so you can read and test each rule on its own.

One lock covers every public method on the broker, so an API request and a tick can't change things at the same time.

### One tick, in more detail

Sync compares our `nodes` table with what the provider reports. A node that finished booting becomes `ready` and its idle timer starts. A node that failed or vanished is marked lost, its open runs are closed at the time billing stopped, and its jobs go back to `queued` with their original `submitted_at`, so they keep their place in line. A node the provider has and we've never heard of is an orphan: we terminate it and record it as `(unattributed)` so the cost report still matches the bill.

Place calls `policy.next_placement` again and again until it returns nothing. Each call picks one job and one ready node, following the fairness rules below.

Launch first works out which queued jobs don't fit anywhere, counting free space on nodes that are still booting. Without that, one job could get a new node on every tick until the first one booted. The team holding the fewest nodes gets the next one. At the 10 node limit it gives back an idle node that nothing in the queue can use, if there is one. Otherwise it stops.

Reap terminates every ready node that has had no running job for `IDLE_TIMEOUT_S`.

### Fairness

1. Between teams, the team with the fewest GPUs running goes first. A tie goes to the team that has been waiting longest.
2. Inside a team, it's higher priority first, then oldest. After `AGING_S` (an hour) a job counts as one level higher, so low priority work can't wait forever.
3. Smaller jobs can jump ahead of a job that doesn't fit yet, but only until it has waited `STARVATION_S` (20 minutes). After that, nothing behind it in that team starts, the team's nodes drain, and the big job gets its room.
4. No team holds more than 8 of the 10 node slots.

Priority is never compared between teams. If it were, every team would mark every job high. I left the rule between teams as "least usage first" because it's easy to explain to a team that's waiting, and it can't be gamed.

The cap costs something: capacity can sit unused while one team waits. I measured it with five seeds in a separate script that is not part of the replay command. Taking the cap away cut vision's worst wait from 90 minutes to 74, but pushed speech's up from 23 to 36 and platform's from 10 to 16. I'd rather the small teams didn't pay for one team's burst.

### High priority

High priority changes the order inside a team and nothing else. It never interrupts a running job, because that throws away paid work and the job has to start again from scratch.

### Picking a node size

The broker picks the smallest node type that holds all of a team's waiting jobs. If that type is backing off after a capacity error, it tries the others that still fit the first job, cheapest first.

Once a team holds 3 nodes, each new node must be at least as big as everything the team already holds. This rule came out of the replay. Without it, a burst arriving one job at a time got a stream of 1 GPU nodes and ran out of slots with only 8 GPUs to show for them.

### When the provider says no

`CapacityUnavailable` puts that node type in a backoff table: 30 seconds, then 60, 120, and at most 300. The table is in the database, so a restart doesn't start a retry storm. Other node types are tried meanwhile, and jobs keep landing on nodes that already exist.

A node that never boots is reported as failed after 15 minutes. Its jobs go back in the queue and the next launch replaces it.

### Interruptible nodes

I didn't use them. They're 35% of the price, so they could cut the bill a lot, but they need the fake provider to model taking nodes back, and a rule for jobs that keep losing their work. If I added them, I'd start with low priority jobs that opt in, and requeue a job when its 2 minute notice arrives. The requeue path already exists for lost nodes.

### Who pays for what

A node belongs to one team for its whole life, so that team pays its whole bill. The report splits it in two:

- `busy_cost` is the node's price times the share of its GPUs that were running jobs
- `overhead_cost` is the rest: booting, idle time, unused GPUs and the 10 minute minimum

Overhead depends partly on the broker's own choices (idle timeout, node size), so I show it as its own number instead of folding it into a rate where nobody would see it.

Nodes that never booted, and orphans, go to `(unattributed)`. No team could have avoided them, and the API doesn't allow brackets in team names, so they can't be mixed up with a real team. The trace does have a real team called `platform`, which is why I didn't use that name.

For a time window, only the part inside the window counts. The extra seconds from the 10 minute minimum are placed right after the node was terminated. A node that's still alive counts up to the simulated now. Over all time, the report adds up to exactly what the fake provider would bill, and there's a test for that.

### Why restarts are safe

Everything that matters is in SQLite, including the clock, and nothing important lives only in memory. Three details make it hold up when the process dies at a bad moment:

1. Before calling `launch_node`, the broker saves the plan with a random token and passes the token to the provider. If it dies during the call, the next sync either finds the node by its token or sees the provider never got the call and marks the plan `aborted`.
2. When terminating, it tells the provider first and saves second. The other way round, a crash in between would leave a node billing that we think is gone.
3. Every tick compares our records with the provider's, so anything that slipped through gets fixed on the next one.

There are tests that kill the broker at each of those points and check that nothing is duplicated or lost.

### Assumptions I made

- The provider also has `list_nodes` and `find_node`, and `launch_node` accepts a token that makes retries safe. Real clouds have these. The exercise only listed launch and terminate.
- One broker owns the whole provider account, so any node it doesn't know is an orphan.
- `client_key` is required, and it's unique per team, not globally.
- A job on a lost node starts again from the beginning, keeps its place in line, and has no retry limit. Its GPU hours include the lost run.
- A job that reports `failed` is not retried.
- The scheduler doesn't use the estimate for decisions. One job in the trace ran almost 14 times its estimate, so anything that relied on it would often be wrong. The estimate is still checked and stored.
- A failed boot is billed for the 15 minutes until the provider reports it.
- Capacity outages hit one node type at a time and last 10 to 40 minutes.

### Why one instance and SQLite

The platform team is small and doesn't want to be paged. One process with one database file is the least there is to break, and backup is copying a file. The price is a few seconds of downtime on every upgrade, and no failover. Running more than one broker would need a shared database such as Postgres and a lock so only one of them schedules. That's on the list in part 10.

## 9. The trace and the replay

### What was wrong with the data

| Problem | What I did |
|---|---|
| 494 rows. Two ask for 3 and 16 GPUs (lines 88 and 393) | Dropped, as the API would refuse them |
| 14 rows repeat an earlier row | Dropped as client retries. 13 are identical text. One pair (lines 351 and 352) is the same moment written in two time zones. The trace has no client key, so this is a guess, and some of the repeats inside the vision burst could be real jobs |
| 15 timestamps use +01:00 or -07:00 | Converted to UTC |
| 15 rows are out of time order | Sorted |
| Vision sends about 160 single GPU jobs between 06:10 and 06:15 on 5 March | Kept. It's the real fairness test |
| Some jobs run far past their estimate, up to 835 minutes against 60 | Kept. The broker never relies on the estimate |

That leaves 478 jobs. Failed and cancelled rows still run for their `actual_minutes` and count for cost and waiting time. Wait means from submit to first start, so it includes boot time.

### My settings, seed 1 (waits in minutes)

| Team | Jobs | p50 | p90 | p99 | Max | Started within 10 min | Cost |
|---|---|---|---|---|---|---|---|
| forecast | 63 | 0.0 | 7.5 | 33.0 | 33.0 | 98% | $299 |
| nlp | 80 | 2.5 | 8.0 | 43.5 | 43.5 | 95% | $680 |
| platform | 24 | 0.0 | 7.0 | 8.0 | 8.0 | 100% | $395 |
| speech | 56 | 6.0 | 8.0 | 23.0 | 23.0 | 93% | $1,137 |
| vision | 255 | 8.0 | 69.1 | 89.1 | 90.0 | 51% | $707 |
| all | 478 | 6.0 | 63.6 | 88.1 | 90.0 | 72% | $3,223 |

Another $4 is `(unattributed)`. Jobs ran for 2,092 GPU hours, so even at the cheapest rate of $1 per GPU hour the floor was $2,092. Overhead came to $973, 30% of the bill.

The bad overall p90 is vision's burst and nothing else. With no queueing at all, demand at that moment would have been about 200 GPUs, against the 80 that 10 of the biggest nodes can hold. Some waiting can't be avoided.

### Against the alternatives (mean of seeds 1 to 3)

| Policy | Cost | p50 | p90 | p99 | Within 10 min |
|---|---|---|---|---|---|
| Mine: one team per node, 5 minute idle timeout | $3,188 | 6.2 | 64.0 | 88.6 | 71% |
| Shared nodes (breaks the security rule) | $3,104 | 4.7 | 66.6 | 89.2 | 70% |
| Idle timeout 0 minutes | $3,129 | 6.2 | 64.0 | 88.6 | 71% |
| Idle timeout 10 minutes | $3,285 | 6.2 | 64.3 | 88.8 | 72% |
| Idle timeout 20 minutes | $3,365 | 5.7 | 87.7 | 117.5 | 69% |
| No cap per team | $3,192 | 6.2 | 58.9 | 69.8 | 71% |
| My first design, node size from waiting jobs only | $2,959 | 7.0 | 178.5 | 223.8 | 62% |

A given seed produces the same outages at the same simulated times whichever policy runs, so the comparison is fair on that front. Failed boots are drawn by launch number, so those differ once two policies launch differently.

Shared nodes against dedicated ones is the comparison the exercise asked for. Here Security's rule costs about $84 a week, roughly 3%. The effect on waits is mixed: platform and forecast wait less when sharing (p90 0.5 against 7.0, and 5.0 against 7.5), while speech waits more (12.2 against 8.0). I kept the rule. Take the $84 as a rough figure, because my launch logic was tuned for dedicated nodes and the shared run has no per team cap.

I started with a 10 minute idle timeout. Five minutes was $97 cheaper with the same waits. Zero was another $59 cheaper in this replay, but I kept 5 minutes as a margin against relaunching during outages. That's judgement, not something I measured. I haven't worked out why 20 minutes makes waits worse.

These numbers come from one synthetic week and three seeds, and I tuned the settings on the same data I measured them on. Another week could look different.

## 10. Known limits and what I'd do next

| Limit | What it means |
|---|---|
| No authentication | Anyone who can reach the API can claim any team, and cancel or complete any job. The node separation rule trusts the `team` field, so this matters most |
| SQLite only, one instance | No failover, and a few seconds of downtime per upgrade |
| No interruptible nodes | The bill is higher than it needs to be |
| No paging on job lists, no history endpoint | Fine at this size |
| No automatic schema migrations | A schema change needs a manual step |
| The cost report reads all history each time, and `/metrics` calls it | Gets slower as history grows |
| An idle node given back for a slot, then the launch fails | The idle node was lost for nothing |
| A team at its cap whose idle nodes are too small | It waits for the idle timeout |
| No retry limit for jobs on lost nodes | A bad batch of nodes could loop a job |
| Base image pinned by tag, not digest | Builds aren't fully reproducible |

What I'd do next, in order:

1. Give each team an API token and take the team from the token, not the request body.
2. Bring overhead down, for example by sizing nodes from recent demand.
3. Interruptible nodes for jobs that opt in.
4. Postgres and a leader lock, if one instance ever stops being enough.
5. Test the settings on more traces and more seeds.
