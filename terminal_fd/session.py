"""Session orchestration: plan -> review -> execute -> feed back -> replan.

The loop keeps going until the model returns a plan with no commands (a plain
answer, usually the friendly summary of what it just did), or until we hit the
safety cap of max_steps.
"""
from __future__ import annotations

import json
import platform
import re

from . import safety, userenv
from .config import Config, save_config
from .executor import Executor, RunResult
from .prompts import FOLLOWUP_TEMPLATE, system_prompt
from .providers import BackendError

MAX_OUTPUT_CHARS = 4000
MAX_CONTEXT_MESSAGES = 12
MAX_RECENT = 20    # cap the "recently asked" list (E1)
MAX_HISTORY = 100  # cap the session history (E1)


def extract_json(text: str) -> dict | None:
    """Best-effort extraction of a JSON object from a model response."""
    if not text:
        return None
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*\n?", "", cleaned)
        cleaned = re.sub(r"\n?```\s*$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(cleaned[start:end + 1])
        except json.JSONDecodeError:
            return None
    return None


def _as_text(value) -> str:
    """Text for a value, treating None as '' (never the literal string 'None')."""
    return "" if value is None else str(value)


def parse_plan(text: str) -> dict:
    data = extract_json(text)
    if not isinstance(data, dict):
        # Model ignored the schema: treat the text as a plain answer.
        return {"reply": text.strip(), "commands": [], "done": True}
    commands = []
    for item in data.get("commands") or []:
        if isinstance(item, str):
            commands.append({"command": item, "explanation": ""})
        elif isinstance(item, dict) and item.get("command"):
            commands.append(
                {
                    "command": str(item["command"]),
                    "explanation": _as_text(item.get("explanation")),
                }
            )
    return {
        "reply": str(data.get("reply", "")).strip(),
        "commands": commands,
        "done": bool(data.get("done", False)),
    }


def _clip(text: str) -> str:
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return text[:MAX_OUTPUT_CHARS] + f"\n...[{len(text) - MAX_OUTPUT_CHARS} chars truncated]"


def format_results(results: list[RunResult]) -> str:
    blocks = []
    for i, r in enumerate(results, 1):
        if r.skipped:
            blocks.append(f"[{i}] $ {r.command}\n(skipped by user)")
            continue
        parts = [
            f"[{i}] $ {r.command}",
            f"exit: {r.exit_code}",
            f"stdout:\n{_clip(r.stdout)}",
            f"stderr:\n{_clip(r.stderr)}",
        ]
        if r.error:
            parts.append(f"error:\n{_clip(r.error)}")
        blocks.append("\n".join(parts))
    return "\n\n".join(blocks)


class Session:
    def __init__(self, cfg: Config, backend, ui, confirm):
        self.cfg = cfg
        self.backend = backend  # may be None until the user picks a model
        self.ui = ui
        self.confirm = confirm  # confirm(risk, command, reasons) -> "run"|"skip"|"abort"
        # Start in the person's home folder so relative names make sense.
        self.executor = Executor(cwd=str(userenv.home()), timeout=cfg.timeout)
        self.locations = userenv.locations()
        self.conversation: list[dict] = []
        self.history: list[dict] = []
        self.recent: list[str] = []

    # -- conversation bookkeeping -------------------------------------------
    def _trim(self) -> None:
        if len(self.conversation) > MAX_CONTEXT_MESSAGES:
            trimmed = self.conversation[-MAX_CONTEXT_MESSAGES:]
            while trimmed and trimmed[0]["role"] != "user":
                trimmed.pop(0)
            self.conversation = trimmed
        if len(self.recent) > MAX_RECENT:
            self.recent = self.recent[-MAX_RECENT:]
        if len(self.history) > MAX_HISTORY:
            self.history = self.history[-MAX_HISTORY:]

    def _abandon_turn(self, start: int, text: str) -> None:
        """Undo a failed request: drop partial messages and the failed 'recent' entry (E2)."""
        del self.conversation[start:]
        if self.recent and self.recent[-1] == text:
            self.recent.pop()

    def _remember_model(self) -> None:
        """Persist the model we auto-switched to, so it doesn't re-switch next run."""
        model = getattr(self.backend, "model", "")
        if not model:
            return
        if getattr(self.backend, "name", "") == "ollama":
            changed = self.cfg.ollama_model != model
            self.cfg.ollama_model = model
        else:
            changed = self.cfg.model != model
            self.cfg.model = model
        if changed:
            try:
                save_config(self.cfg)
            except OSError:
                pass

    def reset(self) -> None:
        self.conversation.clear()
        self.history.clear()
        self.recent.clear()

    # -- main entry ----------------------------------------------------------
    def handle(self, text: str) -> None:
        if self.backend is None:
            self.ui.warn(
                "I'm not connected to a brain yet. Just tell me which one to use - "
                "for example \"use the local model\", \"use Gemini\", or \"set up\"."
            )
            return

        start = len(self.conversation)
        self.conversation.append({"role": "user", "content": text})
        self.recent.append(text)
        record = {"request": text, "commands": [], "reply": ""}

        steps = 0
        while steps < self.cfg.max_steps:
            steps += 1
            messages = [{"role": "system", "content": self._system()}] + self.conversation
            try:
                raw = self.backend.chat(messages)
            except BackendError as exc:
                self.ui.error(str(exc))
                self._abandon_turn(start, text)
                return
            except Exception as exc:  # noqa: BLE001 - never crash the REPL
                self.ui.error(f"Something went wrong talking to the AI "
                              f"({type(exc).__name__}). Please try again.")
                self._abandon_turn(start, text)
                return

            note = getattr(self.backend, "note", None)
            if note:
                self.ui.info("   " + note)
                self.backend.note = None
                self._remember_model()  # don't re-switch on the next run

            self.conversation.append({"role": "assistant", "content": raw})
            plan = parse_plan(raw)

            if not plan["commands"]:
                # A plain answer (usually the friendly summary of what just happened).
                if plan["reply"]:
                    self.ui.reply(plan["reply"])
                    record["reply"] = plan["reply"]
                break

            # When commands follow, don't show the model's speculative reply yet -
            # it hasn't seen the results, so it could state wrong facts. The plan
            # below shows what it's doing, and the real answer comes afterwards.
            self.ui.line("")
            results, declined = self._execute_plan(plan["commands"], record)
            if self.cfg.dry_run:
                # A practice run: show the plan once and stop (review 1.0, B7).
                self.ui.info("(practice run - I didn't actually do anything)")
                break
            if declined:
                self.ui.info("Okay, I'll leave that as it is. "
                             "Just tell me if you'd like something else.")
                break
            self.conversation.append(
                {
                    "role": "user",
                    "content": FOLLOWUP_TEMPLATE.format(results=format_results(results)),
                }
            )
            self._trim()
        else:
            self.ui.warn(
                f"(I stopped after {self.cfg.max_steps} rounds to stay safe. "
                "Ask me again if you'd like me to continue.)"
            )

        self.ui.line("")
        self.history.append(record)
        self._trim()

    def _system(self) -> str:
        return system_prompt(
            cwd=self.executor.cwd,
            platform=f"{platform.system()} {platform.release()}",
            recent=self.recent,
            locations=self.locations,
        )

    # -- plan execution ------------------------------------------------------
    def _execute_plan(self, commands: list[dict], record: dict) -> tuple[list[RunResult], bool]:
        results: list[RunResult] = []
        declined = False
        for index, item in enumerate(commands, 1):
            command = item["command"]
            risk, reasons = self._risk(command)
            self.ui.plan_item(index, command, item.get("explanation", ""), risk)
            record["commands"].append({"command": command, "risk": risk})

            if risk == "blocked" and not self.cfg.allow_blocked:
                self.ui.warn("   No - I won't do this one. It could destroy important "
                             "parts of your computer, and it can't be undone.")
                if reasons:
                    self.ui.info("   (" + "; ".join(reasons) + ")")
                results.append(RunResult(command=command, skipped=True))
                declined = True
                break
            if risk == "blocked":
                # Explicit, off-by-default override: treat it like a normal
                # dangerous action (which still asks before running).
                risk = "dangerous"

            decision = self.confirm(risk, command, reasons)
            if decision == "abort":
                self.ui.warn("Okay, I stopped.")
                results.append(RunResult(command=command, skipped=True))
                declined = True
                break
            if decision == "skip":
                self.ui.skipped(command)
                results.append(RunResult(command=command, skipped=True))
                declined = True
                break
            if self.cfg.dry_run:
                self.ui.info("   (practice run - I didn't actually do this)")
                results.append(RunResult(command=command, skipped=True))
                continue

            result = self.executor.run(command)
            results.append(result)
            self.ui.command_output(result, verbose=self.cfg.verbose)
        return results, declined

    def _risk(self, command: str) -> tuple[str, list[str]]:
        verdict = safety.classify(command)
        return verdict["risk"], verdict["reasons"]
