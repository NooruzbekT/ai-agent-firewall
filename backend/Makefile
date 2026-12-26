# Рецепты без shell-синтаксиса, чтобы работать и под cmd.exe, и под sh.
ifeq ($(OS),Windows_NT)
  VENV_BIN := .venv/Scripts
  PYTHON ?= python
else
  VENV_BIN := .venv/bin
  PYTHON ?= python3
endif
PY := $(VENV_BIN)/python

.PHONY: install lint fmt test test-unit test-integration test-e2e dev reset

.venv/pyvenv.cfg:
	$(PYTHON) -m venv .venv

# Последним — pip check: lock мог отстать от pyproject.toml.
install: .venv/pyvenv.cfg
	$(PY) -m pip install --require-hashes --only-binary=:all: -r requirements-dev.lock
	$(PY) -m pip install --no-deps --no-build-isolation -e .
	$(PY) -m pip check

lint:
	$(PY) -m ruff check src tests ../scripts
	$(PY) -m ruff format --check src tests ../scripts
	$(PY) -m mypy
	$(VENV_BIN)/lint-imports

fmt:
	$(PY) -m ruff format src tests ../scripts
	$(PY) -m ruff check --fix src tests ../scripts

test:
	$(PY) -m pytest

test-unit:
	$(PY) -m pytest tests/unit

test-integration:
	$(PY) -m pytest tests/integration tests/contract

test-e2e:
	$(PY) -m pytest tests/e2e

dev:
	$(PY) ../scripts/dev.py run

reset:
	$(PY) ../scripts/dev.py reset
