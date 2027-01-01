# Security Policy

## Threat Model

HexReview is designed as a **local-first desktop tool**:
- The FastAPI backend binds to `127.0.0.1:8000` by default and has no user login, cookies, or cloud telemetry.
- All match history is stored locally in SQLite (`data/catan_review.db`) on your machine.
- When you configure an LLM provider (`LLM_API_KEY`), requests go directly from your local backend to the provider you selected (or to `http://localhost:11434` for Ollama). API keys are sent via HTTP headers (`x-goog-api-key` for Gemini, `x-api-key` for Anthropic, `Authorization: Bearer` for OpenAI-compatible APIs), never in URL query strings, and are redacted from logged/displayed errors.
- Player table chat collected from matches is wrapped as untrusted dialogue data (`<table_chat>`) before being passed to LLMs.
- The Chrome MV3 extension uses least-privilege permissions (`storage`, `unlimitedStorage`, `activeTab`), never touches `ws.send`, and restricts host access to `colonist.io` and `localhost:8000` / `127.0.0.1:8000`.

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities (especially anything involving API key leakage, XSS in Markdown rendering, CORS bypass, or extension privilege escalation).

Instead, report vulnerabilities privately through **GitHub Security Advisories** (**Security → Advisories → Report a vulnerability** on this repository). Please include:
- A clear description of the issue and potential impact.
- Minimal reproduction steps or a proof-of-concept.
- The version reported by `python3 scripts/check_versions.py`.

We aim to acknowledge reports within 72 hours and coordinate a fix before public disclosure.

## Supported Versions

Only the latest release on `main` receives security updates.
