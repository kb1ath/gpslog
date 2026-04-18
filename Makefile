PY ?= python3
VENV ?= .venv
PIP := $(VENV)/bin/pip
PYBIN := $(VENV)/bin/python

.PHONY: bootstrap install test lint typecheck clean run run-mcp

bootstrap:
	$(PY) -m venv --system-site-packages $(VENV)
	$(PIP) install --upgrade pip
	$(PIP) install -e '.[dev]'

install:
	$(PIP) install -e '.[dev]'

test:
	$(PYBIN) -m pytest

lint:
	$(PYBIN) -m ruff check .

typecheck:
	$(PYBIN) -m mypy gpslog

run:
	$(PYBIN) -m gpslog

run-mcp:
	$(PYBIN) -m gpslog.mcp

clean:
	rm -rf $(VENV) build dist *.egg-info .pytest_cache .mypy_cache .ruff_cache
	find . -type d -name __pycache__ -exec rm -rf {} +
