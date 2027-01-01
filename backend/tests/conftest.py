"""Shared pytest configuration for HexReview backend tests."""

from __future__ import annotations

import os
import pytest


@pytest.fixture(autouse=True)
def _default_test_playout_scale(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep unit/integration tests fast in CI while still exercising the native C++20 engine.

    Individual engine quality tests override HEXREVIEW_PLAYOUT_SCALE higher where needed,
    and external callers can pass HEXREVIEW_PLAYOUT_SCALE=1.0 explicitly.
    """
    if "HEXREVIEW_PLAYOUT_SCALE" not in os.environ:
        monkeypatch.setenv("HEXREVIEW_PLAYOUT_SCALE", "0.12")
