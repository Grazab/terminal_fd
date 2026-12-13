"""Tests for the terminal UI (review 1.0, E3)."""
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from terminal_fd.ui import UI  # noqa: E402


class _NoIsATty:
    """A stream like a log file: has write/flush but no isatty()."""

    def __init__(self):
        self.written = []

    def write(self, text):
        self.written.append(text)

    def flush(self):
        pass


def test_ui_survives_a_stream_without_isatty():
    ui = UI(color=True, stream=_NoIsATty())
    assert ui.color is False   # falls back to no colour instead of crashing
    ui.line("hello")           # must not raise
    ui.clear()                 # must not raise


def test_ui_with_plain_stringio_has_no_colour():
    ui = UI(color=False, stream=io.StringIO())
    assert ui.color is False
