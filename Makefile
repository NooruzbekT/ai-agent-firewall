.PHONY: install lint fmt test test-unit test-e2e test-front up down demo gen-api reset dev

install:
	$(MAKE) -C backend install

lint:
	$(MAKE) -C backend lint

fmt:
	$(MAKE) -C backend fmt

test:
	$(MAKE) -C backend test

test-unit:
	$(MAKE) -C backend test-unit

test-e2e:
	$(error test-e2e: not implemented yet, stage 24.12)

test-front:
	$(error test-front: not implemented yet, stage 25.12)

up:
	$(error up: not implemented yet, stage 26.12)

down:
	$(error down: not implemented yet, stage 26.12)

demo:
	$(error demo: not implemented yet, stage 26.12)

gen-api:
	$(error gen-api: not implemented yet, stage 25.12)

dev:
	$(MAKE) -C backend dev

reset:
	$(MAKE) -C backend reset
