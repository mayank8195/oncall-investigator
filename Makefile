# Short names for the commands used every day.
# Run `make` or `make help` to list them.

COMPOSE := docker compose -f compose/compose.yaml
PYTHON_SERVICES := gateway orders mock-bank

.DEFAULT_GOAL := help
.PHONY: help install up down clean ps logs seed load smoke lint test test-python test-java test-ui check-config reload changes faults capture evals

help: ## List the commands
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  make %-12s %s\n", $$1, $$2}'

install: ## Install every Python service's packages into .venv
	uv sync --all-packages

# --remove-orphans: also stop containers of services no longer in compose.yaml
up: compose/.env ## Build and start the whole system, and wait until it is healthy
	$(COMPOSE) up --build --detach --wait --remove-orphans

# Random secrets, made once per machine: the services' internal settings API
# token, and the key behind the investigator's redaction stand-ins. Compose
# reads compose/.env by itself; git ignores it (.env). A machine set up before
# the investigator has the token only, so `up` adds the key when it is missing
compose/.env:
	@echo "INTERNAL_TOKEN=$$(openssl rand -hex 16)" > $@
	@chmod 600 $@

up: redaction-key
.PHONY: redaction-key
redaction-key: compose/.env
	@grep -q '^REDACTION_KEY=' compose/.env || echo "REDACTION_KEY=$$(openssl rand -hex 32)" >> compose/.env

# `up` recreates a container only when its compose.yaml entry changes, not when
# a config file mounted into it is edited; those are re-read on a restart.
reload: ## Restart the monitoring tools, so they read edited config files
	$(COMPOSE) restart otel-collector prometheus loki tempo grafana alertmanager

down: ## Stop the system; stored data (database, telemetry) is kept
	$(COMPOSE) down

clean: ## Stop the system and delete all stored data
	$(COMPOSE) down --volumes

ps: ## Show each container and its health
	$(COMPOSE) ps

logs: ## Follow the logs of every service
	$(COMPOSE) logs --follow --tail 50

seed: ## Load the synthetic data: 200 products, 8,000,000 orders, a charge per paid or failed order (a few minutes)
	$(COMPOSE) exec -T postgres psql -q -v ON_ERROR_STOP=1 -U orders -d orders < scripts/seed/orders.sql > /dev/null
	@# Charges are made from the orders that tried to pay, so the databases agree.
	@# Neither login can read the other's database, so the rows are copied across.
	$(COMPOSE) exec -T postgres psql -q -v ON_ERROR_STOP=1 -U payments -d payments \
		-c "CREATE UNLOGGED TABLE IF NOT EXISTS seed_orders (order_id bigint, customer_email text, amount_paise bigint, merchant_id text, status text, created_at timestamptz)" \
		-c "TRUNCATE seed_orders"
	$(COMPOSE) exec -T postgres psql -q -v ON_ERROR_STOP=1 -U orders -d orders \
		-c "\copy (SELECT id, customer_email, amount_paise, merchant_id, status, created_at FROM orders WHERE status <> 'pending') TO STDOUT" \
	| $(COMPOSE) exec -T postgres psql -q -v ON_ERROR_STOP=1 -U payments -d payments -c "\copy seed_orders FROM STDIN"
	$(COMPOSE) exec -T postgres psql -q -v ON_ERROR_STOP=1 -U payments -d payments < scripts/seed/payments.sql > /dev/null
	$(COMPOSE) exec -T redis redis-cli DEL products:all > /dev/null
	@echo "Seeded."

load: ## Send steady traffic (override with RATE=20 DURATION=10m)
	$(COMPOSE) --profile load run --rm loadgen

faults: ## List the faults, controls and signals; inject and reset with python3 -m faults (see --help)
	python3 -m faults list

# caffeinate keeps the Mac awake; with the lid closed it still sleeps
SET ?= dev
capture: ## Run a benchmark set's incidents and save a snapshot of each (SET=dev or test; hours)
	caffeinate -ims python3 -m evals.capture $(SET)

# Paid: about $$0.007 an incident with Haiku 5.5. A test-set run needs
# FLAGS=--test-run, and there are six
AGENT ?= e0
evals: ## Run an agent version over a set's snapshots and score it (SET=dev AGENT=e0; costs money)
	PYTHONPATH=investigator uv run --package investigator --env-file .env python -m evals.run $(SET) $(AGENT) $(FLAGS)

changes: ## Follow the change feed: deploys and container starts, exits, OOM kills
	@mkdir -p changefeed/data && touch changefeed/data/changes.jsonl && tail -n 20 -f changefeed/data/changes.jsonl

smoke: ## One request through every service, to prove the flow works
	./scripts/smoke.sh

lint: ## Check the Python code's style and formatting
	uvx ruff check .
	uvx ruff format --check .

test: test-python test-java test-ui ## Run every test

test-python: ## Run the Python tests, one service at a time, then the fault injector's, the benchmark's and the investigator's
	@for service in $(PYTHON_SERVICES); do \
		echo "== $$service"; \
		uv run --directory services/$$service pytest -q || exit 1; \
	done
	@echo "== faults"
	uv run pytest -q faults
	@echo "== evals"
	PYTHONPATH=investigator uv run --package investigator pytest -q evals
	@echo "== investigator"
	uv run --directory investigator pytest -q

test-ui: ## Build the trace view and run its tests
	cd ui && npm ci --silent && npm run build && npm test

test-java: ## Run the payments tests
	cd services/payments && ./mvnw -q -B test

# Each tool checks its own config, using the image version pinned in compose.yaml
check-config: ## Check the telemetry config files and test the alert rules
	$(COMPOSE) run --rm --no-deps otel-collector validate --config=/etc/otelcol-contrib/config.yaml
	$(COMPOSE) run --rm --no-deps --entrypoint promtool prometheus check config /etc/prometheus/prometheus.yml
	$(COMPOSE) run --rm --no-deps --entrypoint promtool --workdir /etc/prometheus/tests prometheus test rules alerts.test.yml
	$(COMPOSE) run --rm --no-deps --entrypoint amtool alertmanager check-config /etc/alertmanager/alertmanager.yml
	$(COMPOSE) run --rm --no-deps loki -config.file=/etc/loki/loki.yaml -verify-config
	$(COMPOSE) run --rm --no-deps tempo -config.file=/etc/tempo/tempo.yaml -config.verify=true
