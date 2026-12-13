COMPOSE      = docker compose -f infra/docker-compose.yml --env-file infra/.env
TEST_COMPOSE = docker compose -f infra/docker-compose.test.yml

.PHONY: env up down logs migrate admin secrets test test-unit test-sql test-stack stack-up stack-down gate eval-offline seed-demo

env:           ## make env DOMAIN=chat.example.com  (creates infra/.env and fills the secrets; safe to repeat)
	scripts/init-env.sh $(if $(DOMAIN),--domain $(DOMAIN))
up:            ## build and start everything
	$(COMPOSE) up -d --build
down:
	$(COMPOSE) down
logs:
	$(COMPOSE) logs -f --tail=200 api worker
migrate:
	$(COMPOSE) run --rm migrate
admin:         ## make EMAIL=you@example.com admin
	$(COMPOSE) exec api onechat create-platform-admin $(EMAIL)
secrets:
	$(COMPOSE) run --rm --no-deps api onechat generate-secrets

backup:        ## Postgres + files + OpenSearch snapshot + Redis into one archive (see docs/runbook.md#backups)
	scripts/backup.sh

restore:       ## make restore ARCHIVE=/var/backups/onechat/onechat-….tar[.age] [IDENTITY=age-key.txt]
	scripts/restore.sh $(ARCHIVE) $(if $(IDENTITY),--identity $(IDENTITY))

gate:          ## legacy-branding gate (must pass every phase)
	python3 scripts/check_no_legacy_branding.py --root .

test-unit:
	cd backend && python3 -m pytest tests/unit -q
test-sql:      ## needs a Postgres superuser DSN in ONECHAT_TEST_PG (libpq format)
	cd backend && python3 -m pytest tests/sql -q
stack-up:
	$(TEST_COMPOSE) up -d --build --wait
stack-down:
	$(TEST_COMPOSE) down -v
test-stack: stack-up
	cd backend && ONECHAT_TEST_PG="host=localhost port=55432 user=postgres password=postgres" python3 -m pytest -q
test: gate test-stack

eval-offline:  ## gold-set regression check without services (logic only)
	cd backend && python3 -m onechat.cli eval offline --check onechat/eval/offline_expected.json
seed-demo:     ## make seed-demo TENANT=acme-cloud
	$(COMPOSE) exec api onechat demo seed --tenant $(TENANT)
