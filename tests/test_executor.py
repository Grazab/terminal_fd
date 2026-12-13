"""Tests for the command executor (review 1.0, B1)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from terminal_fd.executor import Executor  # noqa: E402


def _executor() -> Executor:
    return Executor(cwd="/tmp", timeout=5)


def test_export_then_chain_runs_the_rest():
    # `export FOO=bar && echo $FOO` must actually run the echo (B1).
    assert _executor().run("export FOO=bar && echo $FOO").stdout.strip() == "bar"


def test_export_semicolon_chain():
    assert _executor().run("export A=1; echo $A").stdout.strip() == "1"


def test_export_multiple_assignments():
    ex = _executor()
    ex.run("export A=1 B=2")
    assert ex.extra_env == {"A": "1", "B": "2"}


def test_export_quoted_value_with_spaces():
    ex = _executor()
    ex.run('export GREETING="hello world"')
    assert ex.extra_env["GREETING"] == "hello world"


def test_plain_export_persists():
    ex = _executor()
    ex.run("export SOLO=1")
    assert ex.run("echo $SOLO").stdout.strip() == "1"
