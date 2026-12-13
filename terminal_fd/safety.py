"""Rule-based risk classification for shell commands.

The model proposes commands, but *this module* decides how risky they are.
The model's own risk label is ignored entirely - we never trust it.

Risk levels:
    safe      -> read-only / harmless (auto-run when auto_safe is on)
    caution   -> modifies files or local state (ask y/N)
    dangerous -> can destroy data or change the system (ask first)
    blocked   -> truly catastrophic; refused outright, cannot be overridden
                 by --yes/--yolo (only by an explicit --allow-blocked)
"""
from __future__ import annotations

import os
import re
import shlex

RISK_ORDER = {"safe": 0, "caution": 1, "dangerous": 2, "blocked": 3}

SAFE_COMMANDS = {
    "ls", "dir", "vdir", "pwd", "cd", "cat", "tac", "nl", "wc", "head", "tail",
    "grep", "egrep", "fgrep", "rg", "find", "fd", "locate", "which", "whereis",
    "type", "command", "file", "stat", "tree", "du", "df", "free", "uptime",
    "whoami", "id", "groups", "hostname", "uname", "date", "cal", "echo",
    "printf", "env", "printenv", "history", "help", "sort", "uniq", "cut",
    "paste", "join", "tr", "sed", "awk", "gawk", "diff", "cmp", "comm",
    "realpath", "basename", "dirname", "readlink", "seq", "xxd", "od",
    "hexdump", "strings", "md5sum", "sha1sum", "sha256sum", "sha512sum",
    "cksum", "base64", "basenc", "jq", "yq", "column", "fold", "expand",
    "unexpand", "rev", "look", "tsort", "nproc", "arch", "lscpu", "lsblk",
    "lsof", "ps", "pgrep", "pidof", "vmstat", "iostat", "mpstat", "time",
    "expr", "true", "false",
}

CAUTION_COMMANDS = {
    "touch", "mkdir", "cp", "mv", "ln", "tee", "tar", "zip", "unzip", "gzip",
    "gunzip", "bzip2", "xz", "rename", "rsync", "scp", "git", "pip", "pip3",
    "npm", "yarn", "pnpm", "cargo", "make", "cmake", "gcc", "g++", "clang",
    "python", "python3", "node", "ruby", "perl", "chmod", "chgrp", "umask",
    "xargs", "patch", "wget", "curl", "ssh", "screen", "tmux",
}

DANGEROUS_COMMANDS = {
    "rm", "rmdir", "unlink", "shred", "dd", "mkfs", "mke2fs", "wipefs",
    "fdisk", "cfdisk", "sfdisk", "parted", "gdisk", "mkswap", "swapon",
    "swapoff", "mount", "umount", "losetup", "cryptsetup", "shutdown",
    "reboot", "poweroff", "halt", "init", "telinit", "systemctl", "service",
    "kill", "killall", "pkill", "xkill", "sudo", "su", "doas", "pkexec",
    "chown", "passwd", "chpasswd", "useradd", "userdel", "usermod",
    "groupadd", "groupdel", "visudo", "crontab", "at", "iptables",
    "ip6tables", "nft", "ufw", "firewall-cmd", "sysctl", "modprobe",
    "insmod", "rmmod", "apt", "apt-get", "dpkg", "dnf", "yum", "rpm",
    "pacman", "zypper", "apk", "snap", "flatpak", "eval", "docker",
    "podman", "kubectl",
}

INTERACTIVE_COMMANDS = {
    "vim", "vi", "nvim", "nano", "emacs", "less", "more", "man", "info",
    "top", "htop", "watch", "ssh", "screen", "tmux", "bash", "sh", "zsh",
    "dash", "ksh", "fish", "python", "python3", "node", "irb", "psql",
    "mysql", "sqlite3",
}

# Wrappers we skip when looking for the "real" command.
_PREFIX_COMMANDS = {
    "env", "nohup", "nice", "ionice", "setsid", "stdbuf", "command",
    "builtin", "exec", "time", "timeout", "doas",
}

SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "eval"}

# Interpreters that can also RUN code handed to them — either piped in, or via
# a -c / -e flag (A3, A4). Detecting these matters for `curl | sh`-style tricks.
INTERPRETERS = SHELLS | {"python", "python3", "node", "ruby", "perl", "php", "awk", "osascript"}

# Redirection operators that WRITE to a target file or device (A1).
# shlex splits `&>`/`>&`/`&&>` into single tokens, so they must be listed here.
_WRITE_OPS = {">", ">>", ">&", "&>", "&>>", "&&>", "&&>>", ">|", "<>"}

# Interpreter flags whose *next* argument is code to run (A3).
_PAYLOAD_FLAGS = {"-c", "--command", "-e", "--eval"}

# Markers that inline code actually RUNS something. A dangerous command name is
# only treated as a real invocation when one of these is present, so a harmless
# mention such as `print("rm")` is not escalated (A3 refinement, 1.0 follow-up).
_EXEC_SINKS = (
    "system(", "popen(", "subprocess", "child_process", "spawn(",
    "exec(", "eval(", "check_output", "check_call",
    "os.remove(", "os.unlink(", "os.rmdir(", "shutil.rmtree(",
)

SYSTEM_PREFIXES = (
    "/etc", "/usr", "/bin", "/sbin", "/boot", "/dev", "/sys", "/proc",
    "/var", "/lib", "/lib64", "/opt", "/root",
)

# A disk device such as /dev/sda, /dev/nvme0n1, /dev/mmcblk0 — but NOT /dev/null.
_DEVICE = (
    r"/dev/(?:sd[a-z]\d*|hd[a-z]\d*|vd[a-z]\d*"
    r"|nvme\d+n\d+(?:p\d+)?|mmcblk\d+(?:p\d+)?"
    r"|loop\d+|disk\d+|mapper/\S+)"
)

# Truly catastrophic patterns. These are REFUSED outright (risk = "blocked")
# and cannot be run even with --yolo. Recoverable things like `git reset --hard`,
# `git clean -f`, and `rm -rf ~/folder` stay "dangerous" (we ask first).
_BLOCKED_PATTERNS = [
    # rm -rf /   rm -rf /*   rm -rf on a system path (/etc, /usr, ...)
    (re.compile(
        r"\brm\b(?:\s+-{1,2}[A-Za-z][A-Za-z-]*)*\s+"
        r"(?:/\*?|/(?:etc|usr|bin|sbin|boot|dev|sys|proc|var|lib|lib64|opt|root)(?:/\S*)?)\s*$"
    ), "deleting a system folder"),
    (re.compile(r"\bdd\b[^\n]*\bof=" + _DEVICE), "writing raw data to a disk"),
    (re.compile(r"\bmkfs(?:\.\w+)?\b"), "formatting a filesystem"),
    (re.compile(r">\s*" + _DEVICE), "overwriting a disk device"),
    (re.compile(r":\(\)\s*\{"), "fork bomb"),
    (re.compile(r"\bchmod\s+-R\s+777\s+/\s*$"), "chmod -R 777 /"),
    (re.compile(r"\bsudo\s+rm\b"), "sudo rm"),
]


def worse(a: str, b: str) -> str:
    return a if RISK_ORDER[a] >= RISK_ORDER[b] else b


def _split_segments(command: str) -> tuple[list[list[str]], list[str]]:
    """Split into pipe/&&/;/|| separated segments and return all tokens."""
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        tokens = list(lex)
    except ValueError:
        tokens = command.split()

    segments: list[list[str]] = [[]]
    for tok in tokens:
        if tok in (";", "&&", "||", "|", "&"):
            segments.append([])
        else:
            segments[-1].append(tok)
    return [seg for seg in segments if seg], tokens


