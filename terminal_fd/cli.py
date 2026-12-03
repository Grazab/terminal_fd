"""Interactive REPL and command-line entry point for Terminal_FD."""
from __future__ import annotations

import argparse
import sys

from . import __version__, safety, userenv
from .config import PROVIDERS, Config, load_config
from .providers import BackendError, get_backend
from .session import Session
from .setup import run_setup, setup_local, setup_online
from .ui import UI

HELP = """\
Just type what you want in normal words, for example:
  create a folder called Holiday Photos on my desktop
  how much free space do I have?
  find my biggest files
  switch to Gemini

You can also use these shortcuts:
  /setup           choose which "brain" Terminal_FD uses
  /cd <folder>     change folder (you can say "desktop" or "documents")
  /pwd             show which folder you are in
  /history         list what you have asked so far
  /verbose on|off  show or hide the technical output
  /reset           forget the conversation so far
  /help            show this text
  /exit            leave Terminal_FD
"""

# Words that suggest the user wants to change which model is used.
_CHANGE_WORDS = (
    "switch", "change", "choose", "pick", "select", "use", "set up", "setup",
    "connect", "login", "want", "different", "another", "prefer",
)
_MODEL_WORDS = ("model", "brain", "ai", "provider", "api key", "api")
_STRONG_PROVIDERS = {
    "gemini": ("gemini", "google"),
    "groq": ("groq",),
    "openrouter": ("openrouter", "open router"),
    "openai": ("openai", "chatgpt"),
    "github": ("github models",),
    "ollama": ("ollama",),
}
_WEAK_LOCAL = ("local", "offline", "on this computer", "on my computer",
               "this computer", "this laptop", "on the computer")


def detect_intent(text: str) -> str | None:
    """Return a provider name, "local", "wizard", or None for a normal request."""
    t = text.lower().strip()
    if not t:
        return None
    if t in ("setup", "set up", "setup wizard", "settings"):
        return "wizard"

    for name, words in _STRONG_PROVIDERS.items():
        if any(w in t for w in words):
            return "local" if name == "ollama" else name

    change = any(w in t for w in _CHANGE_WORDS)
    model_word = any(w in t for w in _MODEL_WORDS)
    if any(w in t for w in _WEAK_LOCAL) and change and model_word:
        return "local"
    if change and model_word:
        return "wizard"
    if change and any(w in t for w in ("online", "offline")):
        return "wizard"
    return None


def describe_backend(backend) -> str:
    if backend is None:
        return "nothing yet"
    name = getattr(backend, "name", "?")
    model = getattr(backend, "model", "?")
    if name == "ollama":
        return f"a brain on this computer ({model})"
    if name == "openai":
        provider = getattr(backend, "provider", "?")
        return f"an online brain ({provider}, {model})"
    if name == "demo":
        return "the offline demo brain"
    return name


def make_confirm(cfg: Config, ui: UI):
    def confirm(risk: str, command: str, reasons: list[str]) -> str:
        if cfg.approve_all:
            return "run"
        if risk == "safe" and cfg.auto_safe:
            return "run"
        if risk == "caution" and cfg.approve_caution:
            return "run"

        action = safety.friendly_action(command)

        try:
            ui.line("")
            if risk == "dangerous":
                ui.line("   " + ui.bold("Careful") + " - I'd like to " + ui.red(action)
                        + ", and it can't be undone. Are you sure?")
            else:
                ui.line("   I'd like to " + ui.yellow(action) + ". Is that okay?")
            answer = input(ui.dim("   y = yes, Enter = no: ")).strip().lower()
        except (EOFError, KeyboardInterrupt):
            ui.line("")
            return "abort"
        return "run" if answer in ("y", "yes") else "skip"

    return confirm


def _try_backend(cfg: Config):
    try:
        return get_backend(cfg)
    except BackendError:
        return None


def _reload_backend(session: Session, cfg: Config, ui: UI) -> None:
    try:
        session.backend = get_backend(cfg)
    except BackendError as exc:
        ui.error(str(exc))
        return
    ui.ok("Connected. I'll think using " + describe_backend(session.backend) + ".")


def _apply_intent(intent: str, cfg: Config, ui: UI) -> bool:
    if intent == "local":
        return setup_local(cfg, ui)
    if intent in PROVIDERS:
        return setup_online(cfg, ui, intent)
    return run_setup(cfg, ui)


def _dispatch(text: str, session: Session, cfg: Config, ui: UI) -> None:
    """Route a line: model-switching words first, otherwise send to the model."""
    intent = detect_intent(text)
    if intent:
        if _apply_intent(intent, cfg, ui):
            _reload_backend(session, cfg, ui)
        return
    session.handle(text)


