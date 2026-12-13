# Terminal_FD — Architecture & developer map

A guide to **what every file does** and **exactly where to change things**.
Written to be understandable even if you're new to the project: short sentences,
plain words, and a "where do I go?" table for common jobs.

---

## 1. The big picture

Terminal_FD is a chat loop. You type English, it asks an AI model for a small
JSON "plan", checks that plan for danger, asks you before anything risky, runs
the commands for real, then hands the results back to the model so it can
explain what happened and correct itself.

```
  you type English
        │
        ▼
  cli.py  ─── is it a /slash command? ──► handle it directly (no AI)
        │ no
        ▼
  cli.py  ─── does it sound like "switch model/brain"? ──► setup.py wizard
        │ no
        ▼
  session.py  ──► providers.py ──► the AI (Groq/Gemini/Ollama/…)
        │                                   │
        │            returns JSON: {reply, commands[], done}
        │◄──────────────────────────────────┘
        ▼
  session.py  ──► safety.py  grade each command:
        │                    safe / caution / dangerous / blocked
        ▼
  cli.py  make_confirm()  ── safe = auto-run ── others = ask in plain English
        │                    (blocked = refused outright, never asked)
        ▼
  executor.py  runs the real command (remembers folder + env)
        │
        ▼
  session.py  feeds the output back to the AI, loops until it says "done"
        │
        ▼
  ui.py  prints the friendly answer
```

**The one rule:** the AI *suggests*, but `safety.py` and `executor.py` *decide*.
The model's own risk label is ignored — `safety.py` is the source of truth.

---

## 2. Where everything lives

```
terminal_fd/                       ← the project root
├── README.md                      user-facing intro & install
├── ARCHITECTURE.md                this file
├── LICENSE                        MIT
├── .gitignore                     what never gets committed
├── pyproject.toml                 packaging + dev extra + pytest + ruff config
├── terminal_fd.toml.example       template for the saved settings file
├── .github/workflows/ci.yml       CI: compileall + ruff + pytest (Py 3.11–3.14)
│
├── terminal_fd/                   ← the Python package (all the code)
│   ├── __init__.py                version number
│   ├── __main__.py                lets you run `python -m terminal_fd`
│   ├── cli.py                     the chat loop + all /slash commands + CLI flags
│   ├── session.py                 the plan→run→explain loop (the heart of it)
│   ├── config.py                  settings load/save + provider list
│   ├── providers.py               talks HTTP to the AI (Groq/Gemini/Ollama/…)
│   ├── safety.py                  decides how risky a command is
│   ├── executor.py                actually runs commands (keeps folder + env)
│   ├── prompts.py                 the instructions sent to the AI
│   ├── setup.py                   first-run wizard + API-key grabbing
│   ├── userenv.py                 friendly folder names ("desktop", "documents")
│   └── ui.py                      colours, banner, output formatting
│
└── tests/                         dev-only; run with pytest
    ├── test_safety.py             the classifier
    ├── test_intent.py             the plain-English "switch brain" detector
    ├── test_session.py            the loop (blocked / skip / dry-run / errors)
    ├── test_executor.py           export chains, cd
    ├── test_config.py             presets, unknown provider, round-trip
    ├── test_userenv.py            XDG folder consistency
    ├── test_cli.py                /model, /save, one-off exit code
    └── test_ui.py                 survives a stream without isatty()
```

---

## 3. File-by-file

### `cli.py` — the chat loop and commands
*The front door. Reads your typing, routes it, prints things.*

| Symbol | What it does |
|---|---|
| `SLASH_COMMANDS` | The list of every `/command` and its description. **Add a command here to make it appear in `/commands`.** |
| `HELP` / `_commands_text()` | The text for `/help`, and the built list for `/commands`. |
| `detect_intent(text)` | Decides "is this a normal request, or does the user want to switch AI brains?" Uses **whole-word** matching (the word lists are just above it). |
| `describe_backend(backend)` | Human description like "an online brain (groq, …)". |
| `make_confirm(cfg, ui)` | The **confirmation prompt** before a risky command runs (`y`/`Enter`; `--yes`/`--yolo` skip asks). |
| `_try_backend` / `_reload_backend` | Build/rebuild the connection to the AI. |
| `_apply_intent` / `_dispatch` | Route a typed line to the model-switch wizard or the AI. |
| `_handle_slash(...)` | The big `if/elif` that runs each `/command`. |
| `_cmd_models`, `_cmd_doctor`, `_cmd_careful`, `_cmd_save`, `_cmd_stop`, `_cmd_open`, `_cmd_ls`, `_show_settings` | The bodies of the `/commands`. |
| `build_session(cfg)` | Wires up the UI, backend, and Session. |
| `main(argv)` | CLI flags, first-run wizard, the interactive loop, and the one-off exit code. |

