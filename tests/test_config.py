"""Tests for configuration (review 1.0, B6, B8)."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from terminal_fd.config import (  # noqa: E402
    PROVIDERS,
    Config,
    load_config,
    resolve_openai,
    save_config,
)


def test_unknown_provider_does_not_fall_back_to_auto():
    # An unknown provider must NOT silently pick a different one (B8).
    assert resolve_openai(Config(provider="bogus", api_key="K")) is None


def test_max_steps_is_clamped_to_at_least_one():
    # E5: --max-steps 0 must not produce a confusing "stopped after 0 rounds".
    assert load_config(overrides={"max_steps": 0}).max_steps == 1


def test_github_preset_is_current():
    assert PROVIDERS["github"]["base_url"] == "https://models.github.ai/inference"
    assert PROVIDERS["github"]["model"] == "openai/gpt-4o-mini"


def test_config_round_trip_preserves_tricky_values():
    cfg = Config()
    cfg.api_key = 'sk-abc"quote\nnewline\\back'
    cfg.model = "some/model:free"
    path = save_config(cfg, os.path.join(tempfile.mkdtemp(), "config.toml"))
    assert oct(os.stat(path).st_mode & 0o777) == "0o600"
    reloaded = load_config(path)
    assert reloaded.api_key == cfg.api_key
    assert reloaded.model == cfg.model
