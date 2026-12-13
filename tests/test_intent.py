"""Checks for the plain-English "switch brain" detector.

Run:  python tests/test_intent.py

This exists because a naive substring match once made "JetBrains" (contains
"ai") look like a request to change the AI model. These cases make sure we only
switch brains when the person actually asks to.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from terminal_fd.cli import detect_intent  # noqa: E402

CASES = [
    # --- things that SHOULD switch ---
    ("switch to gemini", "gemini"),
    ("use gemini", "gemini"),
    ("gemini", "gemini"),
    ("connect to openrouter", "openrouter"),
    ("use the local model", "local"),
    ("use ollama", "local"),
    ("use the online one", "wizard"),
    ("i want a faster brain", "wizard"),
    ("change the model", "wizard"),
    ("set up", "wizard"),
    ("change the ai model to groq", "groq"),
    # --- things that must NOT switch (normal requests) ---
    ("Change the kitty config file so the set font now is JetBrainsMono Nerd Font", None),
    ("create a folder on my desktop", None),
    ("make a folder called gemini", None),
    ("open gemini", None),
    ("list my downloads", None),
    ("use the local folder", None),
    ("how much free space do I have?", None),
]


def test_intent_cases() -> None:
    wrong = []
    for text, expected in CASES:
        got = detect_intent(text)
        if got != expected:
            wrong.append(f"{text!r}: expected {expected}, got {got}")
    assert not wrong, "intent misdetections:\n  " + "\n  ".join(wrong)


def main() -> int:
    failed = 0
    for text, expected in CASES:
        got = detect_intent(text)
        ok = got == expected
        if not ok:
            failed += 1
        mark = "ok  " if ok else "FAIL"
        print(f"{mark}  got={str(got):9} want={str(expected):9} :: {text}")
    print()
    print(f"{failed} failure(s)" if failed else f"all {len(CASES)} cases passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
