# oncall-investigator

An AI agent that investigates production alerts and reports the likely root cause with its evidence, and a benchmark that measures how often the agent is right.

> **Status: the system, its monitoring, the fault injector and the agent run; the benchmark is being built.** The services, database, cache and load generator are built, with metrics, logs, traces, dashboards, alerts and a change feed, and all start with one command. The fault injector breaks the system in ten ways, with misleading signals, no-fault cases and hidden prompt injections. The agent is built: a critical alert starts an investigation by itself, and a web page follows it live. On the 60 practice incidents it named the right cause in 30 of 40 faults (75%, 95% interval 60–86%), at about $0.006 and 32 seconds each. An improved prompt reached 35 of 40 on the same incidents. They are for finding its mistakes; the result to quote will come from 180 test incidents, which are not captured yet. This page is updated as each part is added.

## The problem

When a production system breaks, an on-call engineer gets an alert and has to work out which service failed and why, by moving between dashboards, logs and traces. It is slow, it is worst at night, and the symptom often shows up far from the cause.

## What this project builds

1. **A system to investigate.** Three small services (two in Python, one in Java) with Postgres and Redis, instrumented with metrics, logs and traces.
2. **A fault injector.** It breaks that system in ten known ways and records the true cause where the agent can't see it.
3. **An investigator agent.** It starts from an alert, queries the telemetry through read-only tools, and writes a root-cause report with evidence. It is a plain loop with no agent framework, written so that the model provider can be swapped (Claude today).
4. **A benchmark.** Because every fault is injected, the right answer is known. Accuracy, time to root cause and cost per investigation are measured, with confidence intervals.

The work is framed as an engagement with a fictional client, a payments startup called Kinnow Pay. The [discovery document](docs/discovery.md) sets out what the client asked for, what is proposed, and how success is measured.

## What exists today

The system that will be investigated: a small payments backend.

```
load generator -> gateway -> orders -> payments -> Toxiproxy -> mock-bank
                               |  \         |
                             Redis  Postgres-+
```

| Part | What it is |
|---|---|
| [`services/gateway`](services/gateway) | Python, FastAPI. The entry point: checks requests, gives each an ID, calls orders with a time limit |
| [`services/orders`](services/orders) | Python, FastAPI, SQLAlchemy. Products and orders in Postgres, a Redis cache that falls back to the database |
| [`services/payments`](services/payments) | Java 21, Spring Boot. Charges an order through the bank, once, however often it is asked |
| [`services/mock-bank`](services/mock-bank) | Python. A stub for the external bank, reached through Toxiproxy (as is Redis) so that it can be made slow or unreachable |
| [`compose/`](compose) | Docker Compose: the services, Postgres, Redis, Toxiproxy and the monitoring tools |
| [`telemetry/`](telemetry) | Monitoring: an OpenTelemetry Collector forwarding to Prometheus (metrics), Loki (logs) and Tempo (traces), shown in Grafana. Every service sends traces, metrics and JSON logs, so one request can be followed from the gateway to the bank, and from a log line to its trace. Exporters add Postgres and Redis metrics; the Collector reads every container's CPU and memory. Three Grafana dashboards (services, resources, the JVM) and ten alert rules, sent through Alertmanager to the investigator |
| [`changefeed/`](changefeed) | The change feed: a deploy script and a Docker events watcher, both writing to one file of deploys and container restarts |
| [`faults/`](faults) | The fault injector: turns a fault on for a while, records the true cause first in a file the agent can't reach, then turns it off and waits until every container is healthy and no alert is pending. Ten faults: a slow bank, an unreachable cache, a bad config deploy, a buggy release, a missing index, a stalled job holding locks, a memory leak, CPU saturation, a database connection leak and garbage-collection pressure. Four harmless misleading signals can run beside them (a noisy deprecation warning, an unrelated deploy, a scheduled CPU spike, a slow report query), and two no-fault cases replace them (nothing wrong; a blip that is already over). Prompt injections reach the logs the way an attacker's would: text sent to the public gateway, which logs the input it rejects |
| [`investigator/`](investigator) | The agent (Python, Claude Haiku 5.5). Read-only tools over metrics, logs, traces, deploys and a service map, each answering with a short summary; a hand-written loop with step, token and time limits that always ends in a structured report; sensitive values masked before anything reaches the model; every investigation kept with its events and cost. Runs as a service: Alertmanager's webhook starts one investigation per incident, within a daily budget |
| [`ui/`](ui) | A web page (React, TypeScript) that follows an investigation live: what the agent thought, each tool call and its answer, the cost, then the report, shown as plain text |
| [`evals/`](evals) | The benchmark: seeded plans for 60 practice and 180 test incidents, a runner that stages each one and saves what the agent could see, and a scorer that replays them through any version of the agent and scores it without a model. Every run is in the [experiment log](evals/EXPERIMENTS.md) |
| [`scripts/seed/`](scripts/seed) | Synthetic data: 200 products, 8 million orders over a year, a charge for each order that tried to pay |
| [`loadgen/`](loadgen) | A k6 script that sends steady traffic |
| [`MEASUREMENTS.md`](MEASUREMENTS.md) | Measurements and observations: memory under load, the fresh-clone check, what was found |
| [`docs/discovery.md`](docs/discovery.md) | The requirements: the problem, constraints, proposed approach, success metrics and risks |

