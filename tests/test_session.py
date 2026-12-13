"""Tests for the session loop.

Covers review 1.0: T1.1 (blocked tier), B3 (skip stops the plan),
B4 (no crash on non-BackendError), B7 (dry-run finishes), B8 (parse/format).

Run under pytest:  python -m pytest tests/test_session.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from terminal_fd.config import Config  # noqa: E402
from terminal_fd.executor import RunResult  # noqa: E402
from terminal_fd.session import Session, format_results, parse_plan  # noqa: E402


class _UI:
    """A UI that silently swallows every call."""

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


class _Backend:
    """Returns one plan (the given commands), then a plain 'done'."""

    name = "fake"
    note = None

    def __init__(self, commands):
        self._commands = commands
        self.calls = 0

    def chat(self, messages):
        self.calls += 1
        if self.calls == 1:
            return json.dumps({
                "reply": "",
                "commands": [{"command": c, "explanation": ""} for c in self._commands],
                "done": True,
            })
        return json.dumps({"reply": "done", "commands": [], "done": True})


class _LoopBackend:
    """Always proposes the same command (to exercise dry-run / max-steps)."""

    name = "fake"
    note = None

    def __init__(self):
        self.calls = 0

    def chat(self, messages):
        self.calls += 1
        return json.dumps({"reply": "step", "commands": [
            {"command": f"echo step{self.calls}", "explanation": "e"}], "done": False})


class _BoomBackend:
    name = "boom"
    note = None

    def chat(self, messages):
        raise ValueError("not a BackendError")


class _RecordingExecutor:
    """Stands in for the real executor; records what it was asked to run."""

    def __init__(self):
        self.ran = []
        self.cwd = "/tmp"

    def run(self, command):
        self.ran.append(command)
        return RunResult(command=command, exit_code=0, stdout="")


def _run(commands, confirm=None, **cfgkw):
    cfg = Config(max_steps=4, **cfgkw)
    session = Session(cfg, _Backend(commands), _UI(),
                      confirm or (lambda risk, cmd, reasons: "run"))
    recorder = _RecordingExecutor()
    session.executor = recorder
    session.handle("please do this")
    return recorder.ran


# --- T1.1: blocked tier -----------------------------------------------------

def test_blocked_never_runs_even_with_yolo():
    assert _run(["rm -rf /", "echo hi"], approve_all=True) == []


def test_blocked_never_runs_when_confirm_would_approve():
    assert _run(["dd if=/dev/zero of=/dev/sda"]) == []


def test_merely_dangerous_still_runs_when_confirmed():
    assert _run(["rm -rf ./build"]) == ["rm -rf ./build"]


def test_allow_blocked_override_reaches_the_executor():
    assert _run(["rm -rf /"], allow_blocked=True, approve_all=True) == ["rm -rf /"]


# --- B3: skipping stops the rest of the plan --------------------------------

def test_skipping_first_command_stops_the_plan():
    asked = []

    def confirm(risk, command, reasons):
        asked.append(command)
        return "skip" if command == "echo ONE" else "run"

    ran = _run(["echo ONE", "echo TWO"], confirm=confirm)
    assert ran == []                 # nothing ran
    assert asked == ["echo ONE"]     # the second command was never even asked about


# --- B7: dry-run finishes in one pass ---------------------------------------

def test_dry_run_runs_a_single_pass():
    cfg = Config(dry_run=True, max_steps=5)
    backend = _LoopBackend()
    session = Session(cfg, backend, _UI(), lambda r, c, rs: "run")
    recorder = _RecordingExecutor()
    session.executor = recorder
    session.handle("do it")
    assert recorder.ran == []     # practice run: nothing executed
    assert backend.calls == 1     # one planning pass, not max_steps


# --- B4: non-BackendError must not crash ------------------------------------

def test_non_backend_error_returns_cleanly():
    session = Session(Config(), _BoomBackend(), _UI(), lambda r, c, rs: "run")
    session.executor = _RecordingExecutor()
    session.handle("hi")                 # must not raise
    assert session.conversation == []    # no dangling messages left behind


# --- B8: parse_plan / format_results ----------------------------------------

def test_parse_plan_null_explanation_is_empty():
    plan = parse_plan(
        '{"reply":"x","commands":[{"command":"ls","explanation":null}],"done":true}')
    assert plan["commands"][0]["explanation"] == ""


def test_format_results_separates_stderr_and_error():
    text = format_results(
        [RunResult(command="x", exit_code=1, stdout="o", stderr="E", error="ERR")])
    assert "stderr:\nE" in text
    assert "error:\nERR" in text


# --- E1: recent/history are capped ------------------------------------------

def test_recent_and_history_are_capped(monkeypatch):
    import terminal_fd.session as sess_mod

    monkeypatch.setattr(sess_mod, "MAX_RECENT", 3)
    monkeypatch.setattr(sess_mod, "MAX_HISTORY", 5)

    class _Plain(_Backend):
        def chat(self, messages):
            return json.dumps({"reply": "ok", "commands": [], "done": True})

    session = Session(Config(max_steps=2), _Plain([]), _UI(), lambda *a: "run")
    session.executor = _RecordingExecutor()
    for i in range(10):
        session.handle(f"q{i}")
    assert len(session.recent) == 3
    assert len(session.history) == 5


# --- E2: a failed request leaves nothing behind -----------------------------

def test_backend_error_does_not_keep_failed_text():
    session = Session(Config(), _BoomBackend(), _UI(), lambda *a: "run")
    session.executor = _RecordingExecutor()
    session.handle("this should not stick")
    assert session.recent == []
    assert session.conversation == []


# --- self-heal: remember the model we auto-switched to ----------------------

def test_auto_switched_model_is_remembered(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))

    class _Switching:
        name = "fake"
        note = None

        def __init__(self):
            self.model = "old-model"
            self._switched = False

        def chat(self, messages):
            if not self._switched:
                self._switched = True
                self.model = "new-model"
                self.note = "(switched)"
                return json.dumps({"reply": "", "commands": [
                    {"command": "echo hi", "explanation": ""}], "done": True})
            return json.dumps({"reply": "done", "commands": [], "done": True})

    cfg = Config()
    session = Session(cfg, _Switching(), _UI(), lambda *a: "run")
    session.executor = _RecordingExecutor()
    session.handle("do it")

    from terminal_fd.config import load_config
    saved = load_config(os.path.join(str(tmp_path), ".config", "terminal_fd", "config.toml"))
    assert cfg.model == "new-model"
    assert saved.model == "new-model"


