.PHONY: install fresh-install reset-db start stop dev-backend dev-web build-extension generate-fixture test

PYTHON ?= backend/.venv/bin/python
PYTEST ?= backend/.venv/bin/pytest
UVICORN ?= backend/.venv/bin/uvicorn

install:
	@echo "Setting up Python backend venv..."
	@if command -v uv >/dev/null 2>&1; then \
		uv venv --clear backend/.venv --python 3.12 && uv pip install --python backend/.venv/bin/python -e "backend[dev]"; \
	else \
		python3 -m venv --clear backend/.venv && backend/.venv/bin/pip install -e "backend[dev]"; \
	fi
	@echo "Installing web dependencies..."
	npm --prefix web install
	@echo "Installing extension dependencies..."
	npm --prefix extension install

fresh-install:
	@echo "Removing previous virtualenvs, node_modules, build artifacts, and local database..."
	rm -rf backend/.venv backend/*.egg-info web/node_modules web/dist extension/node_modules extension/dist data
	$(MAKE) install

reset-db:
	@echo "Clearing local SQLite database (data/catan_review.db)..."
	rm -f data/catan_review.db data/catan_review.db-wal data/catan_review.db-shm
	rm -rf data/matches
	@echo "Database reset. Restart or refresh CatanReview for a clean slate."

start:
	@echo "Starting CatanReview backend (http://127.0.0.1:8000) and web UI (http://localhost:5173)..."
	@echo "Press Ctrl+C to stop both processes."
	@bash -c '\
		set -e; \
		PYTHONPATH=backend $(UVICORN) catan_review.api:app --reload --host 127.0.0.1 --port 8000 & \
		BACKEND_PID=$$!; \
		npm --prefix web run dev -- --port 5173 & \
		WEB_PID=$$!; \
		cleanup() { \
			echo ""; \
			echo "Stopping CatanReview..."; \
			kill $$BACKEND_PID $$WEB_PID 2>/dev/null || true; \
			wait $$BACKEND_PID $$WEB_PID 2>/dev/null || true; \
		}; \
		trap cleanup INT TERM EXIT; \
		wait $$BACKEND_PID $$WEB_PID \
	'

stop:
	@echo "Stopping CatanReview servers on ports 8000 and 5173..."
	@if command -v lsof >/dev/null 2>&1; then \
		PIDS=$$(lsof -ti :8000,:5173 2>/dev/null || true); \
		if [ -n "$$PIDS" ]; then kill $$PIDS 2>/dev/null || true; fi; \
	fi
	@pkill -f "[u]vicorn catan_review.api:app" 2>/dev/null || true
	@pkill -f "[v]ite.*5173" 2>/dev/null || true
	@echo "Done."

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