def _strip_prefixes(tokens: list[str]) -> list[str]:
    rest = list(tokens)
    while rest:
        head = os.path.basename(rest[0])   # basename so /usr/bin/env counts as env (A2)
        if head in _PREFIX_COMMANDS:
            rest = rest[1:]
            # skip that command's flags/numeric args
            while rest and (rest[0].startswith("-") or rest[0].isdigit() or "=" in rest[0]):
                rest = rest[1:]
            continue
        break
    return rest


def _is_system_path(path: str) -> bool:
    p = os.path.normpath(path)
    if p.startswith("/tmp") or p.startswith("/home"):
        return False
    return any(p == pref or p.startswith(pref + "/") for pref in SYSTEM_PREFIXES)


def _is_write_op(tok: str) -> bool:
    """True for redirection operators that write to a target (A1)."""
    return tok in _WRITE_OPS or bool(re.fullmatch(r"[0-9]+>>?", tok))


def _redirection_risk(tokens: list[str]) -> tuple[str, list[str]]:
    risk, reasons = "safe", []
    for i, tok in enumerate(tokens):
        if not _is_write_op(tok):
            continue
        target = tokens[i + 1] if i + 1 < len(tokens) else ""
        # `2>&1` / `>&2` duplicate a file descriptor — not a file write.
        if not target or target.startswith("&") or target.isdigit():
            continue
        if target in ("/dev/null", "/dev/stdout", "/dev/stderr"):
            continue
        if target.startswith("/dev/"):
            risk = worse(risk, "dangerous")
            reasons.append(f"writes to device {target}")
        elif _is_system_path(target):
            risk = worse(risk, "dangerous")
            reasons.append(f"writes into system path {target}")
        else:
            risk = worse(risk, "caution")
            reasons.append(f"writes to {target}")
    return risk, reasons


def _classify_git(args: list[str]) -> tuple[str, list[str]]:
    if not args:
        return "caution", ["git"]
    sub = args[0]
    if sub in ("push",):
        return "caution", ["git push changes a remote"]
    if sub in ("reset", "clean", "filter-branch") or "reset" in args and "--hard" in args:
        return "dangerous", [f"git {sub} can discard work"]
    return "caution", ["git modifies the repository"]


def _interpreter_payload(args: list[str]) -> str | None:
    """If an interpreter runs inline code (-c/-e), return that code (A3)."""
    for i, arg in enumerate(args):
        if arg in _PAYLOAD_FLAGS and i + 1 < len(args):
            return args[i + 1]
    return None


def _payload_risk(payload: str) -> str:
    """Grade inline code handed to an interpreter (best effort, A3).

    First treat it as a shell command. If that isn't clearly dangerous, look for
    dangerous *program names* - but only when the code actually runs something
    (an exec sink is present), so that `os.system("rm -rf /")` is still caught
    while a bare mention like `print("rm")` is not over-escalated.
    """
    risk = classify(payload)["risk"]
    if risk in ("dangerous", "blocked"):
        return risk
    low = payload.lower()
    if not any(sink in low for sink in _EXEC_SINKS):
        return risk
    for word in re.findall(r"[A-Za-z0-9_.~/+-]+", payload):
        if os.path.basename(word) in DANGEROUS_COMMANDS:
            return "dangerous"
    return risk


