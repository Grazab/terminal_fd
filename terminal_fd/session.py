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
from .config import Config
from .executor import Executor, RunResult
from .prompts import FOLLOWUP_TEMPLATE, system_prompt
from .providers import BackendError

MAX_OUTPUT_CHARS = 4000
MAX_CONTEXT_MESSAGES = 12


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
                    "explanation": str(item.get("explanation", "")),
                    "declared_risk": str(item.get("risk", "")),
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
        blocks.append(
            f"[{i}] $ {r.command}\nexit: {r.exit_code}\n"
            f"stdout:\n{_clip(r.stdout)}\nstderr:\n{_clip(r.stderr + r.error)}"
        )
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
        if len(self.conversation) <= MAX_CONTEXT_MESSAGES:
            return
        trimmed = self.conversation[-MAX_CONTEXT_MESSAGES:]
        while trimmed and trimmed[0]["role"] != "user":
            trimmed.pop(0)
        self.conversation = trimmed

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
                self.conversation.pop()
                return

            note = getattr(self.backend, "note", None)
            if note:
                self.ui.info("   " + note)
                self.backend.note = None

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
                continue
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
