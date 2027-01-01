#!/usr/bin/env python3
"""Verify that backend, web, and extension versions stay in lockstep."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read_regex(rel_path: str, pattern: str) -> str:
    text = (ROOT / rel_path).read_text(encoding="utf-8")
    match = re.search(pattern, text, re.MULTILINE)
    if not match:
        raise ValueError(f"Could not locate version in {rel_path}")
    return match.group(1)


def _read_json(rel_path: str) -> str:
    data = json.loads((ROOT / rel_path).read_text(encoding="utf-8"))
    ver = data.get("version")
    if not isinstance(ver, str) or not ver:
        raise ValueError(f"Missing version field in {rel_path}")
    return ver


def main() -> int:
    versions = {
        "backend/pyproject.toml": _read_regex("backend/pyproject.toml", r'^version\s*=\s*"([^"]+)"'),
        "backend/catan_review/__init__.py": _read_regex(
            "backend/catan_review/__init__.py", r'^__version__\s*=\s*"([^"]+)"'
        ),
        "backend/catan_review/api.py": _read_regex(
            "backend/catan_review/api.py", r'^\s*version\s*=\s*"([^"]+)"'
        ),
        "web/package.json": _read_json("web/package.json"),
        "extension/package.json": _read_json("extension/package.json"),
        "extension/manifest.json": _read_json("extension/manifest.json"),
        "extension/src/ws_hook_core.ts": _read_regex(
            "extension/src/ws_hook_core.ts", r'^export const HOOK_VERSION\s*=\s*"([^"]+)"'
        ),
    }

    unique = set(versions.values())
    for rel, ver in versions.items():
        print(f"  {rel}: {ver}")

    if len(unique) != 1:
        print(f"\nERROR: Version mismatch detected: {sorted(unique)}", file=sys.stderr)
        return 1

    print(f"\nOK: All {len(versions)} files match version {next(iter(unique))}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
