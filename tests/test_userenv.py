"""Tests for friendly folders / XDG consistency (review 1.0, B2)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from terminal_fd import userenv  # noqa: E402


def test_resolve_friendly_matches_locations(monkeypatch):
    custom = {"DESKTOP": "/tmp/custom-Desktop", "DOCUMENTS": "/tmp/custom-Documents"}
    monkeypatch.setattr(userenv, "_CACHE", None)
    monkeypatch.setattr(userenv, "_xdg", lambda name: custom.get(name))

    # Everything must agree with locations() (the B2 bug was that they didn't).
    assert userenv.resolve_friendly("desktop") == userenv.locations()["Desktop"]
    assert userenv.resolve_friendly("desktop") == "/tmp/custom-Desktop"
    assert userenv.resolve_friendly("my documents") == "/tmp/custom-Documents"
