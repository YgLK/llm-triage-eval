SHELL := /bin/zsh

.PHONY: check postgres-up

check:
	uv run --locked prek run --all-files

postgres-up:
	docker compose up -d postgres
