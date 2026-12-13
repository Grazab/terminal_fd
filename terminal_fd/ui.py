"""Tiny terminal UI helpers (colour + output formatting)."""
from __future__ import annotations

import sys

_CODES = {
    "reset": "0",
    "bold": "1",
    "dim": "2",
    "red": "31",
    "green": "32",
    "yellow": "33",
    "blue": "34",
    "magenta": "35",
    "cyan": "36",
    "grey": "90",
}

_RISK_COLOR = {"safe": "green", "caution": "yellow", "dangerous": "red", "blocked": "red"}
_RISK_LABEL = {"safe": "safe", "caution": "needs OK", "dangerous": "careful", "blocked": "blocked"}


class UI:
    def __init__(self, color: bool = True, stream=None):
        self.stream = stream or sys.stdout
        isatty = getattr(self.stream, "isatty", None)  # E3: stream may lack isatty()
        self.color = bool(color and isatty and isatty())

    def _c(self, name: str, text: str) -> str:
        if not self.color:
            return text
        return f"\033[{_CODES[name]}m{text}\033[0m"

    def green(self, t: str) -> str:
        return self._c("green", t)

    def yellow(self, t: str) -> str:
        return self._c("yellow", t)

    def red(self, t: str) -> str:
        return self._c("red", t)

    def cyan(self, t: str) -> str:
        return self._c("cyan", t)

    def bold(self, t: str) -> str:
        return self._c("bold", t)

    def dim(self, t: str) -> str:
        return self._c("dim", t)

    def line(self, text: str = "") -> None:
        print(text, file=self.stream)

    def banner(self) -> None:
        self.line(self.bold("\nTerminal_FD") + self.dim(" - talk to your computer in plain English"))
        self.line(self.dim("Just say what you want. Type /help for shortcuts, /exit to leave."))
        self.line(self.dim("You can switch brains anytime, e.g. \"use the local model\"."))
        self.line("")

    def reply(self, text: str) -> None:
        self.line(f"{self.cyan('Terminal_FD>')} {text}")

    def plan_item(self, index: int, command: str, explanation: str, risk: str) -> None:
        color = _RISK_COLOR.get(risk, "grey")
        badge = self._c(color, f"[{_RISK_LABEL.get(risk, risk)}]")
        self.line(f"  {self.dim(str(index) + '.')} {self.bold(command)}  {badge}")
        if explanation:
            self.line(f"     {self.dim(explanation)}")

    def command_output(self, result, verbose: bool = True) -> None:
        show_all = verbose
        if show_all and result.stdout.strip():
            for line in result.stdout.rstrip("\n").splitlines():
                self.line(f"   {self.dim('|')} {line}")
        if result.stderr.strip():
            for line in result.stderr.rstrip("\n").splitlines():
                self.line(f"   {self.red('|')} {self.red(line)}")
        if result.error:
            self.line(f"   {self.red('!')} {self.red(result.error)}")
        if result.exit_code != 0 and not result.error:
            self.line(f"   {self.red('!')} exit code {result.exit_code}")

    def info(self, text: str) -> None:
        self.line(self.dim(text))

    def clear(self) -> None:
        """Clear the screen (and scrollback, if the terminal supports it)."""
        isatty = getattr(self.stream, "isatty", None)
        if isatty and isatty():
            self.stream.write("\033[2J\033[3J\033[H")
            self.stream.flush()
        else:
            self.line("")

    def warn(self, text: str) -> None:
        self.line(self.yellow(text))

    def error(self, text: str) -> None:
        self.line(self.red("error: ") + text)

    def skipped(self, command: str) -> None:
        self.line(f"  {self.dim('skipped:')} {self.dim(command)}")

    def ok(self, text: str) -> None:
        self.line(self.green(text))
