.PHONY: install fresh-install build-engine reset-db start stop dev-backend dev-web build-extension package-extension generate-fixture lint check-versions test

PYTHON ?= backend/.venv/bin/python
PYTEST ?= $(PYTHON) -m pytest
UVICORN ?= $(PYTHON) -m uvicorn

build-engine:
	@echo "Compiling native C++20 Catan analysis engine..."
	$(PYTHON) backend/scripts/build_engine.py

install:
	@echo "Setting up Python backend venv..."
	@if command -v uv >/dev/null 2>&1; then \
		if [ -n "$$UV_PYTHON" ]; then \
			uv venv --clear backend/.venv --python "$$UV_PYTHON"; \
		else \
			uv venv --clear backend/.venv; \
		fi && uv pip install --python backend/.venv/bin/python -e "backend[dev]"; \
	else \
		python3 -m venv --clear backend/.venv && backend/.venv/bin/pip install -e "backend[dev]"; \
	fi
	$(MAKE) build-engine
	@echo "Installing web dependencies..."
	npm --prefix web install
	@echo "Installing extension dependencies and building extension/dist/..."
	npm --prefix extension install
	npm --prefix extension run build

fresh-install:
	@echo "Removing previous virtualenvs, node_modules, build artifacts, and local database..."
	rm -rf backend/.venv backend/*.egg-info backend/catan_review/_cae_engine.* web/node_modules web/dist extension/node_modules extension/dist data dist
	$(MAKE) install

reset-db:
	@echo "Clearing local SQLite database (data/catan_review.db)..."
	rm -f data/catan_review.db data/catan_review.db-wal data/catan_review.db-shm
	rm -rf data/matches
	@echo "Database reset. Restart or refresh HexReview for a clean slate."

start:
	@echo "Starting HexReview backend (http://127.0.0.1:8000) and web UI (http://localhost:5173)..."
	@echo "Press Ctrl+C to stop both processes."
	@bash -c '\
		set -e; \
		PYTHONPATH=backend $(UVICORN) catan_review.api:app --reload --host 127.0.0.1 --port 8000 & \
		BACKEND_PID=$$!; \
		npm --prefix web run dev -- --port 5173 & \
		WEB_PID=$$!; \
		cleanup() { \
			echo ""; \
			echo "Stopping HexReview..."; \
			kill $$BACKEND_PID $$WEB_PID 2>/dev/null || true; \
			wait $$BACKEND_PID $$WEB_PID 2>/dev/null || true; \
		}; \
		trap cleanup INT TERM EXIT; \
		wait $$BACKEND_PID $$WEB_PID \
	'

stop:
	@echo "Stopping HexReview servers on ports 8000 and 5173..."
	@if command -v lsof >/dev/null 2>&1; then \
		PIDS=$$(lsof -ti :8000,:5173 2>/dev/null || true); \
		if [ -n "$$PIDS" ]; then kill $$PIDS 2>/dev/null || true; fi; \
	fi
	@pkill -f "[u]vicorn catan_review.api:app" 2>/dev/null || true
	@pkill -f "[v]ite.*5173" 2>/dev/null || true
	@echo "Done."

generate-fixture:
	$(PYTHON) backend/scripts/generate_fixtures.py

lint:
	npm --prefix web run lint

check-versions:
	python3 scripts/check_versions.py

package-extension: build-extension
	@python3 -c 'import json, pathlib, zipfile; \
		ver = json.loads(pathlib.Path("extension/manifest.json").read_text())["version"]; \
		out_dir = pathlib.Path("dist"); out_dir.mkdir(exist_ok=True); \
		out = out_dir / f"hexreview-extension-v{ver}.zip"; \
		src = pathlib.Path("extension/dist"); \
		zf = zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED); \
		[zf.write(f, f.relative_to(src)) for f in sorted(src.rglob("*")) if f.is_file()]; \
		zf.close(); \
		print(f"Packaged {out} ({out.stat().st_size} bytes)")'

test:
	python3 scripts/check_versions.py
	$(PYTEST) -v backend/tests/
	npm --prefix extension test
	npm --prefix extension run typecheck
	npm --prefix extension run build
	npm --prefix web run lint
	npm --prefix web run build

dev-backend:
	PYTHONPATH=backend $(UVICORN) catan_review.api:app --reload --host 127.0.0.1 --port 8000

dev-web:
	npm --prefix web run dev -- --port 5173

build-extension:
	npm --prefix extension run build
