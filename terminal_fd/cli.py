"""Interactive REPL and command-line entry point for Terminal_FD."""
from __future__ import annotations

import argparse
import os
import platform
import re
import shutil
import subprocess
import sys
from datetime import datetime

from . import __version__, safety, userenv
from .config import PROVIDERS, Config, load_config, save_config
from .providers import (
    BackendError,
    check_api_key,
    get_backend,
    ollama_models,
    ollama_reachable,
)
from .session import Session
from .setup import clipboard_tool, run_setup, setup_local, setup_online
from .ui import UI

# Single source of truth for the slash commands: (usage, description).
SLASH_COMMANDS = [
    ("/help", "show a short welcome and examples"),
    ("/commands", "list every command and what it does"),
    ("/setup", "choose which \"brain\" Terminal_FD uses"),
    ("/settings", "show your brain, folder, and current options"),
    ("/models", "show available AI models and pick one"),
    ("/model [name]", "show or set the AI model by name"),
    ("/cd <folder>", "change folder (you can say \"desktop\" or \"documents\")"),
    ("/pwd", "show which folder you are in"),
    ("/ls", "list what's in the current folder"),
    ("/open [folder]", "open a folder in your file manager"),
    ("/clear", "clear the screen"),
    ("/careful on|off", "ask before doing anything, even just looking"),
    ("/doctor", "check that everything is set up correctly"),
    ("/save", "save this conversation to a text file"),
    ("/stop", "how to stop a task that's running"),
    ("/history", "list what you have asked so far"),
    ("/verbose on|off", "show or hide the technical output"),
    ("/reset", "forget the conversation so far"),
    ("/exit", "leave Terminal_FD"),
]

HELP = """\
Just type what you want in normal words, for example:
  create a folder called Holiday Photos on my desktop
  how much free space do I have?
  find my biggest files
  switch to Gemini

Type /commands to see the full list of commands you can use.
A few handy ones:
  /settings  show your brain, folder, and options
  /cd        change folder       /ls    list the files here
  /open      open a folder       /doctor  check your setup
  /exit      leave Terminal_FD
"""


def _commands_text() -> str:
    width = max(len(usage) for usage, _ in SLASH_COMMANDS)
    lines = ["Commands you can type (each starts with a slash):"]
    for usage, description in SLASH_COMMANDS:
        lines.append(f"  {usage:<{width}}  {description}")
    lines += [
        "",
        "And remember: you don't have to memorise these. You can just say what",
        "you want in plain English, like \"make a folder called Notes\" or",
        "\"switch to the local model\".",
    ]
    return "\n".join(lines)

# Words that suggest the user wants to change which model is used.
# We match WHOLE WORDS only (see _words), so that "ai" does NOT match inside
# "JetBrains", and "change" in "change the config file" does not switch brains.
_CHANGE_WORDS = {
    "switch", "change", "choose", "pick", "select", "use", "setup",
    "connect", "login", "want", "different", "another", "prefer",
}
_MODEL_WORDS = {"model", "brain", "ai", "provider", "api"}
_LOCAL_WORDS = {"local", "offline"}
# Provider name (as a whole word) -> canonical name.
_PROVIDER_WORDS = {
    "gemini": "gemini", "google": "gemini",
    "groq": "groq",
    "openrouter": "openrouter", "openai": "openai", "chatgpt": "openai",
    "ollama": "local",
}
# Multi-word phrases that also name a provider.
_PHRASES = {"open router": "openrouter", "github models": "github"}

_WORD_RE = re.compile(r"[a-z0-9]+")


def _words(text: str) -> set[str]:
    """The lowercase whole-word tokens in a piece of text."""
    return set(_WORD_RE.findall(text.lower()))


