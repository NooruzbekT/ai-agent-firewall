.PHONY: install install-front lint lint-front fmt test test-unit test-e2e test-front up down demo gen-api reset dev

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
	$(error up: not implemented yet, stage 26.12)

down:
	$(error down: not implemented yet, stage 26.12)

demo:
	$(error demo: not implemented yet, stage 26.12)

gen-api:
	npm --prefix frontend run gen:api

dev:
	$(MAKE) -C backend dev

reset:
	$(MAKE) -C backend reset
