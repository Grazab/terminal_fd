"""One-time, plain-English setup: choose which 'brain' Terminal_FD should use.

Designed to be as close to automatic as possible for a non-technical user:
we can open the sign-in page, pull the key off the clipboard, and check that
it actually works before saving it. Groq is the default choice.
"""
from __future__ import annotations

import shutil
import subprocess
import webbrowser

from .config import PROVIDERS, Config, save_config
from .providers import check_api_key, ollama_models, ollama_reachable

KEY_URLS = {
    "gemini": "https://aistudio.google.com/app/apikey",
    "groq": "https://console.groq.com/keys",
    "openrouter": "https://openrouter.ai/keys",
    "github": "https://github.com/settings/tokens",
    "openai": "https://platform.openai.com/api-keys",
}

LABELS = {
    "gemini": "Google Gemini (free, smart)",
    "groq": "Groq (free, very fast)",
    "openrouter": "OpenRouter (free models)",
    "github": "GitHub Models (free)",
    "openai": "OpenAI (paid)",
}

# Keys usually start with these; used only as a hint when reading the clipboard.
KEY_PREFIXES = {
    "groq": ("gsk_",),
    "gemini": ("AIza",),
    "openrouter": ("sk-or-",),
    "openai": ("sk-",),
}

DEFAULT_PROVIDER = "groq"


def _ask(prompt: str) -> str:
    try:
        return input(prompt)
    except (EOFError, KeyboardInterrupt):
        return ""


# Ways to read the clipboard, tried in order (Wayland, X11, KDE, macOS).
_CLIPBOARD_COMMANDS = (
    ["wl-paste", "--type", "text", "--no-newline"],
    ["wl-paste", "--no-newline"],
    ["xclip", "-selection", "clipboard", "-o"],
    ["xsel", "--clipboard", "--output"],
    ["kdialog", "--getclipboard"],
    ["qdbus6", "org.kde.klipper", "/klipper", "getClipboardContents"],
    ["qdbus", "org.kde.klipper", "/klipper", "getClipboardContents"],
    ["pbpaste"],
)


def _clipboard_available() -> bool:
    """True if any known clipboard tool is installed."""
    return bool(clipboard_tool())


def clipboard_tool() -> str:
    """Name of the first available clipboard tool, or "" if none."""
    for command in _CLIPBOARD_COMMANDS:
        if shutil.which(command[0]):
            return command[0]
    return ""


def _read_clipboard() -> str:
    """Best-effort read of the system clipboard (Wayland, X11, KDE, macOS)."""
    for command in _CLIPBOARD_COMMANDS:
        if not shutil.which(command[0]):
            continue
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=3)
        except (OSError, subprocess.SubprocessError):
            continue
        if result.returncode == 0 and result.stdout.strip():
            # Strip NULs / stray control chars some non-text items carry.
            text = result.stdout.replace("\x00", "").strip()
            if text:
                return text
    return ""


def _looks_like_key(text: str) -> bool:
    text = text.strip()
    return len(text) >= 20 and not any(ch.isspace() for ch in text)


def _mask(key: str) -> str:
    if len(key) <= 12:
        return "*" * len(key)
    return f"{key[:6]}...{key[-4:]}"


def _switch_hint(ui) -> None:
    ui.line("")
    ui.line(ui.dim("You can change which brain Terminal_FD uses at any time, just by asking:"))
    ui.line(ui.dim('   "use the local model"   "switch to Gemini"   "switch to OpenRouter"'))


def run_setup(cfg: Config, ui, first_time: bool = False) -> bool:
    """Show the menu and configure a backend. Returns True if configured."""
    ui.line("")
    ui.line(ui.bold("Let's choose how Terminal_FD should think."))
    ui.line(ui.dim("You only do this once. Later you can just say "
                   "\"use the local model\" or \"switch to Gemini\"."))
    ui.line("")
    ui.line("  1) Groq              - free, very fast, works right away   (recommended)")
    ui.line("  2) On this computer  - free, private, works offline       (needs Ollama; slower on old laptops)")
    ui.line("  3) Google Gemini     - free, smart                        (needs a free key)")
    ui.line("  4) OpenRouter        - many free models                   (needs a free key)")
    ui.line("  5) Decide later")
    ui.line("")
    choice = _ask("Type a number 1-5, or just press Enter for Groq: ").strip()

    if choice in ("", "1"):
        return setup_online(cfg, ui, "groq")
    if choice == "2":
        return setup_local(cfg, ui)
    if choice == "3":
        return setup_online(cfg, ui, "gemini")
    if choice == "4":
        return setup_online(cfg, ui, "openrouter")
    ui.info("No problem. Whenever you're ready, just say \"use Groq\" "
            "or \"use the local model\".")
    _switch_hint(ui)
    return False