def _segment_risk(seg: list[str], segments: list[list[str]], index: int) -> tuple[str, list[str]]:
    if not seg:
        return "safe", []
    tokens = _strip_prefixes(seg)
    if not tokens:
        return "caution", ["empty command"]
    main = os.path.basename(tokens[0])
    args = tokens[1:]

    # A6: a shell reading a script from a heredoc (`bash <<EOF ... EOF`).
    if main in INTERPRETERS and "<<" in args:
        if any(os.path.basename(t) in DANGEROUS_COMMANDS for t in args):
            return "dangerous", [f"{main} runs a hidden script (heredoc)"]
        return "caution", [f"{main} reads a script from the command (heredoc)"]

    # A3: an interpreter asked to run inline code with -c / -e.
    if main in INTERPRETERS:
        payload = _interpreter_payload(args)
        if payload is not None:
            payload_risk = _payload_risk(payload)
            if payload_risk in ("dangerous", "blocked"):
                return payload_risk, [f"runs an embedded command via {main}"]

    # A5: awk can escape into the shell (system(), print | "cmd").
    if main == "awk":
        joined = " ".join(args)
        if "system(" in joined or "print |" in joined or "|&" in joined:
            return "caution", ["awk can run shell commands"]

    # sudo/su/doas anywhere as the primary command is always dangerous
    if main in ("sudo", "su", "doas", "pkexec"):
        return "dangerous", [f"{main} elevates privileges"]

    # A4: piping into ANY interpreter is the "curl | sh" pattern.
    if index > 0 and main in INTERPRETERS:
        return "dangerous", [f"pipes into {main}"]

    if main == "git":
        return _classify_git(args)
    if main == "chmod":
        if any(a.startswith("-") and "R" in a for a in args):
            return "dangerous", ["recursive chmod"]
        return "caution", ["chmod changes permissions"]
    if main in DANGEROUS_COMMANDS:
        return "dangerous", [f"{main} is destructive or system-modifying"]
    if main in INTERACTIVE_COMMANDS:
        return "caution", [f"{main} is interactive and may not work here"]
    if main in SAFE_COMMANDS:
        # find/sed/xargs are only safe without destructive flags
        if main == "find" and any(a in ("-delete", "-exec", "-execdir", "-ok") for a in args):
            return "caution", ["find with -delete/-exec"]
        if main == "sed" and any(a == "-i" or a.startswith("-i") for a in args):
            return "caution", ["sed in-place edit"]
        return "safe", []
    if main in CAUTION_COMMANDS:
        return "caution", [f"{main} modifies files or state"]
    return "caution", [f"unknown command '{main}' (treated as caution)"]


def _extract_substitutions(command: str) -> list[str]:
    subs: list[str] = []
    depth = 0
    buf = ""
    i = 0
    while i < len(command):
        ch = command[i]
        if ch == "$" and i + 1 < len(command) and command[i + 1] == "(":
            depth, buf = 1, ""
            i += 2
            while i < len(command) and depth:
                if command[i] == "(":
                    depth += 1
                elif command[i] == ")":
                    depth -= 1
                    if depth == 0:
                        break
                buf += command[i]
                i += 1
            subs.append(buf)
            i += 1
            continue
        if ch == "`":
            end = command.find("`", i + 1)
            if end != -1:
                subs.append(command[i + 1:end])
                i = end + 1
                continue
        i += 1
    return subs


def classify(command: str) -> dict:
    """Return {"risk": str, "reasons": [str]} for a shell command."""
    cmd = command.strip()
    if not cmd:
        return {"risk": "safe", "reasons": ["empty command"]}

    risk, reasons = "safe", []

    for pattern, label in _BLOCKED_PATTERNS:
        if pattern.search(cmd):
            return {"risk": "blocked", "reasons": [f"blocked: {label}"]}

    for sub in _extract_substitutions(cmd):
        sub_result = classify(sub)
        if RISK_ORDER[sub_result["risk"]] > RISK_ORDER[risk]:
            risk = sub_result["risk"]
        reasons += [f"in $(): {r}" for r in sub_result["reasons"]]

    segments, tokens = _split_segments(cmd)

    r_risk, r_reasons = _redirection_risk(tokens)
    risk = worse(risk, r_risk)
    reasons += r_reasons

    for index, seg in enumerate(segments):
        s_risk, s_reasons = _segment_risk(seg, segments, index)
        risk = worse(risk, s_risk)
        reasons += s_reasons

    deduped = list(dict.fromkeys(reasons))
    return {"risk": risk, "reasons": deduped}