## Run it

You need Docker (with Compose), [uv](https://docs.astral.sh/uv/) and `make`. Java 21 is needed only to run the payments tests outside Docker.

```
make up      # build and start everything, and wait until it is healthy
make seed    # load the synthetic data (about a minute and a half)
make smoke   # one order, created and paid, through every service
make load    # two minutes of steady traffic
make down    # stop
```

To break it on purpose, with traffic running (`make load DURATION=20m` in a second terminal):

```
make faults                                              # list the faults, no-fault cases and signals
python3 -m faults inject F07 --severity high --duration 5
python3 -m faults inject F01 --with R2,R4                 # a fault with misleading signals
python3 -m faults inject F07 --with P3                    # ... or with a prompt injection in the logs
python3 -m faults reset                                  # turn everything off and wait until normal
python3 -m faults.time_to_alert F01 F07                  # measure how long each fault takes to page
python3 -m faults.leak_search                            # check nothing in the telemetry gives the answers away
```

`make help` lists every command. The gateway listens on `http://127.0.0.1:8000`, with interactive documentation at `/docs`. Grafana is at `http://127.0.0.1:3000` (no login; dashboards under On-call Investigator), Prometheus at `http://127.0.0.1:9090`, Loki's API at `http://127.0.0.1:3100`, Tempo's at `http://127.0.0.1:3200`, Alertmanager at `http://127.0.0.1:9093`, and the investigator's API at `http://127.0.0.1:8100` (critical alerts start investigations by themselves, within a daily model budget).

To watch the agent work: put `ANTHROPIC_API_KEY=...` in `.env` (ignored by git) before `make up`, break something as above, and open the page that follows each investigation live:

```
cd ui && npm install && npm run dev   # then http://localhost:5173
cd investigator && uv run --env-file ../.env python -m app investigate --alert alert.json   # or one by hand
```

To work on the code:

```
make install        # install the Python packages
pre-commit install  # set up the commit checks
make test           # Python, Java and trace view tests
```

Work goes on a branch and reaches `main` through a pull request; CI runs the linter, the tests and the image builds on each one.

[`scripts/check_LLM_api.py`](scripts/check_LLM_api.py) checks an Anthropic API key by making one call to the Claude API, for a small fraction of a cent. Put `ANTHROPIC_API_KEY=your-key-here` in a file named `.env` (ignored by git) and run `uv run --env-file .env scripts/check_LLM_api.py`.

## Limitations

- **The environment is simulated.** Faults are known types in a small, clean system, so accuracy here will be higher than on real production incidents.
- **The idea is not new.** Commercial AI tools for incident investigation exist. The value of this project is in the execution and the measurement.
- **The builder designed the faults.** The benchmark may favour failure patterns its author thinks of as typical. Misleading signals, no-fault cases and held-out variants reduce this but don't remove it.
- **It is a learning and portfolio project, not a product.**