**CLI flags:** `--config --backend --provider --model --base-url --yes --yolo
--dry-run --no-browser --no-color --demo --allow-blocked --version`.

### `session.py` — the core loop
*Turns one English request into as many command-runs as needed, then a summary.*

| Symbol | What it does |
|---|---|
| `extract_json` / `parse_plan` | Turns the AI's reply into `{reply, commands[], done}`. Tolerates markdown; a `null` explanation becomes `""`. |
| `format_results` | Turns command output into the text sent back to the AI (stderr and error kept separate). |
| `MAX_OUTPUT_CHARS`, `MAX_CONTEXT_MESSAGES`, `MAX_RECENT`, `MAX_HISTORY` | Caps on output, conversation memory, and the recent/history lists. |
| `class Session` | Holds the conversation, history, the executor, and the loop. |
| `Session.handle(text)` | **The main loop**: ask AI → execute → feed back → repeat. |
| `Session._execute_plan(...)` | Runs one batch; calls the confirm prompt per command; handles the `blocked` verdict. |
| `Session._risk(command)` | Asks `safety.classify` for the risk. |
| `Session._trim()` | Caps conversation/recent/history growth. |
| `Session._abandon_turn(...)` | On an AI error, drops the partial turn (no dangling message). |
| `Session._remember_model()` | After an auto model-switch, saves the working model so it self-heals. |
| `Session._system()` | Builds the prompt sent to the AI each round. |

### `config.py` — settings and providers
| Symbol | What it does |
|---|---|
| `PROVIDERS` | The AI services (Groq, Gemini, OpenRouter, GitHub, OpenAI): base URL, default model, and the env vars that hold the key. |
| `AUTO_PROVIDER_ORDER` | Which provider "auto" prefers. **First entry = default (`groq`).** |
| `Config` | All settings (backend, provider, model, key, ollama_*, auto_safe, max_steps, timeout, color, verbose, plus runtime flags approve_caution, approve_all, dry_run, demo, no_browser, allow_blocked). |
| `_candidate_paths()` | Where it looks for the settings file (new path, then the legacy `~/.config/aish/`). |
| `load_config()` | Reads defaults < file < environment < CLI flags; clamps `max_steps` to at least 1. |
| `resolve_openai()` | Picks a provider + key. An **unknown provider returns `None`** (no silent fallback). |
| `save_config()` / `PERSIST_KEYS` / `_toml_value` | Writes the settings file with `600` permissions. |

### `providers.py` — talking to the AI
| Symbol | What it does |
|---|---|
| `_USER_AGENT`, `_base_headers()` | HTTP headers. The honest User-Agent avoids Cloudflare's 1010 block. |
| `_http_error_message()` | Turns 401/403/429/5xx into plain-English messages. |
| `_decode_json()` | Parses JSON, turning a decode failure into a friendly `BackendError`. |
| `check_api_key()` | Verifies a key via the provider's model list (with a friendly failure message). |
| `ollama_reachable()` / `ollama_models()` | Detect a local Ollama and list its models. |
| `OllamaBackend` | Local model client. |
| `OpenAICompatBackend` | Any OpenAI-style API. Handles `response_format`, and **auto-switches a missing/retired model** (`list_models`, `_pick_model`, `_switch_model`). |
| `DemoBackend` | Fake offline brain used by `--demo` and tests. |
| `get_backend(cfg)` | Chooses the backend; rejects an unknown provider with a clear message. |

### `safety.py` — the risk engine (the important one)
| Symbol | What it does |
|---|---|
| `RISK_ORDER` | `safe < caution < dangerous < blocked`. |
| `SAFE_COMMANDS` | Read-only commands (auto-run). |
| `CAUTION_COMMANDS` | Commands that change files/state (ask first). |
| `DANGEROUS_COMMANDS` | Destructive/system commands (ask, badge "careful"). |
| `INTERACTIVE_COMMANDS` | Things like `vim`/`top` that don't work well here. |
| `INTERPRETERS` | Shells + `python`, `node`, `perl`, … used for pipe/`-c` detection. |
| `SYSTEM_PREFIXES` | Paths like `/etc`, `/usr` that are never written to quietly. |
| `_BLOCKED_PATTERNS` + `_DEVICE` | Truly catastrophic patterns → **`blocked`** (refused outright). |
| `_WRITE_OPS` + `_is_write_op()` | All redirection forms (`>`, `>>`, `&>`, `>&`, `&&>`, `N>`, …). |
| `_interpreter_payload()` / `_payload_risk()` | Grade code handed to `bash -c` / `python -c` / `perl -e`. |
| `classify(command)` | Returns `{"risk": ..., "reasons": [...]}`. |
| `_ACTION_BY_COMMAND` + `friendly_action()` | Plain-English phrases for the confirm prompt ("delete things", "make a new folder"). |