def detect_intent(text: str) -> str | None:
    """Return a provider name, "local", "wizard", or None for a normal request.

    This runs on EVERY line BEFORE the AI sees it, so it must never be
    trigger-happy. We only switch brains when the person clearly asks to
    (a switch word AND a model/provider word), or names a provider by itself.
    """
    t = text.lower().strip()
    if not t:
        return None
    if t in ("setup", "set up", "setup wizard", "settings"):
        return "wizard"

    words = _words(t)

    # Which provider (if any) was named?
    provider = None
    for word, name in _PROVIDER_WORDS.items():
        if word in words:
            provider = name
            break
    if provider is None:
        for phrase, name in _PHRASES.items():
            if phrase in t:
                provider = name
                break

    change = bool(words & _CHANGE_WORDS) or any(p in t for p in ("set up", "log in"))
    model_word = bool(words & _MODEL_WORDS) or "api key" in t
    local_hit = bool(words & _LOCAL_WORDS) or any(
        p in t for p in ("on this computer", "on my computer", "this computer", "this laptop")
    )

    if provider is not None:
        # "use gemini", "switch to groq", or just "gemini" on its own.
        if change or len(words) == 1:
            return provider
        return None

    if local_hit and change and model_word:
        return "local"
    if change and model_word:
        return "wizard"
    if change and ("online" in words or "offline" in words):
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
            answer = input(ui.dim("   y = yes, Enter = no, or type 'stop' to cancel: ")).strip().lower()
        except (EOFError, KeyboardInterrupt):
            ui.line("")
            return "abort"
        if answer in ("stop", "abort", "cancel"):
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
    elif name in ("/commands", "/cmds"):
        ui.line(_commands_text())
    elif name == "/setup":
        if _apply_intent("wizard", session.cfg, ui):
            _reload_backend(session, session.cfg, ui)
    elif name == "/settings":
        _show_settings(session, ui)
    elif name == "/models":
        _cmd_models(session, ui)
    elif name == "/doctor":
        _cmd_doctor(session, ui)
    elif name == "/careful":
        _cmd_careful(arg, session, ui)
    elif name == "/save":
        _cmd_save(session, ui)
    elif name == "/stop":
        _cmd_stop(session, ui)
    elif name == "/open":
        _cmd_open(arg, session, ui)
    elif name in ("/ls", "/dir"):
        _cmd_ls(session, ui)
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
    elif name in ("/clear", "/cls"):
        ui.clear()
    elif name == "/history":
        if not session.history:
            ui.info("(nothing yet)")
        for i, rec in enumerate(session.history, 1):
            ui.line(f"  {i}. {rec['request']}")
    elif name == "/model":
        if arg:
            backend_name = getattr(session.backend, "name", "")
            if backend_name == "ollama":
                session.cfg.ollama_model = arg
            else:
                session.cfg.model = arg
            if hasattr(session.backend, "model"):
                session.backend.model = arg
            try:
                save_config(session.cfg)
            except OSError:
                pass
            ui.info(f"model set to {arg}")
        else:
            ui.line(f"Currently thinking with {describe_backend(session.backend)}.")
    elif name == "/verbose":
        session.cfg.verbose = arg.lower() not in ("off", "0", "false", "no")
        ui.info(f"technical output: {'shown' if session.cfg.verbose else 'hidden'}")
    else:
        ui.error(f"I don't know '{name}'. Try /help.")
    return True


_MODEL_BLOCK_WORDS = ("embedding", "embed", "aqa", "imagen", "image", "tts",
                      "audio", "whisper", "moderation", "rerank", "guard", "orpheus")


def _cmd_models(session: Session, ui: UI) -> None:
    backend = session.backend
    if backend is None:
        ui.warn("I'm not connected to a brain yet. Say /setup to choose one.")
        return
    name = getattr(backend, "name", "")
    if name == "ollama":
        ui.info("Looking at the models on this computer...")
        models = ollama_models(getattr(backend, "host", ""))
    elif hasattr(backend, "list_models"):
        ui.info("Asking the provider which models are available...")
        models = backend.list_models()
    else:
        models = []
    models = [m for m in models if not any(b in m.lower() for b in _MODEL_BLOCK_WORDS)]
    models = sorted(dict.fromkeys(models))
    if not models:
        ui.warn("I couldn't get a list of models. You can still pick one with:  /model <name>")
        return
    current = getattr(backend, "model", "")
    shown = models[:30]
    ui.line(ui.bold("Available models:"))
    for i, model in enumerate(shown, 1):
        marker = "   <- using this now" if model == current else ""
        ui.line(f"  {i:>2}. {model}{marker}")
    if len(models) > len(shown):
        ui.info(f"  (and {len(models) - len(shown)} more)")
    ui.line("")
    try:
        choice = input(ui.cyan("Type a number to switch, or press Enter to keep the current one: ")).strip()
    except (EOFError, KeyboardInterrupt):
        ui.line("")
        return
    if not choice:
        return
    try:
        chosen = shown[int(choice) - 1]
    except (ValueError, IndexError):
        ui.error("That wasn't one of the numbers, so nothing changed.")
        return
    if hasattr(backend, "model"):
        backend.model = chosen
    session.cfg.model = chosen
    session.cfg.ollama_model = chosen
    try:
        save_config(session.cfg)
    except OSError:
        pass
    ui.ok(f"Now using: {chosen}")


