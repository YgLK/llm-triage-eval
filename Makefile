SHELL := /bin/zsh

CONFIG_FILE ?= llm_triage_eval.toml
SECRETS_FILE ?= .env
DOMAIN ?= kubernetes
SUBSET ?= smoke
MAX_CONCURRENCY ?= 1
NOTES ?=
UI_HOST ?= 127.0.0.1
UI_PORT ?= 8008

.PHONY: check postgres-up ui eval-smoke

check:
	uv run --locked prek run --all-files

postgres-up:
	docker compose up -d postgres

ui:
	uv run llm-triage-eval \
		--config-file $(CONFIG_FILE) \
		--secrets-file $(SECRETS_FILE) \
		ui \
		--host $(UI_HOST) \
		--port $(UI_PORT)

eval-smoke:
	uv run llm-triage-eval \
		--config-file $(CONFIG_FILE) \
		--secrets-file $(SECRETS_FILE) \
		eval \
		--domain $(DOMAIN) \
		--subset $(SUBSET) \
		--max-concurrency $(MAX_CONCURRENCY) \
		$(if $(NOTES),--notes "$(NOTES)",)
