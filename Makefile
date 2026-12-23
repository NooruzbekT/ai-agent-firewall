.PHONY: install install-front lint lint-front fmt test test-unit test-e2e test-front up down demo \
	check-isolation lock gen-api reset dev

ifeq ($(OS),Windows_NT)
  PYTHON ?= python
else
  PYTHON ?= python3
endif
UV_IMAGE := astral/uv:0.14.0-python3.13-trixie-slim
# Git Bash переписывает пути вида /w в аргументах docker.
export MSYS_NO_PATHCONV := 1

install:
	$(MAKE) -C backend install

install-front:
	npm --prefix frontend ci

lint:
	$(MAKE) -C backend lint

lint-front:
	npm --prefix frontend run typecheck
	npm --prefix frontend run lint

fmt:
	$(MAKE) -C backend fmt

test:
	$(MAKE) -C backend test

test-unit:
	$(MAKE) -C backend test-unit

test-e2e:
	$(MAKE) -C backend test-e2e

test-front:
	npm --prefix frontend test

up:
	docker compose up -d --build

# Данные шлюза и моков остаются; с нуля — docker compose down -v: тома только вместе,
# иначе журнал шлюза разойдётся с состоянием моков.
down:
	docker compose down

demo:
	$(PYTHON) scripts/demo.py

check-isolation:
	sh scripts/check_isolation.sh

lock:
	docker run --rm -v "$(CURDIR)/backend:/w" -w /w $(UV_IMAGE) uv pip compile pyproject.toml \
		--universal --generate-hashes --python-version 3.13 --no-header -o requirements.lock

gen-api:
	npm --prefix frontend run gen:api

dev:
	$(MAKE) -C backend dev

reset:
	$(MAKE) -C backend reset
