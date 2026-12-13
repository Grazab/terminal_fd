"""LLM backends: local Ollama and any OpenAI-compatible HTTP API.

Uses only the standard library so the tool installs with no dependencies.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

from .config import PROVIDERS, Config, resolve_openai


class BackendError(RuntimeError):
    pass


# Cloudflare's "Browser Integrity Check" (error 1010) blocks Python's default
# urllib User-Agent. An honest, identifying agent clears it (curl, requests,
# and the official SDKs all work for the same reason).
_USER_AGENT = "Terminal_FD/0.1.0 (https://github.com/terminal-fd)"


def _base_headers() -> dict:
    return {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": _USER_AGENT,
    }


def _http_error_message(code: int, detail: str, url: str) -> str:
    """Turn an HTTP status into a plain-English hint for the user."""
    low = detail.lower()
    if code == 401:
        return ("The API key was rejected. Make sure you copied the whole key, "
                "or say \"set up\" to choose a model again.")
    if code == 403:
        if "1010" in low or "cloudflare" in low:
            return "The provider blocked the request. Please try again in a moment."
        return ("The provider refused the request (403). Your key may not have "
                "access, or this model may be restricted.")
    if code == 429:
        return "You've reached the free usage limit for now. Wait a minute, then try again."
    if 500 <= code < 600:
        return "The provider had a temporary problem. Please try again in a moment."
    if code == 404:
        return f"The provider couldn't find what was asked for (404) at {url}"
    return f"The provider returned an error (HTTP {code}) at {url}"


def _raise_http_error(code: int, detail: str, url: str) -> None:
    message = _http_error_message(code, detail, url)
    raise BackendError(f"{message} [{detail[:300]}]")


def _decode_json(raw: str) -> dict:
    """Parse JSON, turning any decode failure into a friendly BackendError."""
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise BackendError(
            "the provider sent a reply I couldn't read. Please try again."
        ) from exc


def _post_json(url: str, payload: dict, headers: dict | None, timeout: int) -> dict:
    body = json.dumps(payload).encode("utf-8")
    req_headers = _base_headers()
    req_headers.update(headers or {})
    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        _raise_http_error(exc.code, detail, url)
    except urllib.error.URLError as exc:
        raise BackendError(f"cannot reach {url}: {exc.reason}") from exc
    return _decode_json(raw)


def _get_json(url: str, headers: dict | None, timeout: int) -> dict:
    req_headers = _base_headers()
    req_headers.pop("Content-Type", None)  # not needed for GET
    req_headers.update(headers or {})
    req = urllib.request.Request(url, headers=req_headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
    return _decode_json(raw)


def check_api_key(base_url: str, api_key: str, timeout: int = 15) -> tuple[bool, str]:
    """Quickly verify an API key by asking the provider for its model list.

    Returns (ok, friendly_reason). A 401 means the key is wrong; anything the
    key can't reach is reported plainly.
    """
    url = base_url.rstrip("/") + "/models"
    try:
        _get_json(url, {"Authorization": f"Bearer {api_key}"}, timeout)
        return True, ""
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:200]
        return False, _http_error_message(exc.code, detail, base_url)
    except Exception:  # network hiccup, DNS, timeout, ...
        return False, ("I couldn't check that key right now - please check your "
                       "internet connection and try again.")


def ollama_reachable(host: str, timeout: float = 2.0) -> bool:
    try:
        _get_json(host.rstrip("/") + "/api/tags", None, int(timeout))
        return True
    except Exception:
        return False


def ollama_models(host: str, timeout: float = 4.0) -> list[str]:
    """Return the model names Ollama currently has downloaded."""
    try:
        data = _get_json(host.rstrip("/") + "/api/tags", None, int(timeout))
    except Exception:
        return []
    return [m.get("name", "") for m in data.get("models", []) if m.get("name")]


class OllamaBackend:
    name = "ollama"

    def __init__(self, host: str, model: str, timeout: int):
        self.host = host.rstrip("/")
        self.model = model
        self.timeout = timeout

    def chat(self, messages: list[dict]) -> str:
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.2},
        }
        data = _post_json(self.host + "/api/chat", payload, None, self.timeout)
        try:
            return data["message"]["content"]
        except (KeyError, TypeError) as exc:
            raise BackendError(f"unexpected Ollama response: {str(data)[:300]}") from exc


class OpenAICompatBackend:
    name = "openai"

    def __init__(self, provider: str, base_url: str, model: str, api_key: str, timeout: int):
        self.provider = provider
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self._models_cache: list[str] | None = None
        self.note: str | None = None  # friendly message when we auto-switch models

    def _headers(self) -> dict:
        headers = {"Authorization": f"Bearer {self.api_key}"}
        if self.provider == "openrouter":
            headers["HTTP-Referer"] = "https://github.com/terminal-fd"
            headers["X-Title"] = "Terminal_FD"
        return headers

    # -- model discovery -----------------------------------------------------
    @staticmethod
    def _is_model_error(exc: Exception) -> bool:
        text = str(exc).lower()
        if "model" not in text:
            return False
        markers = ("no longer available", "not found", "not supported",
                   "does not exist", "unknown model", "invalid model",
                   "unsupported model", "404", "400")
        return any(m in text for m in markers)

    def list_models(self) -> list[str]:
        """Public: the models this provider currently offers."""
        return self._list_models()

    def _list_models(self) -> list[str]:
        if self._models_cache is not None:
            return self._models_cache
        ids: list[str] = []
        try:
            data = _get_json(self.base_url + "/models", self._headers(), self.timeout)
        except Exception:
            # Don't cache a transient failure, or model auto-switch can never
            # recover within this process (review 1.0, B8).
            return []
        entries = data.get("data") or data.get("models") or []
        for entry in entries:
            if isinstance(entry, dict):
                mid = entry.get("id") or entry.get("name") or ""
            else:
                mid = str(entry)
            if mid.startswith("models/"):
                mid = mid[len("models/"):]
            if mid:
                ids.append(mid)
        self._models_cache = ids
        return ids

    def _pick_model(self, ids: list[str]) -> str | None:
        if not ids:
            return None
        blocked = ("embedding", "embed", "aqa", "imagen", "image", "tts",
                   "audio", "whisper", "moderation", "rerank", "guard")
        candidates = [i for i in ids if not any(b in i.lower() for b in blocked)]
        if not candidates:
            candidates = list(ids)

        if self.provider == "gemini":
            flash = [i for i in candidates if "flash" in i.lower()]
            if flash:
                candidates = flash
            else:
                pro = [i for i in candidates if "pro" in i.lower()]
                if pro:
                    candidates = pro
        elif self.provider == "openrouter":
            free = [i for i in candidates if ":free" in i]
            if free:
                candidates = free

        chatty = [i for i in candidates
                  if any(k in i.lower() for k in ("instruct", "chat", "instant", "flash", "pro"))]
        if chatty:
            candidates = chatty

        def version_key(model_id: str) -> tuple:
            best: tuple = ()
            for major, minor in re.findall(r"(\d+)(?:\.(\d+))?", model_id):
                candidate = (int(major), int(minor or 0))
                if candidate > best:
                    best = candidate
            return best

        candidates.sort(key=version_key, reverse=True)
        return candidates[0]

    def _switch_model(self, replacement: str) -> None:
        old = self.model
        self.model = replacement
        self.note = (f"(The model '{old}' is no longer offered by {self.provider}, "
                     f"so I automatically switched to '{replacement}'.)")

    # -- chat ----------------------------------------------------------------
    def chat(self, messages: list[dict]) -> str:
        try:
            return self._complete(messages)
        except BackendError as exc:
            if not self._is_model_error(exc):
                raise
            replacement = self._pick_model(self._list_models())
            if replacement and replacement != self.model:
                self._switch_model(replacement)
                return self._complete(messages)
            raise

    def _complete(self, messages: list[dict]) -> str:
        url = self.base_url + "/chat/completions"
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }
        try:
            data = _post_json(url, payload, self._headers(), self.timeout)
        except BackendError as exc:
            if "response_format" in str(exc).lower():
                # Some providers reject response_format; retry without it.
                payload.pop("response_format", None)
                data = _post_json(url, payload, self._headers(), self.timeout)
            else:
                raise  # chat() may handle a retired-model error
        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise BackendError(f"unexpected response: {str(data)[:300]}") from exc


class DemoBackend:
    """Offline canned backend for testing the loop without any API/network."""

    name = "demo"

    def chat(self, messages: list[dict]) -> str:
        last = messages[-1]["content"] if messages else ""
        lowered = last.lower()
        if lowered.startswith("results:") or "exit:" in lowered:
            return json.dumps(
                {
                    "reply": "Done. That's the result above.",
                    "commands": [],
                    "done": True,
                }
            )
        return json.dumps(
            {
                "reply": "Let me see what's in this folder.",
                "commands": [
                    {"command": "pwd", "explanation": "show the working directory"},
                    {"command": "ls -la", "explanation": "list all files"},
                ],
                "done": True,
            }
        )


def get_backend(cfg: Config):
    if cfg.demo:
        return DemoBackend()

    if cfg.provider not in ("", "auto") and cfg.provider not in PROVIDERS and not cfg.base_url:
        raise BackendError(
            f"unknown provider '{cfg.provider}'. Choose one of: "
            + ", ".join(sorted(PROVIDERS)) + "."
        )

    if cfg.backend == "ollama":
        if not ollama_reachable(cfg.ollama_host):
            raise BackendError(
                "Ollama isn't responding. Open the Ollama app "
                "(or run 'ollama serve'), then try again."
            )
        return OllamaBackend(cfg.ollama_host, cfg.ollama_model, cfg.timeout)

    if cfg.backend == "openai":
        creds = resolve_openai(cfg)
        if not creds:
            raise BackendError(
                "no API key found. Set GEMINI_API_KEY / GROQ_API_KEY / "
                "OPENROUTER_API_KEY / OPENAI_API_KEY (or TERMINAL_FD_API_KEY), "
                "or use a local model with --backend ollama."
            )
        provider, base_url, model, key = creds
        return OpenAICompatBackend(provider, base_url, model, key, cfg.timeout)

    # auto: prefer a hosted free provider (Groq first), fall back to local Ollama
    creds = resolve_openai(cfg)
    if creds:
        provider, base_url, model, key = creds
        return OpenAICompatBackend(provider, base_url, model, key, cfg.timeout)

    if ollama_reachable(cfg.ollama_host):
        return OllamaBackend(cfg.ollama_host, cfg.ollama_model, cfg.timeout)

    raise BackendError(
        "no backend available.\n"
        "  - Easiest: get a free key and run Terminal_FD again to paste it (I'll ask).\n"
        "  - Local: install Ollama (https://ollama.com) and run: ollama pull qwen2.5:3b\n"
        "  - Free cloud: set one of GROQ_API_KEY / GEMINI_API_KEY / OPENROUTER_API_KEY\n"
        "    (get a free key from the respective provider).\n"
        "  - Or pass --backend / --provider explicitly."
    )
