.PHONY: install dev-backend dev-web build-extension generate-fixture test

PYTHON ?= backend/.venv/bin/python
PYTEST ?= backend/.venv/bin/pytest
UVICORN ?= backend/.venv/bin/uvicorn

install:
	@echo "Setting up Python backend venv..."
	@if command -v uv >/dev/null 2>&1; then \
		uv venv backend/.venv --python 3.12 && uv pip install --python backend/.venv/bin/python -e "backend[dev]"; \
	else \
		python3 -m venv backend/.venv && backend/.venv/bin/pip install -e "backend[dev]"; \
	fi
	@echo "Installing web dependencies..."
	cd web && npm install
	@echo "Installing extension dependencies..."
	cd extension && npm install

generate-fixture:
	$(PYTHON) backend/scripts/generate_fixtures.py

test:
	$(PYTEST) -v backend/tests/
	npm --prefix extension test
	npm --prefix extension run typecheck
	npm --prefix extension run build
	npm --prefix web run build

dev-backend:
	PYTHONPATH=backend $(UVICORN) catan_review.api:app --reload --host 127.0.0.1 --port 8000

dev-web:
	npm --prefix web run dev -- --port 5173

build-extension:
	npm --prefix extension run build