def _cmd_doctor(session: Session, ui: UI) -> None:
    ui.line(ui.bold("Checking your setup..."))
    problems = 0

    def report(ok: bool, text: str) -> None:
        nonlocal problems
        if ok:
            ui.line("  [ok] " + text)
        else:
            problems += 1
            ui.warn("  [!]  " + text)

    backend = session.backend
    if backend is None:
        report(False, "No brain chosen yet - say /setup")
    else:
        report(True, f"Brain: {describe_backend(backend)}")

    name = getattr(backend, "name", "")
    if name == "openai":
        try:
            good, reason = check_api_key(backend.base_url, backend.api_key, timeout=10)
        except Exception as exc:  # noqa: BLE001
            good, reason = False, str(exc)
        report(good, "Your key works" if good else f"Key problem: {reason} - say /setup")
    elif name == "ollama":
        running = ollama_reachable(getattr(backend, "host", ""))
        report(running, "Local model (Ollama) is running" if running
               else "Ollama isn't running - open the Ollama app")

    tool = clipboard_tool()
    report(bool(tool), f"Clipboard: {tool}" if tool
           else "No clipboard tool - install wl-clipboard (Wayland) or xclip (X11)")

    missing = [label for label, path in session.locations.items() if not os.path.isdir(path)]
    report(not missing, "Your personal folders look fine" if not missing
           else f"Missing folders: {', '.join(missing[:4])}")

    loaded = getattr(session.cfg, "_loaded_from", None)
    report(bool(loaded), f"Settings saved in {loaded}" if loaded
           else "No settings file yet - say /setup")

    report(True, f"Python {platform.python_version()}")

    ui.line("")
    if problems == 0:
        ui.ok("All good! Everything looks set up.")
    else:
        ui.warn(f"{problems} thing(s) to look at (marked [!] above).")


def _cmd_careful(arg: str, session: Session, ui: UI) -> None:
    cfg = session.cfg
    value = arg.strip().lower()
    if value in ("on", "1", "true", "yes"):
        cfg.auto_safe = False
        cfg.approve_caution = False
        cfg.approve_all = False
        ui.ok("Careful mode is ON - I'll ask before doing anything at all.")
    elif value in ("off", "0", "false", "no"):
        cfg.auto_safe = True
        cfg.approve_caution = False
        cfg.approve_all = False
        ui.info("Careful mode is off - I'll run safe, read-only things without asking.")
    else:
        state = "on" if not cfg.auto_safe else "off"
        ui.line(f"Careful mode is {state}. Turn it with:  /careful on   or   /careful off")


def _cmd_save(session: Session, ui: UI) -> None:
    if not session.history:
        ui.info("We haven't done anything yet, so there's nothing to save.")
        return
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(str(userenv.home()), f"Terminal_FD-chat-{stamp}.txt")
    lines: list[str] = []
    for i, rec in enumerate(session.history, 1):
        lines.append(f"{i}. You asked: {rec['request']}")
        for cmd in rec.get("commands", []):
            lines.append(f"     - ran: {cmd['command']}  [{cmd.get('risk', '')}]")
        if rec.get("reply"):
            lines.append(f"   I said: {rec['reply']}")
        lines.append("")
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
        os.chmod(path, 0o600)  # the log can contain personal things (E4)
    except OSError as exc:
        ui.error(f"I couldn't save the file: {exc}")
        return
    ui.ok(f"Saved our conversation to: {path}")


