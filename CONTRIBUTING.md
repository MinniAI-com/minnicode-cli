# Contributing to MinniCode

Bug reports and small fixes are welcome. Anything bigger starts with an issue, so we can talk it
through before you write it.

## Ways to help

- **Report a bug.** Run `minnicode diagnose` first: it may already know the fix. Then
  [open a bug report](https://github.com/MinniAI-com/minnicode-cli/issues/new/choose).
- **Fix something small.** A wrong message, an unclear line in the guide, a missing test. Issues labelled
  [good first issue](https://github.com/MinniAI-com/minnicode-cli/labels/good%20first%20issue) or
  [help wanted](https://github.com/MinniAI-com/minnicode-cli/labels/help%20wanted) are ready to pick up:
  say so in the issue before you start.
- **Suggest a feature or ask a question.** Both have a form in the same place.
- **Found a security problem?** Never in a public issue: see [SECURITY.md](SECURITY.md).

Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md).

## Make a fix

1. Fork the repository, clone your fork and make a branch from `main`.
2. Set up the tests ([Testing](#testing) has the two lines for your system).
3. Make the change, with a test that fails without it.
4. Run `scripts/quick_tests.py` with the Python in `.venv`. It picks the tests your change can break,
   then checks the style and the generated files.
5. Open a pull request. Start its title with `(fix)`, `(feat)`, `(refactor)` or `(docs)`, and paste the
   check's last lines in the description. A maintainer reviews it.

What you contribute comes in under the MIT License, the same as the project. There is nothing to sign.

## What happens to your pull request

MinniCode is built in Minni AI's own development repository, and the public repository gets a copy
with each release. So a fix we accept is applied there and appears here in the next release. GitHub
will show your pull request as closed, not merged, with a link to the release that has your fix.

You keep the credit: the release's commit names you as a co-author, and its line in
[CHANGELOG.md](CHANGELOG.md) names you too.

## Where things are

A message you type goes from `cli/` to the turn loop in `engine/`, which calls a model through `llm/`
and runs the tools the model asks for from `tools/`, each one past the approval rules in `safety/`.

| In `src/minni_code/` | What it holds |
|---|---|
| `__main__.py` | the `minnicode` command: its flags, and what starts what |
| `engine/` | the turn loop (`agent.py`), saved sessions, undo history, and compaction of long conversations |
| `cli/` | the terminal: the prompt, the screen, the slash commands (`commands.py`), `/settings` and `/models` |
| `tools/` | what the model can do: files, search, shell, git, GitHub, web pages, tests, Chrome |
| `safety/` | the approval questions, auto mode, and what is always refused |
| `llm/` | calls to a model provider, the backup models, and each provider's limits |
| `memory/` | the system prompt, `MINNI.md` project notes, and saved memories |
| `mcp/` | the client for MCP servers: starting them, signing in, and calling their tools |
| `custom/` | skills, plugins, roles, and the person's own instructions and rules |
| `workspace/` | the folder that can hold every project, and importing a project into it |
| `account/` | the optional sign-in to minniai.com |
| `install/` | `minnicode update`, `minnicode uninstall`, and setting up a local model |
| `support/` | `minnicode diagnose`, and the report a person can choose to send |
| `help/` | the search behind questions about MinniCode itself |
| `core/` | what the rest stands on: settings, keys, file writes, locks, the event log |
| `assets/` | the icon |
| `_generated/` | written by `scripts/render/` from the docs and the code, never by hand |

A module may import from its own layer and the ones below it. `tests/repo/test_layers.py` lists the
layers and fails on a new import that reaches up.

`tests/` has a folder for each folder above (`tests/tools/` tests `tools/`), and four more:

| In `tests/` | What it holds |
|---|---|
| `repo/` | checks of the repository itself: its layout, its layers, and that generated files are fresh |
| `integration/` | the installed package, tested from the outside (`tests/integration/README.md`) |
| `scenarios/` | a stand-in model server for tests that run the program itself |
| `fixtures/` | files and small servers the tests use |

`tests/cases.py`, `waits.py`, `gateways.py` and `fake_keys.py` are helpers the tests import.
`scripts/quick_tests.py` runs the checks a change needs, `scripts/render/` writes the generated files,
and `scripts/measure/` reads your own saved sessions and prints counts, with no model call.
`docs/` is for the person using MinniCode: the guide, the support runbook, local models and skills.

## Adding a feature

A new command, setting or message goes with its tests, a line in `docs/GUIDE.md`, and a line
in `docs/SUPPORT.md` for each new refusal or message; `python scripts/quick_tests.py` says which
checks a change needs.

## Dev usage

You need Python 3.10 or newer: check with `python3 --version` first, because a Mac's own is often
3.9, and pip then fails with "setup.py not found". `brew install python` or https://python.org has a
newer one. On Ubuntu and Debian, run `sudo apt install python3-venv` before the first line.

On macOS and Linux:

```
python3 -m venv .venv
.venv/bin/pip install -e . -r requirements.txt
.venv/bin/python -m minni_code
```

On Windows:

```
python -m venv .venv
.venv\Scripts\pip install -e . -r requirements.txt
.venv\Scripts\python -m minni_code
```

That is the terminal, the open package.

CLI flags (`--provider`, `--model`, `--nvidia-api-key`, `--openrouter-api-key`) and
the matching `MINNI_*` environment variables work the same for `python -m minni_code` and the
installed `minnicode`. The working root is not a setting: it is the folder you launch from.

## Testing

The Python you need is under Dev usage, above. On macOS and Linux:

```
python3 -m venv .venv
.venv/bin/pip install -e . -r requirements-dev.txt
.venv/bin/python -m pytest -n 4 -m ""
.venv/bin/python -m ruff check src/ tests/ scripts/
.venv/bin/python -m black --check src/ tests/ scripts/
node tests/integration/jail_from_outside.mjs
node tests/integration/wheel_build.mjs
.venv/bin/python -m pip_audit --require-hashes --disable-pip -r requirements.lock
.venv/bin/python scripts/render/third_party_notices.py --check
.venv/bin/python scripts/render/render_help.py --check
.venv/bin/python scripts/render/render_report_words.py --check
```

On Windows:

```
python -m venv .venv
.venv\Scripts\pip install -e . -r requirements-dev.txt
.venv\Scripts\python -m pytest -n 4 -m ""
.venv\Scripts\python -m ruff check src/ tests/ scripts/
.venv\Scripts\python -m black --check src/ tests/ scripts/
node tests/integration/jail_from_outside.mjs
node tests/integration/wheel_build.mjs
.venv\Scripts\python -m pip_audit --require-hashes --disable-pip -r requirements.lock
.venv\Scripts\python scripts\render\third_party_notices.py --check
.venv\Scripts\python scripts\render\render_help.py --check
.venv\Scripts\python scripts\render\render_report_words.py --check
```

A plain `pytest -n 4` skips the tests
marked slow; `python scripts/quick_tests.py` runs the tests that use what changed, then the lint
and render checks, and is the check to paste in a PR. A change to `README.md`,
`docs/GUIDE.md` or `docs/SUPPORT.md` reruns `render_help.py`, a change to a string in `src/` reruns
`render_report_words.py`, and a dependency change regenerates `requirements.lock` (command in its
header) and the third-party notices. Tests never reach a model provider. No em dashes in any file.

`tests/tools/test_git.py` and `tests/tools/test_github.py` exercise the push/PR guardrails against real local
git repos (a throwaway repo + a local bare repo standing in for `origin`, both in `tmp_path`, no
network or GitHub credentials involved), not mocks, including a real push over a `file://`-style
remote to confirm the allowed path actually works, not just that the refusals fire.
`pr_create`'s own `gh` CLI call is the one thing that's stubbed (via `monkeypatch`), since running
`gh` for real needs an authenticated GitHub session that CI doesn't have.

## Session cost

```
.venv/bin/python scripts/measure/session_cost.py [session id or path] [--json]        # macOS, Linux
.venv\Scripts\python scripts\measure\session_cost.py [session id or path] [--json]    # Windows
```

What one saved session spent: model calls, token totals, shell commands, and the final
conversation broken down by message kind. Defaults to the newest session. No model call, no
network.
