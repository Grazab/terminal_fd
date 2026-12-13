"""Command execution with persistent working directory and env.

Each command runs in a real subshell against the real filesystem. `cd` and
`export` are special-cased so the session keeps its state across turns.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
from dataclasses import dataclass

from . import userenv

_BASH = "/bin/bash" if os.path.exists("/bin/bash") else None

_CD_ONLY = re.compile(
    r"""^\s*cd\s+(?:--\s+)?(?P<arg>'[^']*'|"[^"]*"|[^\s;&|]+)\s*$"""
)
_CD_THEN = re.compile(
    r"""^\s*cd\s+(?:--\s+)?(?P<arg>'[^']*'|"[^"]*"|[^\s;&|]+)\s*(?:&&|;)\s*(?P<rest>.+)$""",
    re.DOTALL,
)
_CD_ANY = re.compile(r"""^\s*cd(?:\s+--)?\s+(?P<rest>.+)$""", re.DOTALL)
_EXPORT_HEAD = re.compile(r"^\s*export\s+(?P<rest>.+)$", re.DOTALL)


def _parse_env_assignments(text: str) -> dict[str, str] | None:
    """Parse 'A=1 B=2' (one or more shell assignments) into a dict, or None."""
    try:
        lex = shlex.shlex(text, posix=True)
        lex.whitespace_split = True
        tokens = list(lex)
    except ValueError:
        return None
    result: dict[str, str] = {}
    for token in tokens:
        if "=" not in token:
            return None
        name, _, value = token.partition("=")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            return None
        result[name] = value
    return result or None


def _split_chain(text: str) -> tuple[str, str]:
    """Split 'target && rest' / 'target; rest' at the first top-level operator."""
    quote = None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == ";":
            return text[:i], text[i + 1:]
        elif ch == "&" and i + 1 < len(text) and text[i + 1] == "&":
            return text[:i], text[i + 2:]
        i += 1
    return text, ""


@dataclass
class RunResult:
    command: str
    exit_code: int = 0
    stdout: str = ""
    stderr: str = ""
    skipped: bool = False
    error: str = ""

    @property
    def failed(self) -> bool:
        return self.exit_code != 0 or bool(self.error)


def _unquote(token: str) -> str:
    if len(token) >= 2 and token[0] == token[-1] and token[0] in "'\"":
        return token[1:-1]
    return token


class Executor:
    def __init__(self, cwd: str | None = None, timeout: int = 120):
        self.cwd = cwd or os.getcwd()
        self.extra_env: dict[str, str] = {}
        self.timeout = timeout

    def _resolve_path(self, raw: str) -> str:
        cleaned = _unquote(raw)
        # Understand friendly words like "desktop", "my documents", "home".
        friendly = userenv.resolve_friendly(cleaned)
        if friendly:
            return friendly
        path = os.path.expandvars(os.path.expanduser(cleaned))
        if not os.path.isabs(path):
            path = os.path.join(self.cwd, path)
        return os.path.normpath(path)

    def run(self, command: str) -> RunResult:
        command = command.strip()

        # bare `cd`
        if command == "cd":
            return self._change_dir("~", command)

        # `cd <friendly multi-word place>` (e.g. "cd my documents")
        if _CD_ANY.match(command):
            rest = _CD_ANY.match(command).group("rest")
            target, remainder = _split_chain(rest)
            target = target.strip()
            if userenv.resolve_friendly(target) is not None:
                change = self._change_dir(target, command)
                if change.failed:
                    return change
                if remainder.strip():
                    return self.run(remainder.strip())
                return change

        # `cd <one path>` (quoted or not)
        match = _CD_ONLY.match(command)
        if match:
            return self._change_dir(match.group("arg"), command)

        # `cd somewhere && rest`
        match = _CD_THEN.match(command)
        if match:
            change = self._change_dir(match.group("arg"), command)
            if change.failed:
                return change
            return self.run(match.group("rest"))

        # `export NAME=VALUE` (one or more, possibly followed by `&& rest`)
        match = _EXPORT_HEAD.match(command)
        if match:
            assignments, remainder = _split_chain(match.group("rest"))
            parsed = _parse_env_assignments(assignments)
            if parsed is not None:
                self.extra_env.update(parsed)
                if remainder.strip():
                    return self.run(remainder.strip())
                return RunResult(command=command, exit_code=0, stdout="(exported)")

        return self._run_shell(command)

    def _change_dir(self, raw: str, command: str) -> RunResult:
        target = self._resolve_path(raw)
        if not os.path.isdir(target):
            return RunResult(
                command=command,
                exit_code=1,
                error=f"there is no folder at {target}",
            )
        self.cwd = target
        return RunResult(command=command, exit_code=0, stdout=target)

    def _run_shell(self, command: str) -> RunResult:
        env = dict(os.environ)
        env.update(self.extra_env)
        try:
            proc = subprocess.run(
                command,
                shell=True,
                executable=_BASH,
                cwd=self.cwd,
                env=env,
                capture_output=True,
                text=True,
                timeout=self.timeout,
            )
            return RunResult(
                command=command,
                exit_code=proc.returncode,
                stdout=proc.stdout or "",
                stderr=proc.stderr or "",
            )
        except subprocess.TimeoutExpired:
            return RunResult(
                command=command,
                exit_code=124,
                error=f"timed out after {self.timeout}s",
            )
        except OSError as exc:
            return RunResult(command=command, exit_code=127, error=str(exc))
