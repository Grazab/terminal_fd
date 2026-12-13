# Terminal_FD — a friendly terminal you talk to in plain English

`Terminal_FD` is for people who are new to computers. You type what you want in
normal words — *"make a folder called Holiday Photos on my desktop"*, *"how much
free space do I have?"*, *"find my biggest files"* — and it does it, then tells
you what happened in simple sentences and easy lists.

It is designed to be **free and light**, including on old laptops:

- **Defaults to Groq** — a free, very fast hosted model. Works out of the box.
- **Easy to switch** — say *"use the local model"* (offline, private, no key) or
  *"switch to Gemini"* / *"switch to OpenRouter"* at any time.
- **Zero dependencies**: pure Python standard library, Python 3.11+.

## Getting started (no commands to memorise)

```bash
python3 -m terminal_fd
```

The first time you run it, it asks one simple question:

```
Let's choose how Terminal_FD should think.

  1) Groq              - free, very fast, works right away   (recommended)
  2) On this computer  - free, private, works offline       (needs Ollama; slower on old laptops)
  3) Google Gemini     - free, smart                        (needs a free key)
  4) OpenRouter        - many free models                   (needs a free key)
  5) Decide later

Type a number 1-5, or just press Enter for Groq:
```

**Just press Enter for Groq.** Getting the key is made as automatic as possible:

1. It **opens the sign-in page in your browser**.
2. You sign in and click "Create API Key".
3. Copy it and **just press Enter** — it **reads the key from your clipboard**.
   (You can also paste it by hand.)
4. It **checks the key immediately** and only saves it once it actually works.

Your choice is saved privately (`~/.config/terminal_fd/config.toml`, permission
`600`). If you had an older `~/.config/aish/` config, it is picked up automatically.

## Changing the "brain" by talking

```
you> use the local model
you> switch to Gemini
you> use the online one
```

## What it understands

- **Everyday names for folders.** It knows your Home, Desktop, Documents,
  Downloads, Pictures, Music and Videos folders (via `xdg-user-dir` when
  available) and makes sure Desktop/Documents/Downloads/Pictures exist.
  *"put it on my desktop"* or `/cd my documents` both work.
- **Plain, warm answers.** It avoids jargon, says "folder" instead of
  "directory", and finishes with a friendly summary and simple next steps.
- **Real commands, real files.** It runs against your actual files, remembers
  which folder you're in, and corrects itself if something fails.

By default the technical command output is hidden (you just get the friendly
summary). Say `/verbose on` to see the raw output.

## Asking before it changes anything

Anything that isn't read-only gets a friendly, plain-language check first:

```
  1. mkdir -p '/home/you/Desktop/Holiday Photos'  [needs OK]
     create the new folder

   I'd like to make a new folder. Is that okay?
   y = yes, Enter = no:
```

Careful actions (things that can delete or overwrite) ask the same way:

```
  1. rm -rf /home/you/old-backups  [careful]
     remove the old backup folder

   Careful - I'd like to delete things, and it can't be undone. Are you sure?
   y = yes, Enter = no:
```

A small set of truly catastrophic commands are **blocked outright** — they are
never run and are never even offered:

- deleting a system folder: `rm -rf /`, `rm -rf /*`, `rm -rf /etc`, `sudo rm ...`
- writing raw data to a disk: `dd ... of=/dev/sda`, `> /dev/sda`
- formatting a filesystem: `mkfs ...`
- the fork bomb: `:(){ :|:& };:`
- `chmod -R 777 /`

Recoverable things stay in the "careful" tier and are asked about, not blocked —
for example `rm -rf ~/Downloads`, `git reset --hard`, or `git clean -f`.

`--yes` and `--yolo` mean "don't ask" — they **cannot** bypass a block. The only
way to allow a blocked command is the explicit, off-by-default `--allow-blocked`
flag (which still asks before running it).

## Useful extras (optional)

```bash
python3 -m terminal_fd "show disk usage by folder"   # one-off, then exit
python3 -m terminal_fd --dry-run "delete .tmp files" # plan only, changes nothing
python3 -m terminal_fd --yes "..."                   # don't ask about 'needs OK' actions
python3 -m terminal_fd --no-browser                  # don't auto-open a browser during setup
python3 -m terminal_fd --allow-blocked "..."         # permit even blocked commands (asks first; risky)
```

Inside the chat: `/help`, `/commands` (the full list), `/setup`, `/settings`,
`/models`, `/model [name]`, `/cd <folder>`, `/pwd`, `/ls`, `/open [folder]`,
`/clear`, `/careful on|off`, `/doctor`, `/save`, `/stop`, `/history`,
`/verbose on|off`, `/reset`, `/exit`.

To get a `Terminal_FD` command anywhere: `pip install -e .`

## Layout

> **New to the code?** See [`ARCHITECTURE.md`](ARCHITECTURE.md) — a full,
> beginner-friendly map of every file and where to change things.

```
terminal_fd/
  config.py     settings file + provider presets + saving + old-config migration
  userenv.py    friendly folder names (Desktop, Documents, ...)
  setup.py      the plain-English first-run chooser
  providers.py  Ollama + OpenAI-compatible HTTP clients
  safety.py     rule-based risk classification + plain-English explanations
  prompts.py    beginner-friendly system prompt (strict JSON schema)
  executor.py   runs commands, remembers folder + env, resolves friendly names
  session.py    plan -> confirm -> run -> explain -> repeat
  ui.py         colours and output
  cli.py        the chat loop + plain-English model switching
```

Run the tests (development only):

```bash
python3 -m pytest -q          # needs the dev extra: pip install -e ".[dev]"
# or run one file directly, e.g.
python3 tests/test_safety.py
```

The suite covers the safety classifier (`test_safety.py`), the brain-switch
detector (`test_intent.py`), the command executor (`test_executor.py`), the
session loop (`test_session.py`), configuration (`test_config.py`), friendly
folders (`test_userenv.py`), and the slash commands (`test_cli.py`).
