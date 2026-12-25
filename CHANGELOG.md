# Changelog

What changed in each MinniCode release, for the people who use it. Every PR that changes
behaviour adds a line under **Unreleased**; a release renames that heading to the version and its
date. Newest first. Versions follow `MAJOR.MINOR.PATCH`.

## Unreleased

- On Windows, ending a session with a program still running in the background no longer leaves that
  program's output file behind in MinniCode's folder.
- With an NVIDIA key, MinniCode now starts on Nemotron 3.5 Super VL, with Nemotron 3.5 Lightning
  behind it. NVIDIA's free endpoint stopped answering Nemotron 3 Ultra. You can still pick it with
  `/model`; while NVIDIA does not serve it, the next model answers and MinniCode says so once.
- Adding an NVIDIA key no longer fails because one model is down or slow: MinniCode asks the next
  model, and refuses the key only when NVIDIA does.
- A memory whose name has a dot or another mark in it, or is too long, is now saved under the same
  name in the allowed form ("hello.py location" becomes `hello-py-location`). Before, it was refused
  and nothing was saved. It never replaces a memory that already has that name.

## 0.25.1 (2026-12-24)

- An MCP server from your own settings now starts as the one you named, not a copy the project
  ships, when its command is `uv run`, `pipx run`, `pnpm dlx`, `yarn dlx` or a shell line
  (`sh -c "npx ..."`). When MinniCode cannot be sure of that, the server does not start and
  MinniCode says what to change. 0.24.0 did the same for `npx`, `bunx` and `python -m`.
- Auto mode asks before it changes your computer's own Python:
  - an install forced past that Python's guard (`--break-system-packages` with pip or uv, or the
    same setting as a variable)
  - an install made there as administrator (`sudo pip install`, `sudo uv pip install --system`)
  - turning that guard off for good (`pip config set global.break-system-packages true`, or the same
    setting written into pip's or uv's settings file)

  Say no and MinniCode is told to use a virtual environment in the project instead. An ordinary
  install still runs without a question.

## 0.25.0 (2026-12-24)

- MinniCode asks if you want to star it on GitHub: when setup ends, once after your first finished
  task, then at every 10th session, until you open the page or pick **Don't ask again**. It only
  opens the page in your browser, and you click Star there. `/star` opens it any time.
- The installed package is under the MIT License, the same as the public repo. The 0.24.0 package
  still carried the older MinniCode License.

## 0.24.0 (2026-12-24)

- MinniCode no longer runs a program that a project's own git settings name when you open a folder
  you downloaded, or anywhere before you approve a step. That covers submodules, and git commands
  that stay on your computer no longer see your keys. A submodule's own uncommitted edits no longer
  show in the project's status.
- A partial clone (`git clone --filter`) on a git older than 2.45 is refused until you update git.
- An MCP server from your own settings that starts with `npx`, `bunx` or `python -m` is always the one
  you named, never a copy the project ships.
- The approval box shows a hidden character in a command, a path or an edit by its number, for
  example `[U+200B]`, and a push shows the address it really goes to.
- On Linux, a secrets file is refused however its name is capitalized.
- `minnicode --licenses | head -1` no longer ends with an error on newer Pythons.
- An account is optional in the terminal: the sign-in has a new row, **Continue without an account
  (use your own key)**, and MinniCode does not ask again. `minnicode login` signs in at any time.
  A `-p` run on your own key needs no account. MinniCode Pro still needs one.
- Mistral Large 4 is no longer one of MinniCode's NVIDIA models: NVIDIA shut it down on 15 December.
  Nemotron 3.5 Lightning takes its place.
- MinniMemoryMCP as an optional add-on: `/mcp add minnimemory` adds the published npm package and
  `/mcp remove minnimemory` removes it. It needs Node.js 18.3 or later and has its own licence,
  which MinniCode shows before it asks. MinniCode's own memory works without it.
- A report to Minni names Python's own errors again when MinniCode runs on Homebrew's Python.
- Claude on your own Anthropic API key: add it on the Models screen (`/models`, **Anthropic**) or
  pass `--anthropic-api-key`, then `/provider anthropic` or `/model sonnet`. Requests go straight
  from your computer to Anthropic, which bills your account; MinniCode shows the price and asks
  before a switch, and a Claude session never moves to another provider or the other way round.
- MinniCode no longer runs on a Claude plan's sign-in (the `claude` provider). A session that
  started there starts on your next provider and says so. Use an Anthropic API key, or Claude
  through OpenRouter.
- MinniCode's terminal and engine are published under the MIT License.
