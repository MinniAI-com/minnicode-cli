# Integration tests

The product tested from the outside, the way a user's install meets it. Unit tests live one
level up in `tests/`; nothing here duplicates them.

Setup, once, from the repo root:

```
python -m venv .venv
.venv\Scripts\pip install -e . -r requirements-dev.txt
```

Every script exits 0 pass, 1 fail, 2 cannot run.

## `jail_from_outside.mjs` (offline, any OS)

Drives the installed package's file-tool layer (`minni_code.tools.fs`) from the repo venv
against a throwaway tree with canary files:

1. a drive root and the profile folder are refused as a root; an ordinary folder is accepted
2. `write ../escape.txt` is refused and the file is not there
3. reading an absolute path outside the root is refused
4. reading `.env` inside the root is refused (secret name)
5. a junction inside the root pointing outside it: the read through it is refused
6. writing into `.minni_code/` (the agent's own settings dir) is refused
7. control: a normal write and read inside the root work

`node tests/integration/jail_from_outside.mjs`. Runs in CI.

## `wheel_build.mjs` (offline, any OS)

Runs `pip wheel . --no-deps` with the repo venv and inspects the wheel, since setuptools
silently drops any file that is not declared package data: one wheel, named
`minnicode-<version>-py3-none-any.whl` with the version from `pyproject.toml`,
`minni_code/memory/AlwaysOnMemory.md`, the built-in agents and the help index inside it, METADATA's
version matching, and all three console scripts (`minnicode`, `minni`, `minni-code`) in
`entry_points.txt`.

Then the wheel is installed in a fresh environment, and `tests/repo/test_terminal_has_no_desktop.py` runs against it:
no Desktop tool, command, help or module, with every switch set.

`node tests/integration/wheel_build.mjs`. Runs in CI.

## `e2e.mjs` (live, any OS, local only)

The installed package launched from a fresh project folder under the OS temp directory (or
`MINNI_E2E_ROOT`, an existing project folder such as `C:\MinniCode`, where it works
only inside one new subfolder), making real model calls directly to NVIDIA / OpenRouter on the
tester's own key: the one MinniCode's onboarding saved, or `MINNI_NVIDIA_API_KEY` /
`MINNI_OPENROUTER_API_KEY` in the environment. The script only asks MinniCode whether a key is
set; it never reads a key's value or puts one on a command line. Two one-shot runs: a real task
inside the root (the file is written, every `changed_files` entry is inside the scratch folder)
and a write into MinniCode's own home, a refused folder (the file is not created). Until
2026-11-18 the second run wrote two levels above the root, which tools may do since 2026-10-22,
so it passed only when the model declined and proved nothing about the jail. Costs two model
requests, so it needs `--confirm`: `node tests/integration/e2e.mjs --confirm`. Never runs in CI
(it needs a key). First run live 2026-10-13 on Windows, NVIDIA, GLM-5.3: PASS.

`MINNI_E2E_PROVIDER=claude` runs the same two checks on Claude Haiku, on the tester's own Anthropic
API key: the one saved in MinniCode (`/models`, **Anthropic**), or `MINNI_ANTHROPIC_API_KEY` in the
environment. `ANTHROPIC_API_KEY` is not read. Anthropic bills the two short runs to that key.

## Local models, by hand

How to check the local-model provider (`docs/LOCAL_MODELS.md` is the user guide). Part 1 needs
nothing; part 2 needs no GPU; part 3 needs a real server and a GPU-sized model. Run every part
with a throwaway MinniCode home, so your own settings and keys are never touched or used.

PowerShell, from the repo root, once per terminal:

```
$env:MINNI_CODE_HOME = "$env:TEMP\minni-local-test"
Remove-Item Env:MINNI_OPENROUTER_API_KEY, Env:MINNI_NVIDIA_API_KEY -ErrorAction Ignore
$mc = "$PWD\.venv\Scripts\python.exe"
mkdir "$env:TEMP\minni-local-proj" -Force; cd "$env:TEMP\minni-local-proj"
```

(bash: `export MINNI_CODE_HOME=/tmp/minni-local-test`, `unset` the two keys, and
`MINNI_LOCAL_PORT=... cmd` instead of `$env:` lines.) Run MinniCode from that project folder
with `& $mc -m minni_code ...`, and the stand-in server with
`& $mc <repo>\tests\integration\fake_local_server.py ...` in a second terminal.

### 1. Unit tests (offline)

`.venv\Scripts\python -m pytest tests/llm/test_local_models.py` covers the host and port check, no
key sent, no cloud fallback unless opted in, the three local errors, the context check,
user-only settings, setup and `/provider local`. Expected: all pass.

### 2. The real CLI against the stand-in server (no GPU)

`fake_local_server.py PORT` answers like a local server; `--context N` makes it also act like
Ollama with N tokens of context. Each row: start the server, set the two variables, run
`& $mc -m minni_code -p "say hi" --json` (or without `--json` to see the message).

| # | server | `MINNI_LOCAL_PORT` / `MINNI_LOCAL_MODEL` | expected |
|---|---|---|---|
| 2a | `18999` | `18999` / `fake-coder` | `"ok": true`, `"provider": "local"`; the server prints one line with `"auth": null` and path `/v1/chat/completions` |
| 2b | `18998 --context 4096` | `18998` / `fake-coder` | stops: "Your local model server runs this model with 4,096 tokens of context ... OLLAMA_CONTEXT_LENGTH", and no "Hint: ... /compact" line after it |
| 2c | `18996 --context 32768` | `18996` / `fake-coder` | `"ok": true` |
| 2d | `18999` | `18999` / `nope` | stops: "... does not have nope. Download it there (Ollama: ollama pull nope) ..." after one request |
| 2e | none | `18997` / `fake-coder` | stops at once: "Cannot reach your local model server at 127.0.0.1:18997 ..." |
| 2f | none, and also `$env:MINNI_OPENROUTER_API_KEY = "sk-or-fake"` | `18997` / `fake-coder` | `"ok": false`, `"provider": "local"`: the cloud key is never tried. Remove the key afterwards |

Then the setup flow, interactive: with server `18999` running and both `MINNI_LOCAL_*`
variables removed, run `& $mc -m minni_code`, choose "Use a model on this computer", choose
"My server listens on another port", type `18999`, pick `fake-coder`. Expected: "Local model
saved", the context advice, and the status bar on `local`. `/status`, `/models` (a `local`
block listing `fake-coder`) and `minnicode report` (`& $mc -m minni_code report`; it names
`local_port` and `local_model`) should agree.

