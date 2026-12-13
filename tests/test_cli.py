"""Tests for the CLI slash commands (review 1.0, B5 and friends)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from terminal_fd.cli import _handle_slash  # noqa: E402
from terminal_fd.config import Config, load_config  # noqa: E402
from terminal_fd.session import Session  # noqa: E402


class _UI:
    def __getattr__(self, name):
        return lambda *args, **kwargs: None


class _OnlineBackend:
    name = "openai"
    model = "old-online"
    provider = "groq"


class _OllamaBackend:
    name = "ollama"
    model = "old-local"


def _session(backend):
    return Session(Config(), backend, _UI(), lambda *args: "run")


def test_model_sets_only_the_online_field(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    session = _session(_OnlineBackend())
    _handle_slash("/model foo", session, _UI())
    assert session.cfg.model == "foo"
    assert session.cfg.ollama_model == "qwen2.5:3b"   # must be untouched (B5)
    assert session.backend.model == "foo"


def test_model_sets_only_the_local_field(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    session = _session(_OllamaBackend())
    _handle_slash("/model bar", session, _UI())
    assert session.cfg.ollama_model == "bar"
    assert session.cfg.model == ""                    # must be untouched (B5)
    assert session.backend.model == "bar"


def test_model_choice_persists(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    session = _session(_OnlineBackend())
    _handle_slash("/model keepme", session, _UI())
    saved = os.path.join(str(tmp_path), ".config", "terminal_fd", "config.toml")
    assert load_config(saved).model == "keepme"


def test_save_writes_a_private_file(tmp_path, monkeypatch):
    import glob

    monkeypatch.setenv("HOME", str(tmp_path))
    session = _session(_OnlineBackend())
    session.history.append({"request": "hi", "commands": [], "reply": "hello"})
    _handle_slash("/save", session, _UI())
    files = glob.glob(os.path.join(str(tmp_path), "Terminal_FD-chat-*.txt"))
    assert files, "no chat log was written"
    assert oct(os.stat(files[0]).st_mode & 0o777) == "0o600"   # E4


def test_one_off_without_a_backend_exits_nonzero(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    for key in ("GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY",
                "OPENAI_API_KEY", "TERMINAL_FD_API_KEY", "AISH_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:59999")  # nothing listens
    from terminal_fd import cli
    assert cli.main(["hello there"]) != 0   # E6