def setup_local(cfg: Config, ui) -> bool:
    if not shutil.which("ollama"):
        ui.warn("I couldn't find Ollama on this computer.")
        ui.line("Ollama is a free program that lets Terminal_FD think using this computer,")
        ui.line("without sending anything online.")
        ui.line("Get it from https://ollama.com/download, install it, then say "
                "\"use the local model\" again.")
        ui.line("Or pick an online brain instead - just say \"use Groq\".")
        return False

    if not ollama_reachable(cfg.ollama_host):
        ui.warn("Ollama is installed but isn't switched on.")
        ui.line("Open the Ollama app (or run 'ollama serve' in another window),")
        ui.line("then say \"use the local model\" again.")
        return False

    model = cfg.ollama_model or "qwen2.5:3b"
    installed = ollama_models(cfg.ollama_host)
    have = any(m == model or m.split(":")[0] == model.split(":")[0] for m in installed)
    if not have:
        ui.line(f"The '{model}' brain isn't downloaded on this computer yet.")
        answer = _ask("Download it now? It's about 2 GB and takes a few minutes. (y/N): ").strip().lower()
        if answer in ("y", "yes"):
            ui.info("Downloading now, please wait...")
            try:
                subprocess.run(["ollama", "pull", model], check=False)
            except OSError as exc:
                ui.error(f"Couldn't download it: {exc}")
                return False
        else:
            ui.info("Okay, skipping for now. You can say \"use the local model\" later.")
            return False

    cfg.backend = "ollama"
    cfg.provider = ""
    cfg.ollama_model = model
    path = save_config(cfg)
    ui.ok(f"Great - Terminal_FD will think using this computer ({model}).")
    ui.info(f"(Saved to {path})")
    _switch_hint(ui)
    return True


def setup_online(cfg: Config, ui, provider: str) -> bool:
    if provider not in PROVIDERS:
        return False
    label = LABELS.get(provider, provider)
    url = KEY_URLS.get(provider, "")

    ui.line("")
    ui.line(f"To use {label}, you need a free key. It takes about a minute.")
    if url:
        ui.line("Here is the page to get one:")
        ui.line(f"   {url}")
        if getattr(cfg, "no_browser", False):
            ui.line("Open that link in your browser when you're ready.")
        else:
            ui.line("I'll try to open it in your browser now.")
            opened = False
            try:
                opened = webbrowser.open(url)
            except Exception:
                opened = False
            if not opened:
                ui.info("(If nothing opened, just copy that link into your browser.)")
        ui.line("Sign in, create an API key, and copy it.")

    key = _grab_key(ui, provider)
    if not key:
        ui.info("I didn't get a key, so I'll skip this for now. "
                "You can just say \"set up\" whenever you're ready.")
        return False

    ui.info("Checking your key...")
    ok, reason = check_api_key(PROVIDERS[provider]["base_url"], key)
    while not ok:
        ui.warn(f"That key didn't work. {reason}")
        again = _ask("Paste it again, or press Enter to skip: ").strip()
        if not again:
            ui.info("Okay, skipping for now. Say \"set up\" to try again.")
            return False
        key = again
        ui.info("Checking your key...")
        ok, reason = check_api_key(PROVIDERS[provider]["base_url"], key)

    cfg.backend = "openai"
    cfg.provider = provider
    cfg.api_key = key
    path = save_config(cfg)
    ui.ok(f"It works! Terminal_FD will think using {label}.")
    ui.info(f"(Saved privately to {path})")
    _switch_hint(ui)
    return True


def _grab_key(ui, provider: str) -> str:
    """Get the key with as little typing as possible: clipboard first."""
    prefixes = KEY_PREFIXES.get(provider, ())

    if not _clipboard_available():
        ui.info("(Heads up: I can't read your clipboard on this computer, so please "
                "paste the key by hand. Installing 'wl-clipboard' (Wayland) or "
                "'xclip' (X11) would let me grab it automatically next time.)")

    clipboard = _read_clipboard()

    def clip_ok(value: str) -> bool:
        return _looks_like_key(value) and (
            not prefixes or value.startswith(prefixes)
        )

    if clip_ok(clipboard):
        answer = _ask(f"I found a key on your clipboard ({_mask(clipboard)}). "
                      "Use it? (Y/n): ").strip().lower()
        if answer in ("", "y", "yes"):
            return clipboard

    typed = _ask("Paste your key here (or copy it first and just press Enter): ").strip()
    if typed:
        return typed

    # They pressed Enter with nothing typed - try the clipboard one more time.
    if _looks_like_key(clipboard):
        ui.info(f"Using the key from your clipboard ({_mask(clipboard)}).")
        return clipboard
    return ""
