"""Configuration loading for Terminal_FD.

Precedence (lowest to highest):
    built-in defaults  <  config file  <  environment  <  CLI flags
"""
from __future__ import annotations

import json
import os
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

APP = "terminal_fd"
LEGACY_APP = "aish"  # configs written before the rename are still picked up

# Known OpenAI-compatible providers. Most have a usable free tier.
# "auto" prefers the first provider below for which a key can be found.
PROVIDERS = {
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-3.8-flash",
        "key_env": ("GEMINI_API_KEY", "GOOGLE_API_KEY", "TERMINAL_FD_API_KEY", "AISH_API_KEY"),
        "note": "generous free tier",
    },
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "model": "openai/gpt-oss-120b",
        "key_env": ("GROQ_API_KEY", "TERMINAL_FD_API_KEY", "AISH_API_KEY"),
        "note": "fast free tier",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "model": "google/gemma-4-31b-it:free",
        "key_env": ("OPENROUTER_API_KEY", "TERMINAL_FD_API_KEY", "AISH_API_KEY"),
        "note": "rotating ':free' models",
    },
    "github": {
        "base_url": "https://models.github.ai/inference",
        "model": "openai/gpt-4o-mini",
        "key_env": ("GITHUB_TOKEN", "TERMINAL_FD_API_KEY", "AISH_API_KEY"),
        "note": "free with a GitHub account",
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "key_env": ("OPENAI_API_KEY", "TERMINAL_FD_API_KEY", "AISH_API_KEY"),
        "note": "paid",
    },
}
AUTO_PROVIDER_ORDER = ("groq", "gemini", "openrouter", "github", "openai")


@dataclass
class Config:
    # backend: "auto" (hosted provider then ollama), "ollama", or "openai"
    backend: str = "auto"
    provider: str = "auto"
    # explicit overrides (empty = use provider/model presets)
    model: str = ""
    base_url: str = ""
    api_key: str = ""
    ollama_host: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:3b"
    # behaviour
    auto_safe: bool = True
    max_steps: int = 8
    timeout: int = 120
    color: bool = True
    verbose: bool = False  # show raw command output (off = friendlier)
    # runtime-only (set from CLI flags)
    approve_caution: bool = False
    approve_all: bool = False
    dry_run: bool = False
    demo: bool = False
    no_browser: bool = False
    allow_blocked: bool = False  # explicit, off-by-default override for "blocked" commands


def _candidate_paths(explicit: str | None) -> list[Path]:
    paths: list[Path] = []
    if explicit:
        paths.append(Path(explicit).expanduser())
    for name in ("TERMINAL_FD_CONFIG", "AISH_CONFIG"):
        env_path = os.environ.get(name)
        if env_path:
            paths.append(Path(env_path).expanduser())
    paths += [
        Path.home() / ".config" / APP / "config.toml",
        Path.home() / f".{APP}.toml",
        Path.cwd() / f"{APP}.toml",
        # legacy locations from before the rename
        Path.home() / ".config" / LEGACY_APP / "config.toml",
        Path.home() / f".{LEGACY_APP}.toml",
    ]
    return paths


def load_config(config_path: str | None = None, overrides: dict | None = None) -> Config:
    cfg = Config()

    # --- config file ---
    for path in _candidate_paths(config_path):
        if path.is_file():
            try:
                with path.open("rb") as fh:
                    data = tomllib.load(fh)
            except (OSError, tomllib.TOMLDecodeError) as exc:
                raise SystemExit(f"Terminal_FD: could not read config {path}: {exc}")
            known = {f.name for f in fields(Config)}
            for key, value in data.items():
                if key in known:
                    setattr(cfg, key, value)
            cfg._loaded_from = str(path)  # type: ignore[attr-defined]
            break

    # --- environment (new names first, old AISH_* still accepted) ---
    env_map = {
        "backend": ("TERMINAL_FD_BACKEND", "AISH_BACKEND"),
        "provider": ("TERMINAL_FD_PROVIDER", "AISH_PROVIDER"),
        "model": ("TERMINAL_FD_MODEL", "AISH_MODEL"),
        "base_url": ("TERMINAL_FD_BASE_URL", "AISH_BASE_URL"),
        "api_key": ("TERMINAL_FD_API_KEY", "AISH_API_KEY"),
        "ollama_host": ("OLLAMA_HOST",),
        "ollama_model": ("TERMINAL_FD_OLLAMA_MODEL", "AISH_OLLAMA_MODEL"),
        "timeout": ("TERMINAL_FD_TIMEOUT", "AISH_TIMEOUT"),
        "max_steps": ("TERMINAL_FD_MAX_STEPS", "AISH_MAX_STEPS"),
    }
    for attr, names in env_map.items():
        value = _first_env(names)
        if not value:
            continue
        if attr in ("timeout", "max_steps"):
            try:
                value = int(value)
            except ValueError:
                continue
        setattr(cfg, attr, value)

    # --- CLI overrides ---
    for key, value in (overrides or {}).items():
        if value is not None:
            setattr(cfg, key, value)

    # normalise the Ollama URL (people often set OLLAMA_HOST without a scheme)
    if cfg.ollama_host and not cfg.ollama_host.startswith(("http://", "https://")):
        cfg.ollama_host = "http://" + cfg.ollama_host

    # E5: max_steps of 0 (or less) would stop before doing anything; keep >= 1.
    if cfg.max_steps < 1:
        cfg.max_steps = 1

    return cfg


def resolve_openai(cfg: Config) -> tuple[str, str, str, str] | None:
    """Return (provider, base_url, model, api_key) or None if no key found."""
    # An unknown provider name must NOT silently fall back to the auto order.
    if cfg.provider not in ("", "auto") and cfg.provider not in PROVIDERS and not cfg.base_url:
        return None
    if cfg.provider not in ("", "auto") and cfg.provider in PROVIDERS:
        preset = PROVIDERS[cfg.provider]
        key = cfg.api_key or _first_env(preset["key_env"])
        if key:
            return (
                cfg.provider,
                cfg.base_url or preset["base_url"],
                cfg.model or preset["model"],
                key,
            )
    # explicit custom endpoint
    if cfg.base_url:
        key = cfg.api_key or _first_env(("TERMINAL_FD_API_KEY", "AISH_API_KEY", "OPENAI_API_KEY"))
        if key:
            return ("custom", cfg.base_url, cfg.model or "gpt-4o-mini", key)
    # auto: first provider with a key
    for name in AUTO_PROVIDER_ORDER:
        preset = PROVIDERS[name]
        key = cfg.api_key or _first_env(preset["key_env"])
        if key:
            return (name, cfg.base_url or preset["base_url"], cfg.model or preset["model"], key)
    return None


def _first_env(names: tuple[str, ...]) -> str:
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    return ""


# Keys that are written back to the config file by save_config().
PERSIST_KEYS = (
    "backend", "provider", "model", "base_url", "api_key",
    "ollama_host", "ollama_model", "auto_safe", "max_steps",
    "timeout", "color", "verbose",
)


def _toml_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return json.dumps(str(value))  # a valid TOML basic string


def save_config(cfg: Config, path: str | Path | None = None) -> Path:
    """Write the chosen settings to a config file (private permissions)."""
    if path is None:
        path = Path.home() / ".config" / APP / "config.toml"
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for key in PERSIST_KEYS:
        lines.append(f"{key} = {_toml_value(getattr(cfg, key))}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)  # the file may contain an API key
    except OSError:
        pass
    return path