### `executor.py` — running commands for real
| Symbol | What it does |
|---|---|
| `RunResult` | One command's outcome (stdout, stderr, exit code, error). |
| `Executor.run(command)` | Runs it; special-cases `cd`, `cd X && …`, and `export`. |
| `_parse_env_assignments()` | Parses `export A=1 B=2` (and `export FOO=bar && cmd`). |
| `Executor._resolve_path` | Expands `~`, `$VARS`, and friendly names ("desktop"). |
| `Executor._run_shell` | The actual `subprocess.run` in the saved folder. |

### `prompts.py` — what we tell the AI
*`SYSTEM_PROMPT` is the model's personality and rules. `FOLLOWUP_TEMPLATE` is
what we send back with the command results. `system_prompt()` fills in the blanks.*

### `setup.py` — first run and keys
| Symbol | What it does |
|---|---|
| `run_setup()` | The numbered "choose a brain" menu (default = Groq). |
| `setup_local()` / `setup_online()` | Configure Ollama or a hosted provider. |
| `_grab_key()` | Gets the API key with as little typing as possible (clipboard-first). |
| `_read_clipboard()` / `_CLIPBOARD_COMMANDS` | Reads the clipboard (Wayland/X11/KDE/macOS). |
| `clipboard_tool()` / `_clipboard_available()` | Is a clipboard tool present? |
| `KEY_URLS`, `LABELS`, `KEY_PREFIXES`, `DEFAULT_PROVIDER` | Per-provider constants. |
| `_switch_hint()` | The "you can switch anytime" footer. |

### `userenv.py` — friendly folders
*`COMMON` maps "Desktop" to `~/Desktop`. `_resolved()` looks up each folder once
(via `xdg-user-dir`) and caches it, so `locations()`, `resolve_friendly()` and
`ensure_common_folders()` always agree. `_AUTO_CREATE` decides which are created.*

### `ui.py` — looks
*Colours (`_CODES`), the risk badges (`_RISK_LABEL`/`_RISK_COLOR`, including
`blocked`), the banner, the `Terminal_FD>` prefix, and `clear()` for `/clear`.
It does not assume the output stream has an `isatty()` method.*

---

## 4. Where settings & files are stored

| Thing | Location |
|---|---|
| Saved settings (incl. API key) | `~/.config/terminal_fd/config.toml` (mode `600`) |
| Old settings (picked up automatically) | `~/.config/aish/config.toml` |
| `/save` transcripts | `~/Terminal_FD-chat-YYYYMMDD-HHMMSS.txt` (mode `600`) |
| Project/template config | `terminal_fd.toml` (copy from `terminal_fd.toml.example`) |

Settings precedence: **defaults < config file < environment variables < CLI flags.**
When the AI auto-switches to a working model, the new model is written back to
the config file so it doesn't keep re-switching.

---

## 5. "I want to change…" — recipes

| I want to change… | Go to | What to edit |
|---|---|---|
| The AI's tone / rules / wording | `prompts.py` | `SYSTEM_PROMPT` |
| The "what I did" summary style | `prompts.py` | `FOLLOWUP_TEMPLATE` |
| Add or rename a `/command` | `cli.py` | Add to `SLASH_COMMANDS`, handle it in `_handle_slash`, write a `_cmd_*` function |
| The confirm prompt ("I'd like to…") | `cli.py` | `make_confirm()` |
| The plain-English action names | `safety.py` | `_ACTION_BY_COMMAND` |
| Which commands are safe/caution/dangerous | `safety.py` | `SAFE_COMMANDS`, `CAUTION_COMMANDS`, `DANGEROUS_COMMANDS` |
| What is refused outright (`blocked`) | `safety.py` | `_BLOCKED_PATTERNS` (+ `_DEVICE`) |
| The risk badges | `ui.py` | `_RISK_LABEL`, `_RISK_COLOR` |
| Colours / banner / prompt prefix | `ui.py` | `_CODES`, `banner()`, `reply()` |
| Add an AI provider | `config.py` | Add to `PROVIDERS`; the OpenAI-compatible client + auto-discovery cover the rest |
| The default provider | `config.py` | `AUTO_PROVIDER_ORDER` (first entry) |
| A provider's default model | `config.py` | that provider's `"model"` |
| Which folder names are understood | `userenv.py` | `COMMON` |
| Which folders are auto-created | `userenv.py` | `_AUTO_CREATE` |
| The AI's JSON format | `prompts.py` + `session.py` | `SYSTEM_PROMPT` and `parse_plan()` |
| Max steps / timeouts / memory caps | `config.py` (`Config`), `session.py` (`MAX_*`) | — |
| The `you>` input prompt | `cli.py` | `main()` (the `input(...)`) |
| Command-line flags | `cli.py` | `main()` (`add_argument`) and the `overrides` dict |
| Where `/save` writes | `cli.py` | `_cmd_save()` |
| The first-run menu / key grabbing | `setup.py` | `run_setup()`, `_grab_key()` |
| Clipboard backends | `setup.py` | `_CLIPBOARD_COMMANDS` |
| HTTP error wording / User-Agent | `providers.py` | `_http_error_message()`, `_USER_AGENT` |
| The model auto-switch behaviour | `providers.py` + `session.py` | `_switch_model()`, `_remember_model()` |
| The version number | `terminal_fd/__init__.py` | `__version__` |
| Tests / CI / lint config | `pyproject.toml`, `.github/workflows/ci.yml`, `tests/` | — |

