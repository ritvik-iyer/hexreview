# Security

HexReview runs on your own machine. The backend listens on `127.0.0.1:8000`, there are no accounts or telemetry, and your games are stored in a local SQLite file. If you set up a cloud LLM, requests go straight from your backend to that provider. API keys are sent in headers, never in URLs, and are stripped out of any error messages.

## Reporting a problem

If you find a security issue (a leaked API key, XSS in the coach's markdown, a way around CORS, the extension doing more than it should, that kind of thing), please don't open a public issue. Report it privately through **Security → Report a vulnerability** on this repo instead.

Include what you found, how to reproduce it, and which version you're on (`python3 scripts/check_versions.py` prints it). Expect a reply within a few days.

Only the latest version on `main` gets fixes.
