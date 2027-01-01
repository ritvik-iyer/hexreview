## Summary
<!-- What changed and why? Keep it concise. -->

## Checklist
- [ ] **Fair-play:** No live in-game overlays, hints, automation, `ws.send` edits, or bypasses of the post-game lock.
- [ ] **Privacy:** No real player usernames, unredacted match logs, API keys, or local DB files committed.
- [ ] **Tests & lint:** `make test` passes locally (version lockstep, backend pytest, extension tests/typecheck/build, web `oxlint` + build).
- [ ] **Versioning (if releasing):** All 7 files checked by `scripts/check_versions.py` match and `CHANGELOG.md` is updated.