---

## 6. Environment variables

All optional; they override the settings file. (Old `AISH_*` names still work.)

| Variable | Meaning |
|---|---|
| `TERMINAL_FD_BACKEND` | `auto` / `ollama` / `openai` |
| `TERMINAL_FD_PROVIDER` | `groq` / `gemini` / `openrouter` / `github` / `openai` |
| `TERMINAL_FD_MODEL` | Model name override |
| `TERMINAL_FD_BASE_URL` | Custom OpenAI-compatible endpoint |
| `TERMINAL_FD_API_KEY` | Generic API key |
| `GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `OPENAI_API_KEY`, `GITHUB_TOKEN` | Provider-specific keys |
| `OLLAMA_HOST` | Local Ollama address (default `http://localhost:11434`) |
| `TERMINAL_FD_OLLAMA_MODEL` | Local model name |
| `TERMINAL_FD_TIMEOUT` / `TERMINAL_FD_MAX_STEPS` | Per-command timeout / loop cap |
| `TERMINAL_FD_CONFIG` | Path to a settings file |

---

## 7. How safety works (the rules that matter)

1. The model proposes commands. Its own `risk` field is **ignored**.
2. `safety.classify()` splits the line on `|`, `&&`, `;`, `||` and grades **each part**.
3. The whole command takes the **worst** grade of its parts.
4. Redirections are caught, including `>`, `>>`, `&>`, `>&`, `&&>`, `N>`.
   Writing into a system path (`/etc`, …) or a disk device is escalated;
   `> /dev/null` is fine.
5. Command wrappers with absolute paths are unwrapped (`/usr/bin/env`, `/bin/env`,
   `/usr/bin/timeout`), and code handed to an interpreter (`bash -c '…'`,
   `python3 -c '…'`, `perl -e '…'`) is graded too. Piping into any interpreter
   (`python3`, `node`, `perl`, `awk`, …) is dangerous.
6. **safe** → runs quietly (unless `/careful on`). **caution** → `y` / Enter-to-skip.
   **dangerous** → same, labelled "careful".
7. **blocked** → truly catastrophic (`rm -rf /`, `dd … of=/dev/sd*`, `mkfs`,
   `> /dev/sd*`, fork bomb, `chmod -R 777 /`, `sudo rm`). **Refused outright** —
   never run, never even asked. `--yes`/`--yolo` cannot bypass it; only the
   explicit, off-by-default `--allow-blocked` flag can (and it still asks).

---

## 8. Running & testing

```bash
python3 -m terminal_fd              # interactive
python3 -m terminal_fd "..."        # one request then exit (non-zero if no backend)
python3 -m terminal_fd --dry-run "…"  # show the plan, run nothing
python3 -m terminal_fd --demo       # offline, no AI/network
```

**Dev environment** (pytest + ruff):

```bash
python3 -m venv .venv && .venv/bin/pip install -U pip pytest ruff   # once
.venv/bin/python -m pytest -q     # run the tests
.venv/bin/ruff check .            # lint
python3 -m compileall -q terminal_fd tests
```

The offline `--demo` brain (`DemoBackend` in `providers.py`) is the easiest way
to try changes without spending API calls. CI (`.github/workflows/ci.yml`) runs
compileall + ruff + pytest on Python 3.11–3.14.

---

## 9. Golden rules when editing

- **Never trust the model for safety.** Change risk logic only in `safety.py`.
- **Keep it beginner-friendly.** Plain words, short sentences, no jargon.
- **Zero dependencies** for the shipped package; `pytest`/`ruff` are dev-only.
- **Adding a slash command?** Update `SLASH_COMMANDS` *and* `_handle_slash`, and
  add a test in `tests/test_cli.py`.
- **Fixing a bug?** Add the failing case to `tests/` first; every fix should have
  a regression test that fails without it.
- **Adding a provider?** Add it to `PROVIDERS`; the OpenAI-compatible client and
  model auto-discovery usually cover the rest.
- **Secrets:** the key lives in `~/.config/terminal_fd/config.toml` (never
  commit it). `.gitignore` already blocks local config files.
