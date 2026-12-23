# Рецепты без shell-синтаксиса, чтобы работать и под cmd.exe, и под sh.
ifeq ($(OS),Windows_NT)
  VENV_BIN := .venv/Scripts
  PYTHON ?= python
else
  VENV_BIN := .venv/bin
  PYTHON ?= python3
endif
PY := $(VENV_BIN)/python

.PHONY: venv install lint fmt test test-unit test-e2e dev reset

venv:
	$(PYTHON) -m venv .venv

install: venv
	$(PY) -m pip install --upgrade pip
	$(PY) -m pip install -e .[dev]

lint:
	$(PY) -m ruff check src tests
	$(PY) -m ruff format --check src tests
	$(PY) -m mypy
	$(VENV_BIN)/lint-imports

fmt:
	$(PY) -m ruff format src tests
	$(PY) -m ruff check --fix src tests

test:
	$(PY) -m pytest

test-unit:
	$(PY) -m pytest tests/unit

test-e2e:
	$(PY) -m pytest tests/e2e

dev:
	$(PY) ../scripts/dev.py run

reset:
	$(PY) ../scripts/dev.py reset