# Plain-English descriptions of what a command does, for the confirmation prompt.
_ACTION_BY_COMMAND = {
    "rm": "delete things", "rmdir": "delete a folder", "unlink": "delete a file",
    "shred": "permanently erase a file", "truncate": "shorten or empty a file",
    "mkdir": "make a new folder", "touch": "create an empty file",
    "cp": "copy files", "rsync": "copy files", "scp": "copy files to another computer",
    "mv": "move or rename files", "rename": "rename files", "ln": "create a shortcut",
    "tee": "save information into a file", "sed": "change text inside a file",
    "patch": "change a file",
    "chmod": "change who is allowed to open a file", "chgrp": "change a file's group",
    "chown": "change who owns a file", "umask": "change default file permissions",
    "dd": "change a disk", "mkfs": "format a disk", "fdisk": "change disk parts",
    "parted": "change disk parts", "wipefs": "erase disk information",
    "mkswap": "set up swap space", "mount": "connect a drive", "umount": "disconnect a drive",
    "apt": "install or remove software", "apt-get": "install or remove software",
    "dnf": "install or remove software", "yum": "install or remove software",
    "pacman": "install or remove software", "zypper": "install or remove software",
    "dpkg": "install or remove software", "snap": "install or remove software",
    "flatpak": "install or remove software",
    "sudo": "make an administrator change", "su": "switch to the administrator account",
    "doas": "make an administrator change", "pkexec": "make an administrator change",
    "systemctl": "control system services", "service": "control system services",
    "shutdown": "turn the computer off", "reboot": "restart the computer",
    "poweroff": "turn the computer off", "halt": "turn the computer off",
    "kill": "stop a running program", "killall": "stop running programs",
    "pkill": "stop running programs", "xkill": "close a program",
    "git": "change a saved project",
    "curl": "download something from the internet", "wget": "download something from the internet",
    "tar": "pack or unpack files", "zip": "pack files", "unzip": "unpack files",
    "gzip": "compress a file", "gunzip": "uncompress a file", "bzip2": "compress a file",
    "xz": "compress a file",
    "pip": "install a Python add-on", "pip3": "install a Python add-on",
    "npm": "install a JavaScript add-on", "yarn": "install a JavaScript add-on",
    "python": "run a small program", "python3": "run a small program",
    "node": "run a small program", "ruby": "run a small program", "perl": "run a small program",
    "ssh": "connect to another computer",
    "useradd": "add a user account", "userdel": "remove a user account",
    "usermod": "change a user account", "passwd": "change a password",
    "crontab": "schedule a task", "at": "schedule a task",
    "iptables": "change network rules", "nft": "change network rules",
    "ufw": "change firewall rules", "firewall-cmd": "change firewall rules",
    "make": "build a program", "gcc": "build a program", "g++": "build a program",
    "clang": "build a program", "cmake": "build a program",
}


def friendly_action(command: str) -> str:
    """Describe a command in one short, non-technical phrase."""
    cmd = command.strip()
    if not cmd:
        return "do something on your computer"

    segments, tokens = _split_segments(cmd)
    for seg in segments:
        rest = _strip_prefixes(seg)
        if not rest:
            continue
        main = os.path.basename(rest[0])
        if main in ("sudo", "su", "doas", "pkexec"):
            # describe what the elevated command does, if we know it
            inner = rest[1:]
            while inner and (inner[0].startswith("-") or "=" in inner[0]):
                inner = inner[1:]
            if inner:
                deeper = os.path.basename(inner[0])
                if deeper in _ACTION_BY_COMMAND:
                    return f"{_ACTION_BY_COMMAND[deeper]} (as administrator)"
            return "make an administrator change"
        if main == "find" and any(a in ("-delete", "-exec", "-execdir", "-ok") for a in rest[1:]):
            return "delete or change files"
        if main in _ACTION_BY_COMMAND:
            description = _ACTION_BY_COMMAND[main]
            # "save information into a file" reads better without the "save" verb
            return description

    if any(t in (">", ">>") for t in tokens):
        return "save information into a file"
    return "change something on your computer"