def _cmd_stop(session: Session, ui: UI) -> None:
    ui.info("Nothing is running right now, so there's nothing to stop.")
    ui.info("While I'm working, press Ctrl-C to stop me - or type 'stop' "
            "at any question I ask.")


def _cmd_open(arg: str, session: Session, ui: UI) -> None:
    target = arg.strip()
    if target:
        resolved = userenv.resolve_friendly(target)
        path = resolved or os.path.expanduser(target)
        if not os.path.isabs(path):
            path = os.path.join(session.executor.cwd, path)
    else:
        path = session.executor.cwd
    path = os.path.normpath(path)
    if not os.path.isdir(path):
        ui.error(f"I couldn't find a folder at: {path}")
        return
    opener = shutil.which("xdg-open") or shutil.which("gio")
    if not opener:
        ui.warn(f"I can't open windows on this computer, but the folder is: {path}")
        return
    command = [opener, "open", path] if opener.endswith("gio") else [opener, path]
    try:
        subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        ui.error(f"I couldn't open it: {exc}")
        return
    ui.ok(f"Opened in your file manager: {path}")


def _cmd_ls(session: Session, ui: UI) -> None:
    ui.line(ui.dim(f"Things in: {session.executor.cwd}"))
    result = session.executor.run("ls -lh --group-directories-first")
    if result.failed:
        result = session.executor.run("ls -lh")
    if not result.stdout.strip():
        ui.info("  (this folder looks empty)")
        return
    ui.command_output(result, verbose=True)


def _show_settings(session: Session, ui: UI) -> None:
    cfg = session.cfg
    ui.line(ui.bold("Your current settings"))
    ui.line(f"  Brain:              {describe_backend(session.backend)}")
    ui.line(f"  Folder you're in:   {session.executor.cwd}")
    ui.line(f"  Home folder:        {userenv.home()}")
    ui.line(f"  Auto-run safe:      {'on' if cfg.auto_safe else 'off'}")
    ui.line(f"  Show raw output:    {'on' if cfg.verbose else 'off'}")
    if getattr(cfg, "approve_all", False):
        ui.line("  Ask before changes: never - be careful!")
    elif getattr(cfg, "approve_caution", False):
        ui.line("  Ask before changes: only really risky ones")
    else:
        ui.line("  Ask before changes: yes, whenever files could change")
    loaded = getattr(cfg, "_loaded_from", None)
    if loaded:
        ui.line(f"  Settings saved in:  {loaded}")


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
    parser.add_argument("--no-browser", dest="no_browser", action="store_true",
                        help="don't open a browser during setup")
    parser.add_argument("--no-color", action="store_true", help="disable colour")
    parser.add_argument("--demo", action="store_true", help="offline canned brain (for testing)")
    parser.add_argument("--allow-blocked", dest="allow_blocked", action="store_true",
                        help="permit 'blocked' catastrophic commands (still asks first)")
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
        "no_browser": args.no_browser or None,
        "allow_blocked": args.allow_blocked or None,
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
    if cfg.allow_blocked:
        ui.warn("!! --allow-blocked is ON: even catastrophic commands can run (still asked first). !!")

    # one-off request
    if args.request:
        try:
            _dispatch(" ".join(args.request), session, cfg, ui)
        except Exception as exc:  # noqa: BLE001 - never crash; report plainly
            ui.error(f"Something went wrong ({type(exc).__name__}).")
            return 1
        # E6: if there was still no backend, exit non-zero so scripts can tell.
        return 0 if session.backend is not None else 2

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
            try:
                if not _handle_slash(line, session, ui):
                    break
            except Exception as exc:  # noqa: BLE001
                ui.error(f"Something went wrong ({type(exc).__name__}).")
            continue
        try:
            _dispatch(line, session, cfg, ui)
        except KeyboardInterrupt:
            ui.warn("\n(stopped)")
        except Exception as exc:  # noqa: BLE001 - keep the chat alive
            ui.error(f"Something went wrong ({type(exc).__name__}). Let's keep going.")
    ui.info("bye!")
    return 0