def _handle_slash(command: str, session: Session, ui: UI) -> bool:
    """Return True to keep running, False to exit."""
    parts = command.strip().split(maxsplit=1)
    name = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if name in ("/exit", "/quit"):
        return False
    if name == "/help":
        ui.line(HELP)
    elif name == "/setup":
        if _apply_intent("wizard", session.cfg, ui):
            _reload_backend(session, session.cfg, ui)
    elif name == "/reset":
        session.reset()
        ui.info("Okay, I've forgotten our conversation so far.")
    elif name == "/cd":
        target = arg or "home"
        result = session.executor.run(f"cd {target}")
        if result.failed:
            ui.error(result.error)
        else:
            ui.info(f"You are now in: {session.executor.cwd}")
    elif name == "/pwd":
        ui.line(f"You are in: {session.executor.cwd}")
    elif name == "/history":
        if not session.history:
            ui.info("(nothing yet)")
        for i, rec in enumerate(session.history, 1):
            ui.line(f"  {i}. {rec['request']}")
    elif name == "/model":
        if arg:
            session.cfg.model = arg
            session.cfg.ollama_model = arg
            if hasattr(session.backend, "model"):
                session.backend.model = arg
            ui.info(f"model set to {arg}")
        else:
            ui.line(f"Currently thinking with {describe_backend(session.backend)}.")
    elif name == "/verbose":
        session.cfg.verbose = arg.lower() not in ("off", "0", "false", "no")
        ui.info(f"technical output: {'shown' if session.cfg.verbose else 'hidden'}")
    else:
        ui.error(f"I don't know '{name}'. Try /help.")
    return True


def build_session(cfg: Config) -> tuple[Session, UI]:
    ui = UI(color=cfg.color)
    backend = _try_backend(cfg)
    return Session(cfg, backend, ui, make_confirm(cfg, ui)), ui


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="Terminal_FD",
        description="Talk to your computer in plain English.",
    )
    parser.add_argument("request", nargs="*", help="a one-off request; omit for an interactive chat")
    parser.add_argument("--config", help="path to a settings file")
    parser.add_argument("--backend", choices=["auto", "ollama", "openai"], help="force a backend")
    parser.add_argument("--provider", choices=list(PROVIDERS), help="force an online provider")
    parser.add_argument("--model", help="model name override")
    parser.add_argument("--base-url", dest="base_url", help="custom OpenAI-compatible base URL")
    parser.add_argument("--yes", dest="approve_caution", action="store_true",
                        help="don't ask about 'caution' commands")
    parser.add_argument("--yolo", dest="approve_all", action="store_true",
                        help="don't ask about ANY command (careful!)")
    parser.add_argument("--dry-run", action="store_true", help="plan only; never actually run")
    parser.add_argument("--no-color", action="store_true", help="disable colour")
    parser.add_argument("--demo", action="store_true", help="offline canned brain (for testing)")
    parser.add_argument("--version", action="version", version=f"Terminal_FD {__version__}")
    args = parser.parse_args(argv)

    overrides = {
        "backend": args.backend,
        "provider": args.provider,
        "model": args.model or None,
        "base_url": args.base_url,
        "approve_caution": args.approve_caution,
        "approve_all": args.approve_all,
        "dry_run": args.dry_run,
        "color": False if args.no_color else None,
        "demo": args.demo,
    }
    cfg = load_config(args.config, overrides)

    # Make sure the everyday folders (Desktop, Documents, ...) exist so that
    # phrases like "on my desktop" always have somewhere to go.
    userenv.ensure_common_folders()

    session, ui = build_session(cfg)
    ui.banner()

    # First run (or nothing configured): walk the person through choosing a brain.
    if session.backend is None and sys.stdin.isatty():
        ui.line("Hi! Before we start, let's pick how Terminal_FD should think.")
        if _apply_intent("wizard", cfg, ui):
            _reload_backend(session, cfg, ui)

    if cfg.approve_all:
        ui.warn("!! Careful: with --yolo I will NOT ask before doing anything. !!")

    # one-off request
    if args.request:
        _dispatch(" ".join(args.request), session, cfg, ui)
        return 0

    # interactive chat
    while True:
        try:
            line = input(ui.cyan("you> ")).strip()
        except (EOFError, KeyboardInterrupt):
            ui.line("")
            break
        if not line:
            continue
        if line.startswith("/"):
            if not _handle_slash(line, session, ui):
                break
            continue
        try:
            _dispatch(line, session, cfg, ui)
        except KeyboardInterrupt:
            ui.warn("\n(stopped)")
    ui.info("bye!")
    return 0