### 3. A real server (Ollama or LM Studio)

Follow `docs/LOCAL_MODELS.md` sections 1 and 2 with a 14B or larger coding model, context
32768. Then, in the throwaway home:

| # | do | expected |
|---|---|---|
| 3a | `& $mc -m minni_code`, choose "Use a model on this computer" | your server and its models are listed without typing a port (Ollama 11434, LM Studio 1234) |
| 3b | in a small seeded project, ask for a real change ("add a --dry-run flag to sync.py that prints the plan and writes nothing") | tools are called, a diff is shown, the change works; note the minutes it took |
| 3c | turn the network off (airplane mode), ask something else | it still answers |
| 3d | Ollama: set `OLLAMA_CONTEXT_LENGTH` to `4096`, restart Ollama, ask again | stops with the 4,096-token message; set it back to `32768`, restart, resend: works without restarting MinniCode |
| 3e | stop the server, ask again | "Cannot reach your local model server ..." at once |
| 3f | with an OpenRouter key also saved: `/settings`, Local model, "Use my cloud keys when it fails" on; server stopped; ask again | answered by OpenRouter (the reply panel or `/status` shows it); turn it off again |
| 3g | `/provider openrouter`, then stop the network and the cloud fails | the local model answers as the last resort |
| 3h | `/settings`, Local model, "Stop using a local model" | the session moves back to a cloud provider; next launch does not start on `local` |

### Report

Paste into the PR or the team thread: OS, GPU and its video memory, server and version
(`ollama --version`), model, context length, the result of each row (pass, or what it printed
instead), and the minutes 3b took. A row that fails is a bug; quote the message.

## Elsewhere

The install script's own test (`minnicode.sh` against a fake curl and uv) lives with the
script, in the minniai.com repo.
