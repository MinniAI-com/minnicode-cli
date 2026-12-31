# The MinniCode guide

Everything past the first steps in the [README](../README.md). Messages and their fixes are in
[SUPPORT.md](SUPPORT.md).

- [The workspace](#the-workspace)
- [Signing in](#signing-in)
- [Everyday use](#everyday-use)
- [Connect other tools (MCP)](#connect-other-tools-mcp)
- [Help in the chat](#help-in-the-chat)
- [Send a report to Minni](#send-a-report-to-minni)
- [MinniCode Pro](#minnicode-pro)
- [Use Claude on your own Anthropic key](#use-claude-on-your-own-anthropic-key)
- [Reference](#reference)
  - [Install, update and uninstall in detail](#install-update-and-uninstall-in-detail)
  - [Keys and models in detail](#keys-and-models-in-detail)
  - [More everyday details](#more-everyday-details)
  - [Running from source (developers)](#running-from-source-developers)
  - [Where MinniCode keeps its state](#where-minnicode-keeps-its-state)
  - [The prompt](#the-prompt)
  - [In-session commands](#in-session-commands)
  - [Helpers](#helpers)
  - [Memory (how the system prompt is built)](#memory-how-the-system-prompt-is-built)
  - [Saved memories](#saved-memories)
  - [Config file and project memory](#config-file-and-project-memory)
  - [Skills](#skills)
  - [Make it yours](#make-it-yours)
  - [MCP servers](#mcp-servers)
  - [MinniMemoryMCP (optional)](#minnimemorymcp-optional)
  - [Tools the model can call](#tools-the-model-can-call)
  - [Safety](#safety)
  - [Streaming](#streaming)
  - [Token usage and conversation compaction](#token-usage-and-conversation-compaction)
  - [Safe credentials for git push](#safe-credentials-for-git-push)
- [Known limitations](#known-limitations)

## The workspace

You can also keep a workspace, one folder that holds every project: `C:\MinniCode` by default
(`~/MinniCode` on macOS and Linux). These commands manage it:

```
minnicode new my-app                                   # start a project
minnicode import C:\path\to\your\project                # bring a folder in (it moves)
minnicode import https://github.com/you/your-repo      # clone a repository in
minnicode                                              # in the workspace folder: the list
minnicode my-app                                       # open one by name
minnicode workspace D:\code                            # make another folder the workspace
```

`minnicode import` moves a folder into the workspace; a folder that is in use is copied
instead, and the original stays where it was. The terminal never needs the workspace: typed in
any other folder, `minnicode` works there.

Your repos already live somewhere else? Make that folder the workspace instead: `minnicode
workspace D:\code`. Nothing moves. Every git repo in it is a project where it is, including repos
grouped in folders up to three levels down (`D:\code\work\my-app` is listed as `work/my-app`, and
`minnicode my-app` opens it). A folder that only groups repos is not listed. MinniCode's settings
and sessions are copied into the new folder's `.minni_code`, and the old copy stays as it was. A
folder that already held your files keeps its permissions; only `.minni_code` in it is made private
to you. A folder that cannot be the workspace (a whole drive, your profile folder, a system folder)
is refused with its own reason, and a folder that would work is offered instead.

Pick the folder that holds your repos, not a repo or a folder inside one. A folder in a git repo
gets a warning instead: its own folders would become projects, the repo itself could not be opened,
and MinniCode's `.minni_code` would sit inside the repo, where `git clean -fdx` would delete it.
MinniCode offers the folder that holds the repo (or `D:\MinniCode` to move the repo into, when the
repo is at the top of a drive). You may still go ahead: `y` at the question, or `minnicode
workspace <folder> --anyway`.

MinniCode remembers each workspace this computer has used. `minnicode workspace` with no folder
lists the ones you left that still hold a `.minni_code` (the settings, sessions and memory copied
there). The terminal removes none of them: delete that `.minni_code` yourself.

## Signing in

**Continue with Google** opens your browser, you pick your Google account there, and MinniCode is signed in;
MinniCode never sees your Google password. A new account is made the first time you continue with
Google. While minniai.com has email sign-up on, **Create an account with email** is there too: type
the 8-digit code it emails you, then a password. Your email and a sign-in token are kept in your
system's credential store, and the sign-in lasts 30 days from its last use (it keeps working
offline until then). `minnicode account` shows who is signed in and `minnicode logout` signs out;
the next start shows the sign-in again.
The account does not keep your memory, conversations or settings yet, and nothing is billed.

## Everyday use

- **Approving.** Out of auto mode, you see every file change before it happens. Enter says yes,
  `n` says no, `a` says yes to all file changes for the rest of the session, `q` stops.
  Commands, deletions, pushes and web pages always need you to type `y`. In auto mode (`/auto`)
  everything runs without asking except pull requests, merges and a few risky steps,
  such as printing a saved sign-in (the full list is under `/auto` below); a repo's own `AGENTS.md` is followed there only after you
  say yes to it.
- **Admin mode** (`/settings` > Session, off by default, warns first). On, MinniCode may reach
  the Windows and Program Files folders, machine commands, services and the registry, and runs a
  command as administrator when it needs to: Windows shows its own prompt and that prompt is the
  only question. Your credential folders (`.ssh`, `.aws`, browser profiles and the rest) and
  MinniCode's own settings stay off limits with it on.
- **Scripts.** MinniCode can write a script and run it by its path: `build.ps1` runs through
  PowerShell with this run's policy only (a stock Windows blocks scripts), `run.sh` in Git's bash,
  `go.cmd` as it is.
- **Chrome.** MinniCode drives its own Chrome window, branded Minni AI in light purple, with its
  own profile, never yours. It can map a page, click, type, press keys, pick from lists, scroll,
  wait, go back and forward, work in several tabs, read the page's console errors and network
  requests, answer alert and confirm boxes, download into the project and take screenshots. Running
  JavaScript in a page and uploading a file ask you every time; in auto mode, JavaScript on a local
  page (localhost or a file of your project) runs without asking. To let it use a site that needs a
  sign-in, sign in yourself once in the Minni AI window: it stays signed in there, and your
  everyday Chrome is never touched. It never types a password or card number.
- **Changed your mind?** `/undo` takes back the files MinniCode changed in its last turn, by a command
  or an MCP tool too in a project with git, and leaves alone a file you have typed in since; `/diff`
  shows what changed. Undo first, close after: a session you open again starts with an empty `/undo`.
- **Stop it.** Esc stops what it is doing and keeps the work done so far.
- **Steer it.** Type while it works and press Enter: it reads your message at its next step,
  without stopping.
- **Bigger jobs.** `/plan <task>` writes a plan for you to read first; `/go` carries it out.
- **Teach it your project.** `/init` writes a `MINNI.md` notes file it reads every time;
  `/remember <text>` saves a fact for next time. `/init agents` drafts the repo's `AGENTS.md`
  for other coding agents and writes it after your yes.
- **Pick up where you left off.** `minnicode --continue` resumes your last session in this
  folder, on the model it was on (if that provider is no longer set up, or the model is paid,
  it says which model it carries on with instead). If the window was closed in the middle of a
  request, it says at which step and which files had changed by then; type `continue`.
- **Work in another folder.** Ask ("let's work in C:\Apps\my-app", "make a folder called demo and
  work there") or type `/cd <folder>`. The conversation moves with it, and that folder's own
  settings, notes and auto mode apply from then on. A folder your own message names moves at once;
  any other one asks you first, even in auto mode.
- **Your own steps.** Save steps you repeat as a skill, then type `/<name>` to use it (type `/` to
  see them all): see [Skills](#skills).
- **Settings and help.** `/settings` for the model, keys and colours; `/help` lists every
  command.

## Connect other tools (MCP)

MinniCode can also use tools from other apps, such as Notion, GitHub, Jira or a database,
through MCP (the Model Context Protocol). None are set up to begin with.

- **GitHub comes first:** until GitHub is connected, MinniCode asks `Connect GitHub?` when a
  session starts (and once more when a message is about an issue, a PR or GitHub). Enter connects it;
  `Not now` skips the start question for 7 days; `never` stops the question. Once connected it connects at the start of every session, and the model
  uses its tools for GitHub work instead of `gh` or curl. Or connect it yourself: `/mcp add github`. It signs in with your GitHub CLI login (`gh auth login`), or with a
  personal access token you paste once with `/mcp login github`. MinniCode can then read and work on your
  repositories, issues, pull requests and Actions runs, asking before each call.
- **Already use them in another AI tool?** `/mcp` lists the servers set up in Claude Code, Claude
  Desktop, Cursor, VS Code, Windsurf, Gemini CLI and Codex, and `/mcp import <name>` copies one
  over (`/mcp import cursor:<name>` picks one tool's when two use the name differently).
- **Already use plugins in Claude Code?** `/plugins` lists the plugins you installed there, each
  with the skills it would add, its MCP servers and what is never used (hooks and scripts never
  run). `/plugins on <name>` shows the card and asks; after your yes its skills work by `/<name>`
  and its MCP servers join Found in other tools, each imported on its own yes. A session says once
  when a new one is found: `Found 2 plugins you already use in Claude Code: /plugins`. The yes is
  pinned to the plugin's files, so an update turns it off until you look again, and nothing in
  Claude Code's folder is ever changed.
- **Add a plugin.** `/plugins add <git address | folder>` copies one into MinniCode's home and
  shows its card; it stays off until your yes. A git address is cloned by your own git with
  nothing in it able to run, and the plugin's hooks are never copied. `/plugins update <name>`
  fetches it again (a change turns it off until you look again), `/plugins remove <name>`
  deletes only that copy, and `/plugins copy <name>` puts its agents into your library.
- **Browse a list of plugins.** `/plugins browse` shows the lists Claude Code already has on this
  computer, read with no network, and `/plugins list add <git address>` adds another (any repo with
  `.claude-plugin/marketplace.json`). `/plugins add <plugin>@<list>` installs one, at the commit
  the list pins when it pins one. `minnicode -p` and roles get no plugin skills.
- **Otherwise,** add them to your settings file: [MCP servers](#mcp-servers) shows how.

Each time MinniCode wants to use one of these tools, it shows you exactly what it will send and
asks first.

## Help in the chat

Ask the chat about MinniCode itself, in plain words: "how do I change my key", "what is auto mode",
"why did my update fail". It answers from MinniCode's own guides, which come with it and are
searched on your computer, on whatever model you use.

- **Your setup.** It can see MinniCode's version, the provider and model, whether you are signed
  in and which keys are set up, never a key itself.
- **What went wrong.** To read the errors MinniCode recorded on this computer (the ones `minnicode
  diagnose` reads), it asks once: **Let MinniCode's helper read your errors?** **Yes** keeps the
  choice; **Not now** asks again in a later session, never twice in one. Change it any time:
  `/settings`, **Session**, **Read my errors**. Nothing leaves your computer.
- **Feedback.** Start a message with `feedback:` ("feedback: the retry button is hard to find").
  With Read my errors on, MinniCode keeps it in its home folder, in `feedback.jsonl`; it is not
  sent anywhere.
- **Fix things for me: it proposes, you apply.** Once it knows the fix, the chat can show it as a
  card with exactly what would change, every command in full, why, and a warning when a command
  looks destructive or the chat had read text from outside (a web page, a tool's answer). Nothing
  changes until you pick **Apply** (or type `y`); **Dismiss** changes nothing, and the chat hears
  which you chose with your next message. Apply sends the same change your own setting would,
  checked the same way. It may propose a few settings (Start on, Model, Compact at, Reminders,
  Editor). Never keys, the sign-in, auto mode or its own permissions: for those it
  tells you where to go. The first time it has a fix, it asks once: **Let MinniCode's helper
  propose fixes?** **Yes** keeps the choice; **Not now** asks again in a later session. Change it
  in `/settings`, **Session**, **Fix things for me**. A one-shot `minnicode -p` run never proposes
  anything.

## Send a report to Minni

Type `/report` (with your feedback after it, or it asks for some) or run `minnicode report --send`.
MinniCode builds a short report and shows all of it before anything is sent:

- **What it holds.** MinniCode's version, your system (the OS and its release number), how many
  errors of each kind it recorded in the last 7 days, which of the support runbook's known
  problems they match, its own error messages, and for a crash its exception class, the first
  line of its message and where in MinniCode's own code it happened, your feedback, and your
  answer on AI reading (below). With no error, crash or feedback there is nothing to send, and
  MinniCode says so instead of sending.
- **What it never holds.** Keys, passwords (the value after password, pw, passcode and the
  like), tokens, prompts, code, files, the model's replies, test or tool output, the commands
  you or the model ran, paths (relative ones and file names too), URLs, git remotes, your user
  name, the computer's name, a project's name (in angle brackets too), email addresses, dates,
  or numbers of nine digits or more however they are grouped (a card, a phone number): they
  are taken out before you see the preview. Where a crash happened is read from the exception
  itself, and only functions MinniCode's own code defines are named. An error message and a
  crash's message keep only MinniCode's own words: any other word shows as `…`. An error also
  stops at its first line break or at a command's or the model's output, a quoted command cuts
  the rest, and any other quoted value shows as `'...'`. A crash whose class is not Python's,
  MinniCode's or a library MinniCode uses shows as `UnknownError`. **Your feedback is sent as you
  typed it**, minus keys and passwords only: an email for a reply or the file that broke stays.
  The preview says so above it, so read it before you send.
- **AI reading, your choice.** Minni groups reports into counts of each problem. Before the
  preview MinniCode asks **May Minni's AI coding tools read grouped counts that include this
  report?**: Yes or No for this report, or Always or Never. They never read the report itself or
  your feedback. Change it in `/settings`, **Session**, **AI reading of reports**.
- **You decide, line by line.** The report is printed in full, then **Send**, **Leave out lines**
  or **Don't send**; Send asks you to type `send`.
- **Only on your Send.** Nothing is sent on its own: the chat can suggest `/report` but cannot
  send one, and no mode, rule or one-shot run sends one. It goes to minniai.com and nowhere else,
  with no key; a failed send is not kept or tried again.
- **Asked once.** The first time, it asks **Let MinniCode send reports to Minni?** Change it any
  time: `/settings`, **Session**, **Send reports to Minni**.
- **After Send, the id.** The terminal prints the report's id, the day it is deleted, and **If you
  write to us at admin@minniai.com, quote this id.**
- **Yours to delete.** Minni keeps a report 90 days. `/settings`, **Session**, **Reports to Minni**
  lists what Minni holds from you, each with its id, and deletes one or all; a copy of each
  report you sent is in MinniCode's home, `reports/`. The chat can read those copies, never their
  feedback, when Read my errors is on.

Minni's reports endpoint is not switched on yet, so for now a send ends with **Reports are not
available yet.** and nothing is sent or kept; `minnicode report` (a file you attach yourself)
still works.

## MinniCode Pro

MinniCode Pro is our paid plan: models picked by Minni, with no key of your own. Pick it on the
Models screen (`/models`). What it costs and includes is on https://minniai.com/pricing.

## Use Claude on your own Anthropic key

MinniCode can run on Claude with your own Anthropic API key. Anthropic bills your account for
what you use. Create a key at **https://platform.claude.com/settings/keys**, then add it on the
Models screen (`/models`, **Anthropic**).

```
minnicode --provider anthropic --model sonnet     # or /provider anthropic inside a session
```

- **Models:** `sonnet` (default), `opus`, `haiku` and `fable` name the newest of each. `/model`
  lists every Claude model your key can use, with its price where MinniCode knows it.
- **It asks before it spends.** Switching to Claude in a session shows the price and asks first.
- **It stays on the model you picked.** A Claude session never moves to another provider, and
  another provider's session never moves to Claude.
- **Your key goes only to Anthropic**, straight from your computer, and is kept in your system's
  credential store like your other keys. MinniCode does not use an `ANTHROPIC_API_KEY` set for
  another program; for one run, pass `--anthropic-api-key` or set `MINNI_ANTHROPIC_API_KEY`.
- **A Claude plan (Pro, Max or Team) is not an API key.** MinniCode does not run on a Claude
  plan's sign-in. Some plans include monthly API credits, claimed on claude.ai (Settings,
  Billing), which an API key can use. Claude is also available on an OpenRouter key with credit.
- It is not an open model. Open models stay the default.

## Reference

### Install, update and uninstall in detail

**Windows, the one-line install.** The same as on macOS and Linux below: uv (from
astral.sh's own installer when it is not there yet), then MinniCode's wheel from minniai.com,
checked against its published SHA-256 and installed as a uv tool. `minnicode` and `minni` land
in `%USERPROFILE%\.local\bin`, which uv adds to your user PATH. The `minnicode` command exists
only in terminals opened after the install (VS Code needs a full restart to see it). Close every
MinniCode window first: the line refuses to run while one is open, because uv cannot replace a
program that is running on Windows. An older install of `MinniCode.exe` in
`%LOCALAPPDATA%\MinniCode` with no other app beside it is removed, its PATH entry too;
your settings, memory and sign-in stay where they are.

**Moving from the Windows exe.** Up to 0.15.3 the Windows line installed `MinniCode.exe`. Run
`minnicode update` once (from 0.16.0 on, it says so when it starts): it installs uv if needed,
installs this release through uv, checks the new `minnicode` starts and reports the right version,
and only then takes the old folder off your PATH and deletes it once MinniCode exits. If any step
fails, nothing changes and the exe keeps working. An install with another app beside the exe stays as it is.

**macOS and Linux.** What the line does: installs [uv](https://astral.sh/uv) if it is not already on your machine
(uv brings its own Python along, so you do not need one installed either), downloads
MinniCode's wheel from minniai.com, checks it against a published SHA-256, and installs it as
an isolated uv tool. Never `sudo`. `minnicode` and `minni` land in `~/.local/bin`; open a new
terminal if the command is not found right away, so the PATH change takes effect.

**Updates are required.** Each time it starts, MinniCode asks minniai.com for the latest release
(no key, name or account goes with it). When a newer one is out, it installs it and starts the new version
right there, in the same terminal. On Windows the new version runs from a side folder until you
close the window, and the install finishes then. Offline,
MinniCode starts as usual. If the update fails, MinniCode will not start and prints the install
line to run.

```
minnicode update                  # install the latest release, if there is a newer one
minnicode update --check          # only say whether there is one
minnicode update --list           # every release that can be installed, newest first
minnicode update --version 0.24.0 # install exactly that release, newer or older (a rollback)
minnicode diagnose [--days N]     # what went wrong lately, with the fix (nothing is sent)
minnicode report                  # write a file for a support request (nothing is sent)
minnicode report --send           # a report to Minni, shown in full, sent only on your Send
minnicode mcp list [--json]       # your MCP servers for this folder (names, never values)
minnicode uninstall               # remove MinniCode from this computer
```

**Rolling back.** If a release misbehaves, `minnicode update --version <older>` puts the earlier
one back, and `minnicode update` returns to the latest later. 0.24.0 is the oldest offered. Every
earlier release can run a program that a downloaded project names in its git settings
([our notice](https://github.com/MinniAI-com/minnicode-cli/security/advisories/GHSA-6qq3-6j9q-256p)),
so none of them can be installed any more. The install line can pin a release too:
`$env:MINNICODE_VERSION = '0.24.0'; irm https://minniai.com/install | iex` on
Windows, `curl -fsSL https://minniai.com/install | MINNICODE_VERSION=0.24.0 sh`
elsewhere.

**What MinniCode records, and where.** Only on your computer, in MinniCode's home; nothing is
sent to Minni. `logs/events.jsonl` keeps every error MinniCode shows, plus session starts,
update outcomes and too-long recoveries: the time, the version, a kind and a short message,
never a prompt, a reply, code or a key (keys are redacted and your profile folder becomes `~`),
under about 1 MB. `logs/crash-*.txt` are crash reports. `minnicode diagnose` matches the newest
errors against the support runbook and prints each one's fix. `minnicode report` puts the newest of
both, with your version, system, settings and which keys are set, into one file you can read
and attach to a support request. None of it goes to minniai.com on its own: the README's "What
MinniCode sends" lists everything that does.

The update check, at each start and in `minnicode update`, and the download carry the installed
version (`User-Agent: MinniCode/<version>`) and no key, name or account. minniai.com records each one
with your IP address and the approximate location worked out from it: https://minniai.com/privacy.

`minnicode update` asks minniai.com which release is current and, when it is newer, installs it. On Windows it downloads the new wheel, checks it
against the published SHA-256, and installs it as soon as every MinniCode window is closed (uv
cannot replace a running program there); the next launch says whether it worked. On macOS and Linux
it runs the install line. Running the install line yourself also updates. The download and its
checksum both come from minniai.com, and releases are not signed yet.

`minnicode uninstall` removes what the installer put down: the uv tool (on Windows once every
MinniCode window is closed); for an older exe install, the exe, the `minnicode` and `minni`
commands and the PATH entry (the exe itself goes the moment MinniCode exits). It then asks whether
to delete your settings, keys, sessions and memories in `%USERPROFILE%\.minni_code`
(`~/.minni_code`), keeping them unless you say yes. `--purge` deletes them without asking,
`--keep-data` keeps them without asking, `--yes` skips the first question (and keeps your data
unless `--purge` is also given). Your projects, and the `C:\MinniCode` workspace, are never
touched.

### Keys and models in detail

**NVIDIA: free key**, about 40 requests a minute. With only this key MinniCode
runs on Nemotron 3.5 Super VL, with Nemotron 3.5 Lightning behind it. With both keys it goes first. NVIDIA's free endpoints are meant for development, which is what MinniCode does with your code.

**OpenRouter: free, 50 requests a day** (1,000 after a one-time $10 credit). MinniCode then runs
on Nemotron 3.5 Super VL (free), with Nemotron 3.5 Lightning behind it.
With both keys, NVIDIA goes first and OpenRouter takes over when NVIDIA is busy. MinniCode always
shows the model that really answered, on whichever key. One app or bug fix takes roughly 5 to 10 requests.

**Where keys go.** Each key is saved only on your computer, in your system's credential store:
on a Mac the Keychain, which asks you before any program reads the key, MinniCode too, once a
run. If the store cannot save it, the key is not saved. A key must have its provider's exact form
(`nvapi-` and 64 more characters; `sk-or-v1-` and 64 more; `sk-ant-api` and what follows) or it is refused before it is sent. It
is sent only to the provider it belongs to: MinniCode calls NVIDIA,
OpenRouter and Anthropic itself, so Minni never sees, stores or relays your keys. Each is checked once
(NVIDIA with a one-token request). If you already have an OpenRouter key, MinniCode offers NVIDIA
once. For a one-shot run (`minnicode -p ...`) pass `--nvidia-api-key`,
`--openrouter-api-key` or `--anthropic-api-key`, or set `MINNI_NVIDIA_API_KEY` /
`MINNI_OPENROUTER_API_KEY` / `MINNI_ANTHROPIC_API_KEY`.

**A model on your own computer: no key, no limits, nothing leaves it.** Pick "Use a model on this
computer" at first launch (or `/settings`, Local model). **Nothing installed yet? MinniCode sets it
up:** it installs Ollama (on Windows with `winget install Ollama.Ollama`, after you say yes; on
macOS and Linux it opens ollama.com/download), starts it, and offers to download a coding model
that fits your computer (qwen2.5-coder 14b, 9 GB, with 12 GB of video memory or more; 7b, 4.7 GB,
otherwise). Ollama does the download; MinniCode asks it to at `127.0.0.1`. Any Ollama model you
pick is used through a copy named `minnicode-<model>` with a 32k context (16k for the 14b model on
a card under 16 GB, where 32k does not fit and runs slowly), so there is no context setting to
find. Already have a server? MinniCode finds Ollama (port 11434), LM Studio (1234), llama.cpp
(8080) or vLLM (8000) running on this machine, or any OpenAI-compatible server on a port you type,
and lists its models. It talks to it only at `127.0.0.1`, never a name or another machine. A local
session never falls back to NVIDIA or OpenRouter unless you turn that on in `/settings`; a cloud
session keeps your local model as its last resort, so it also answers with no network.

- **Give the model 32k tokens of context or more.** MinniCode's instructions alone are about 6k,
  and Ollama gives a model only 4k on a machine with under 24 GiB of video memory, dropping what
  does not fit without an error. With Ollama, MinniCode's `minnicode-<model>` copy takes care
  of it. With another server, set it there (LM Studio: the model's Context Length; Ollama by
  hand: `OLLAMA_CONTEXT_LENGTH=32768` before it starts). MinniCode asks Ollama the real
  number after the first reply and stops with this fix if it is under 16k.
- **A coding model of 14B or more works best.** Small models choose tools and fill in their
  arguments badly.
- Scripts: `MINNI_LOCAL_PORT=11434 MINNI_LOCAL_MODEL=qwen3-coder:30b minnicode -p ...`.
- The full walkthrough, with model sizes, per-OS context settings and fixes:
  [`docs/LOCAL_MODELS.md`](LOCAL_MODELS.md).

### More everyday details

- **The working root is the project you opened.** MinniCode reads, writes and runs there
  by default, and its tools may also use absolute paths anywhere on your machine
  (your Documents, another project). Off limits everywhere: Windows and Program Files (it may
  look in Program Files to find an installed program, never change it), MinniCode's own
  folders, credential folders such as `.ssh`, `.git/` internals and secrets files. It refuses to START in a drive root, a system folder or your bare profile folder.
- **Model, review and usage.** `/settings` picks the model from the live catalog; `/review`
  reviews your uncommitted changes; `/status` shows the folder, branch, model and usage; `/cost`
  shows tokens used.
- **Only you, at the keyboard.** Commands such as `/remember`, `/instructions`, `/settings`, `/trust`, `/auto`
  and `/mcp add` count only when a person types them in MinniCode. A script that sends them through a pipe
  is told that nothing was changed, and a message from a script or `minnicode -p` cannot change your
  settings, your standing instructions, your allowed commands or a project's notes either. What the model
  saves in such a run is its own note. Reading commands, `/exit` and ordinary tasks work as before. The
  limit: a program that already runs on your computer as you can do what you can do, so a program that
  pretends to be a terminal is not stopped by this.
- **Scripts.** `minnicode -p "fix the failing test" --yes` runs one task and exits; add `--json`
  for a machine-readable result.
- **Your own shell.** `!<command>` runs a command yourself, no model, and hands the output to the
  next question.
- **Run a command from a reply.** When a reply holds a one-line command in a shell block
  (PowerShell or Command Prompt on Windows, a Unix shell on macOS and Linux), a grey line under the
  reply says `/run runs: <the command>`. Type `/run` to run it yourself, the way `!` runs what you
  type: no model and no approval prompt, because typing `/run` is the yes, and the same refusals as
  any command. `/run 2` runs the second when a reply has several. A PowerShell line runs in
  PowerShell (PowerShell 7 when installed, else Windows PowerShell), with no profile loaded.
  Nothing runs until you type it; a command of more than one line is never offered.

### Running from source (developers)

You need Python 3.10 or newer: check with `python3 --version` first, because a Mac's own is often
3.9, and pip then fails with "setup.py not found". `brew install python` or https://python.org has a
newer one. On Ubuntu and Debian, run `sudo apt install python3-venv` before the first line.

In the folder that holds the README, on macOS and Linux:

```
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/minnicode
```

On Windows:

```
python -m venv .venv
.venv\Scripts\pip install -e .
.venv\Scripts\minnicode
```

It works in the folder you start it in, so call it by its full path from another project. It does
the same as the installed command, but never checks for updates. It will:

1. Offer the sign-in on first launch (`k` goes on without an account), then ask for a key if none
   is saved. There is no backend to run: MinniCode calls your provider directly on your own key.
2. Open an interactive prompt. Type a request and press Enter.

Flags (all optional):

| Flag | What it does |
|---|---|
| `-p "task"` / `--prompt` | One-shot mode: run a single task, print the result, exit 0 (done) or 1 (failed). Scriptable. |
| `--yes` | Auto-approve file edits for this run (same as pressing `a` at the first prompt). |
| `--allow-shell` | One-shot only: also run shell commands without asking. Ignored in interactive mode. |
| `--auto` | Start in auto mode for this run: everything but pull requests, merges and a few risky steps runs without asking. `/auto` remembers it for a folder instead. With `"auto_mode_guard": true` in your own `config.json`, auto mode also asks before commands that destroy work (recursive deletes, `git reset --hard`, force pushes and similar). |
| `--continue` | Resume the most recent saved session for this working root. |
| `--resume <id>` | Resume a specific saved session (`/sessions` lists them). |
| `--no-save` | Do not write this session to MinniCode's home. |
| `--json` | One-shot only: print a single JSON object (`ok`, `stopped`, `result`, `usage`, `changed_files`, `session_id`, `provider`, `model`, `calls`, `tool_calls`, `context_tokens`) and nothing else. `stopped` says in plain words why MinniCode ended the run early, and is `null` when the model finished; `provider`/`model` are what the run actually used; `calls` is model round trips, `tool_calls` is tool executions, `context_tokens` is the last call's input size. |
| `--provider`, `--model` | Override the config (see Config file below). |
| `--nvidia-api-key`, `--openrouter-api-key` | Use this key for this run (one-shot runs need one if none is saved). |

Sessions are saved when you send a request and after every step MinniCode takes, so a closed
terminal or a crash loses no more than the command that ran;
`minni --continue` picks up where you left off, always with the current system prompt.

**Approvals.** Each risky step is shown in a box (the file and its numbered diff, or the command) with an arrow-key menu under it: Yes; Yes and don't ask again (all edits this session, or this command in this folder); No, try something else; or No and stop to tell MinniCode what to do instead (Esc). Numbers and the typed answers below work too. File edits start on Yes and are undoable with
`/undo`. A change to the project's notes after a web page starts on No. Anything that runs code, destroys data or leaves the machine -- `run_shell`, `delete_file`,
`git_push`, `pr_create`, `fetch_url` -- starts on No (in a script, the typed prompt reads `[y/N]`): a bare Enter
declines, so a keystroke meant for the previous prompt cannot approve a command. A shell command's
prompt also offers `s`, always allow: MinniCode shows the rule it would save (`pytest` for
`pytest -q tests/`, `git status` for `git status -s`; the exact command for every program
MinniCode has no list of common options for), asks once more, and from then on that command runs
without asking in this folder, also with more words or a common option. An option that is not on
the list asks, and so does a path outside the project. Rules live in
your own config, never in the project; they never cover a chain (`&&`, `;`, `|`) or get past the
shell check, and `/settings`, Allowed commands, removes them. Keys typed before the
prompt appeared are discarded. Lines are shown wrapped, never cut off at the side. A long change
shows its first 40 lines (fewer in a small window) and says how many more there are: choose **Show it
all first**, or type `v`, to see every line before you answer. There is a warning when a line runs
past the terminal or hides code behind a run of whitespace, and every preview is stripped of terminal
control characters before it is printed. In `-p --json` mode nothing is ever approved: a tool that
would need an answer is declined instead of blocking on a stdin nobody is watching. The model is
told that nobody was there to ask. After three such answers in a row for one tool, that tool is
switched off for the rest of the run, so the model finishes with the others.

**When the model disappears.** Free catalogs retire ids without notice. If the configured model
answers 404, MinniCode switches once per session to the next free model of the same provider
and says so; `/model default` goes back. Before that, MinniCode has already tried every model
of both your keys, so a busy model rarely reaches you at all.

**Switching by asking.** Say "switch to DeepSeek" in the chat and MinniCode switches the way
`/model` does: one match switches, several are listed to choose from, and a paid model asks you
first. It never switches on its own.

**Everything MinniCode remembers lives in its own home in your user profile, never inside your
project** (settings `config.json`, an optional `.env`, `sessions/`,
prompt `history`, user memory `MINNI.md`, the day's request count, and saved memories per
project). Your NVIDIA, OpenRouter and Anthropic keys are in your system's credential store (Windows
Credential Manager, the macOS Keychain, the Linux Secret Service), not in a file. See "Where MinniCode keeps its state"
below for the full layout. Delete the home folder and every trace is gone. The agent's own
tools cannot see into a path literally named `.minni_code`, inside your project or anywhere
else: `fs.RESERVED_DIRS` refuses every read/write/list, search skips it, the shell gate refuses
any command naming it, `git_commit` never stages it, and its own `.gitignore` (`*`) keeps a
stray `git add -A` from sweeping it into a commit.

### Where MinniCode keeps its state

MinniCode never stores its own state in a project. Its own home, inside the workspace, is
`%USERPROFILE%\.minni_code` (`MINNI_CODE_HOME` overrides this, used by tests and portable
installs):

```
%USERPROFILE%\.minni_code\config.json              user settings (your keys are in Credential Manager)
%USERPROFILE%\.minni_code\.env                      optional MINNI_* overrides
%USERPROFILE%\.minni_code\history                   prompt history
%USERPROFILE%\.minni_code\sessions\<id>.json        saved sessions
%USERPROFILE%\.minni_code\requests_today.json       today's model requests per key (a hash, never the key)
%USERPROFILE%\.minni_code\logs\events.jsonl          errors and events, local only (minnicode report bundles them)
%USERPROFILE%\.minni_code\model_limits.json         each model's context window and reply cap, learned or from OpenRouter's catalog
%USERPROFILE%\.minni_code\logs\crash-*.txt          crash reports (keys redacted), newest 20
%USERPROFILE%\.minni_code\reports\<id>.json         a copy of each report you sent to Minni (/report)
%USERPROFILE%\.minni_code\logs\mcp-<server>.log     what an MCP server printed (keys redacted)
%USERPROFILE%\.minni_code\mcp\cache\<server>.json   each MCP server's saved tool list
%USERPROFILE%\.minni_code\mcp\tokens.json          MCP sign-ins, only where no credential store exists
%USERPROFILE%\.minni_code\MINNI.md                  your own user memory, across projects
%USERPROFILE%\.minni_code\memory\                  user-scope saved memories (every project):
                                                    AlwaysOnMemory.md + OnDemandMemory\
%USERPROFILE%\.minni_code\projects\<slug>\memory\   project-scope saved memories, same shape
%USERPROFILE%\.minni_code\projects\<slug>\notes\    the terminal's MINNI.md for that project, and its split
```

The home folder gets an owner-only ACL the first time it is created. `<slug>` is a readable version
of the project's real path plus a short hash, so two different-looking paths to the same folder
never collide. For its own bookkeeping the terminal writes into a project only `.minnicode.json`
(when you save a setting for that folder) and, for `/worktree`, git worktrees under
`.minnicode/worktrees/`. Everything else in a project changes only through the tools and their
approvals.

### The prompt

Up/Down walks the history (persisted in MinniCode's home, `history`). Typing `/` opens a menu of
the commands and your skills, each with a one-line description; keep typing to narrow it, Up/Down
or Tab to move, Enter to fill one in (a second Enter sends) and Esc to close it. Alt+Enter
inserts a newline and a line ending in `\` continues on the next one. A `working...`
spinner shows until the first token or tool call arrives (Esc stops the turn); after each turn the CLI prints the
tokens used, the current context size, and a `changed: a.py, b.py` line for anything it wrote
(`/undo` reverts, `/diff` shows). `!<command>` runs a shell command yourself, no model and no
approval prompt, and hands the output to the model as context for your next question.

### In-session commands

| Command | What it does |
|---|---|
| `/init` | explore the project and write (or update) the `MINNI.md` memory file |
| `/init agents` | draft the repo's `AGENTS.md` for other agents; written after your yes |
| `/review` | have the model review the uncommitted diff, new files this session made included, read-only |
| `/memory [name]` | show the project/local memory files and the saved-memory index; `/memory <name>` shows that one saved memory |
| `/memory apply [--write]` | split `MINNI.md` into a short always-loaded core plus modules in `.minnicode/OnDemandMemory/` that load only when a task needs them; a dry run unless `--write`, which asks first, archives the original to `.minnicode/archive/`, and `/undo` reverts |
| `/memory restore` | put back the archived `MINNI.md` from before a split; asks first and names what it keeps: a module you edited or added since the split is kept, never deleted |
| `/memory doctor` | audit the project memory: budget, volatile text in the always-loaded part, drift since MinniCode last wrote it, secrets |
| `/remember [kind] <text>` | plain text or `note`: save a memory (see Saved memories below); `gotcha`/`rule`/`next`/`command`: append to a section of `MINNI.md` (after a split, gotchas and next steps go to their module); enforceable rules also become config |
| `/remember local <text>` | save under Notes in `MINNI.local.md` instead: this machine only, never committed, never enforced |
| `/forget <name>` | delete a saved memory and rebuild the index |
| `/reflect` | one reusable note about the task just finished, saved if offered |
| `/status` | root, memory file, test command, branch, git status, provider/model, approvals, session usage, undo depth, current todos |
| `/diff [path]` | unstaged git diff |
| `/undo` | put back every file the agent changed in its last turn (no git needed); repeat to go further back. After a request you stopped before it changed a file, it names the one before and asks first. A session opened again (`--continue`, `/cd`) starts with nothing to take back. A file that changed since, by you or by a program, stays as it is and is named; `/undo force` puts that one back too, after keeping a copy of it in MinniCode's home and printing where. In a project with git this covers what a command or an MCP tool changed: a line after each one names the files, text you had not committed included. Whatever such a file held until `/undo` is kept for 30 days, in a folder it names. Not covered, and said: a folder with no git, files git ignores or outside the folder, files over 5 MB, secrets files, git's own steps, and a program left running |
| `/test` | run the project's configured `test_command` (see Config file) |
| `/plan <task>` | ask for a numbered plan only, tools disabled; `/go` then executes it |
| `/clear` | forget the conversation, keep the session open |
| `/compact` | summarize older turns now instead of waiting for the size threshold |
| `/cost` | tokens used this session (plus cached input tokens, when the provider reports them) |
| `/usage` | tokens this session, plus your OpenRouter day count when known |
| `/topup` | open minniai.com/account in your browser to buy MinniCode Pro top-up credit |
| `/star` | open MinniCode's GitHub page in your browser, where you can star it |
| `/models` | the Models screen (keys, a local model, Start on); `/models list` prints the live catalog (no key sent) |
| `/model <words\|id\|default>` | switch model; a word searches: `/model deepseek`; a paid one asks first |
| `/provider <name>` | `openrouter` (default `nvidia/nemotron-3.5-super-vl:free`, 50 a day free), `nvidia` (default `nvidia/nemotron-3.5-super-vl-120b-a12b`, free key), `anthropic` (Claude on your own Anthropic key, paid per use, models `sonnet`, `opus`, `haiku`, `fable`; see "Use Claude on your own Anthropic key" above) or `local` (the model on this computer set up in `/settings`; it never falls back to the cloud unless you turned that on). Switches to that provider's default model; needs that provider's key. MinniCode calls that provider directly on your own key, and still falls back to your other free key's models if this one fails (never to or from `anthropic`). Session-only, like `/model`; never persisted. |
| `/sessions` | recent saved sessions and how to resume them |
| `/trust` | Enable the execution keys this project's `.minnicode.json` asks for (`test_command`, `auto_approve_commands`, `auto_approve_edits`, `auto_approve_all`, `mcp_servers`), after showing them and asking. Until then those keys are ignored: a repo you just cloned cannot hand itself a command that runs without a prompt. Trust is bound to the file's exact contents, so any later edit needs a fresh `/trust`. |
| `/mcp` | your MCP servers (and other AI tools'), where each is configured, its state and tool count; `/mcp start\|stop\|tools <server>`, `/mcp login\|logout <server>` (browser sign-in), `/mcp import <name>` (copy one from another tool). See MCP servers below. |
| `/auto` | Turn auto mode on or off for this folder (`/auto on`, `/auto off`, or just `/auto` to switch). In auto mode everything runs without asking except a pull request or a merge (`pr_create`, `gh pr create`, `gh pr merge`, `git merge`), a `git pull`, a command that prints a saved sign-in, an install forced into the system's Python (`--break-system-packages` with pip or uv, or the same setting as a variable) or made there as administrator (`sudo pip install`, `sudo uv pip install --system`), a change that turns off that Python's guard for good (`pip config set global.break-system-packages true`, or the same setting written into pip's or uv's settings file; a normal install in a project's own environment runs), a file written where other programs run or read it outside the project (`~/.zshrc`, a hidden folder of your home, `~/Library`), a script on a web page that is not on this computer, an upload or a new site in the browser, a move to a folder you did not name, some changes to how MinniCode works, and saving a memory or changing the project's notes (`MINNI.md`) once the session has read a web page, a search or an MCP server. A repo's own `AGENTS.md` or `CLAUDE.md` is followed only after a yes, asked again when it changes. Remembered in MinniCode's home `config.json` for this folder; also a row in `/settings` > Project. The first session in a folder asks once (Yes is the default) and saves the answer. |
| `/attach <path>` | Attach a file, image or video to your next message; dragging one into the terminal does the same. A model that can see images gets the picture, others its name; a video goes as 6 frames (needs ffmpeg). |
| `/paste` | Attach the image on the clipboard (Alt+V at the prompt types `[Image #1]`). |
| `/settings` | arrow-key menu (Up/Down, Enter, Esc, type to filter): model from every NVIDIA and OpenRouter model, with Claude and the local model when set up (each with its price per 1M tokens and context window, free first; a paid one asks before the switch; `/model <id>` still takes any id), what every session starts on (Start on), compaction threshold, reminder interval, test command, session saving, auto mode, your NVIDIA, OpenRouter and Anthropic keys and the local model. Changes apply immediately; the model lasts for this session only, everything else is saved to MinniCode's home, `config.json` (the test command goes to the project's `.minnicode.json`). Falls back to a numbered list when there is no terminal. |
| `/skills` | Your skills and this project's, where each comes from, its trigger words, and any that are skipped or shadowed. `/<name> [task]` uses one. See Skills below. |
| `/instructions` | What shapes MinniCode here: each part of its identity and whether it is MinniCode's, yours or this project's, the always-loaded cost per turn, what changed this session (`/instructions undo` puts the last back), your skills, and this repo's text waiting for your yes. See Make it yours below. |
| `/report [feedback]` | A report to Minni of this computer's recent errors and your feedback, scrubbed, shown in full and sent only on your Send. See "Send a report to Minni" above. |
| `/cd [folder]` | work in another folder with this conversation, as if started there (its own settings and notes); no folder says where it works now. Terminal only. |
| `/run [n]` | run the last reply's one-line command yourself (the nth of several); terminal only |
| `/memory archived` | the saved memories put away as unused, about deleted files or naming a command that no longer runs, each with its reason; `/forget <name>` deletes one (see Saved memories below) |
| `/memory keep <name>` | bring a put-away memory back for good, or mark a saved one so it is never put away |
| `/memory triggers <name> [words, words \| --derived]` | show the words that bring a saved memory up in your message, or set them (commas between triggers); `--derived` goes back to the ones worked out from its name and description (see Saved memories below) |
| `/help`, `/exit` | |

If a turn fails with a provider 404, the model id was probably retired from the free catalog (they
rotate often): the CLI prints a hint, `/models` shows what is live, `/model default` resets.

### Helpers

On any provider MinniCode can hand a read-only task (find where something is done, summarize a folder) to a helper with its own conversation using `delegate_task`, and keep only the helper's answer, which saves context on big searches. The helper can only read: it cannot change files, run commands or start another helper, so it never asks for approval; its tokens count in `/cost`.

### Memory (how the system prompt is built)

MinniCode's own agent files follow the MinniMemory interface (`src/minni_code/memory/`). The system prompt holds no live facts, so model switches, git
changes and compactions leave it byte-identical and the cached prefix holds; it is rebuilt only
when what it holds changes (a memory write, a new test command). It is assembled from these
layers:

1. **AlwaysOnMemory** (`src/minni_code/memory/AlwaysOnMemory.md`): identity, hard boundary, what
   MinniCode knows and does not know, tone, the interface's token-discipline rules (rendered
   from the interface, never typed by hand) and the OnDemandMemory list. Identical every session.
2. **User memory** (MinniCode's home, `MINNI.md`, optional): your own preferences across projects.
3. **Saved memories** (MinniCode's home, `projects/<slug>/memory/`, optional, only when at least
   one exists): one line for each memory you saved or asked for, in your words. See Saved memories
   below.
4. **Project memory** (`MINNI.md` for this project in MinniCode's home, `projects/<slug>/notes/`):
   the template below, written by `/init` and extended by `/remember`. The terminal never writes it
   into the project, and the split's `.minnicode/` folder sits beside it in the home. After a split
   (`/memory apply --write`) the prompt carries only
   the core and the OnDemandMemory list. Your message brings the sections of the other files that it
   needs, at most two, found by your words in their text, headings and trigger words. Steps come
   together, and when they are too long the model is told to open them first, with
   `recall_memory("<name>")`. A topic file you add yourself
   to `.minnicode/OnDemandMemory/` is adopted on the next `/memory apply --write` when it is listed
   in that folder's `README.md`. When the core is over budget or holds volatile text, MinniCode
   says once per conversation that `/memory apply` would help; it never splits on its own. With no
   `MINNI.md`, MinniCode reads `AGENTS.md` (else `CLAUDE.md`) as project memory, whole when it takes
   up to a tenth of the model's context (about 50,000 characters for a model with 128,000 tokens).
   Of a longer one it loads the first sections and reads the others when it needs them. Its memory
   commands never write the file, honoring a minnimemory manifest's modules if there is one; `/remember`
   asks before it creates a `MINNI.md` there, since from then on `MINNI.md` is what loads. A memory
   file or module reached through a symlink or junction is refused. When something looks wrong, the
   support runbook, `docs/SUPPORT.md`, lists each message with its cause and fix.
5. **Project memory, local** (`MINNI.local.md`, optional): the same idea as Claude Code's
   `CLAUDE.local.md`. Notes for this machine only, never committed. `/init` (and `/remember
   local`) append the local file's name to `.git/info/exclude` the first time they see it, so a
   hand `git add -A` never sweeps it into a commit; that never creates `.git` or `.git/info`
   itself. `/remember local <text>` writes here instead of `MINNI.md`, under Notes, and is never
   turned into an enforced rule the way `/remember rule`/`/remember always run ...` are, it is
   scratch space, not project policy. Loaded right after project memory. A long `MINNI.md` or
   `MINNI.local.md` follows the rule of `AGENTS.md` above: whole when the model has room, else its
   first sections, and the model reads the others when it needs them.
6. **Tests**: the configured test command and the instruction to run it.

**ENVIRONMENT** is not in the system prompt. It is the conversation's first message, fenced as
`=== ENVIRONMENT ===`: root, branch, git status, provider/model, date, memory file state (both
`MINNI.md` and `MINNI.local.md`, present/absent), saved-memory count, test command, protected
paths. `/model`, `/provider`, `/settings` and `/clear` add a fresh one when a fact changed, and a
compaction puts it back if the summary swallowed it.

**OnDemandMemory.** MinniCode's detailed rules (editing, git, boundaries, memory writing,
research, running what it builds) live in `src/minni_code/memory/OnDemandMemory/` and load only when the work needs them:
once per session, attached to the first tool result or message that triggers them (the table is
in that folder's `README.md`). A delivered file survives tool-result eviction and comes back
after a compaction drops it.

Standing rules are also re-surfaced as a short reminder every `reminder_every` tool turns
(default 12; 0 disables), because instruction adherence measurably decays within a session.
After a compaction the memory is re-injected with the system prompt.

`thinking` (`/settings` > Session > Thinking) says whether an NVIDIA or OpenRouter model
thinks before it answers: `off` (the default, fastest), `auto` (when it plans a message and
after a round whose tools all failed) or `on` (every step, slower). Claude decides for itself.

**Nested `MINNI.md`.** Claude Code loads a subdirectory's `CLAUDE.md` the first time a file in
that directory is read or edited; MinniCode does the same. Touching a file with `read_file`,
`file_outline`, `edit_file`, `write_file`, `multi_edit`, `replace_lines`, `move_file`, `delete_file` or `list_dir`
loads every `MINNI.md` in that file's parent directories (nearest first, not the root's own,
capped at 4,000 chars each) and attaches it to that tool's result, once per session per file
(again after `/clear`). It never touches the system prompt itself, so this stays out of the
cached prefix.

### Saved memories

Two scopes, one shape: `project` memories live under `projects\<slug>\memory\` and load in that
project only; `user` memories live under `memory\` in the home and load in every project. The
model picks the scope with `save_memory(scope="user")`; you do it with `/remember user <text>`.
When you ask the model to remember something and it ends its turn with nothing saved, MinniCode
asks it once more, and says "Nothing new was saved." when there is still nothing. That line comes
from what the save tools did, never from the model's reply.

**New sessions see your words, not the model's.** When you ask MinniCode to remember something, for example
"remember that I prefer tabs", the note gets its name and its one line from the sentence you typed (its
first sentence, up to 120 characters).
That line is what later sessions see. The model still writes the text of the note, and only that. A
sentence about you ("I prefer tabs", "my name is ...") is kept for every project unless you name this
one. What the model saves without such a sentence is only counted for later sessions: `search_memory`
finds it, marked as the model's, and nothing of it stands in a prompt before that, not even its name.
In a short message (up to three lines, about 300 characters) the request counts wherever a sentence, or a
part after a comma or "and", starts with it: "fix this, and remember that we use pnpm" keeps "we use pnpm".
"Use pnpm. Remember that for next time." keeps both sentences. A question does not count, and neither does a
text you paste, a file or a web page: in a longer message, or one with a heading, a list, a quote or a line
that ends in a colon above the request, only a first line that starts with the request counts. MinniCode says
on the screen which of the two a save
was: `Remembered for you: ...`, or `MinniCode's own note for you: ...`. `/memory` says it for every
note: "in your own words", or "by the model, only found by a search". Notes saved before 0.26.0 are shown
as before. `/forget <name>` removes one you do not want there.

Each scope has an `AlwaysOnMemory.md` index and an `OnDemandMemory\` folder of one file per memory.

The MinniMemoryMCP layout applied to MinniCode itself, so the model can save a durable fact in
one session and recall it in a later one:

```
<home>\projects\<slug>\memory\AlwaysOnMemory.md          the index: what later sessions see, one line each
<home>\projects\<slug>\memory\OnDemandMemory\<slug>.md   one memory per file, read on demand
```

Two tools (`src/minni_code/memory/memorydir.py`, `src/minni_code/tools/memory_tools.py`): `recall_memory(name)`
reads one memory's file verbatim, runs without approval. `save_memory(name, description, type,
content, triggers=None)` writes or updates one without a question, and prints one line for you (scope
user, every project) or for this project, with `/forget <name>` to remove it. MinniCode saves on its own as it works: your preferences and
corrections for you, facts it had to find out about the project for the project. Once a
session, after a turn that did real work in a project with fewer than three saved memories,
it is asked to save what it found out (one extra model request). One exception:
once the conversation has read a web page, a search or an MCP server, a save asks first,
even after `a`, with all its fields and the whole content shown, because a page could ask for a
memory that later sessions would read. A change to the project's notes (`MINNI.md`) asks then too.
This holds in auto mode too, and `/clear` ends it. A script or a command that finds the file by
itself is not seen. `name` is a slug (lowercase
letters, digits, hyphens, up to 48 chars); `type` is one of `note`, `feedback`, `project`,
`reference`, `user`; content is capped at 4,000 chars, the description at 120. The index is never
hand-edited: it is rewritten from the on-demand files on every save or forget, so it can never
drift from what is actually on disk, and it is capped the same way project memory is (200 lines /
25,000 chars) when it is loaded into the prompt. `AlwaysOnMemory.md` here (the index) is a
different file from the packaged `src/minni_code/memory/AlwaysOnMemory.md` (MinniCode's own identity and rules);
they share a name because both are "always loaded" by the same convention.

**Where each memory came from.** MinniCode, never the model, adds a few lines to each saved
memory's file. How many is yours to choose, asked once at your first session and changed in
/settings > Session > Memory sources:

| Memory sources | Lines on each memory | Cost when a memory is recalled |
|---|---|---|
| Trimmed (default) | `saved` (when, UTC), `by` (`you` for /remember, `model` for save_memory), `session`, `outside`, `said` | about 30 tokens, and your sentence |
| Full | Trimmed, plus `model` (the one that answered) and `first_saved` | about 55 tokens |
| Off | only `outside` and `said` | about 4, and your sentence |

`outside: yes` means the conversation had read a web page, a search, an MCP server or MinniCode's
records before the save. It stays at every level, and a later save by the model keeps it; only
your own /remember clears it. When the model recalls a memory that is marked, or was saved more
than 30 days ago, MinniCode adds one line after it saying to check it, or to treat it as untrusted
and ask you first. `said` is on every memory the model saves: the sentence you typed that asked for it,
or `-` when there was none. It decides what later sessions see (above), so it stays at every level.
`/memory` shows each memory's age and source. A memory saved without these lines reads "source unknown"
and counts as yours (below): it gains the lines the next time you save it.

**Upkeep: memories this project no longer uses are put away.** MinniCode counts each new session of
a project and each time the model recalls a saved memory, in a small `usage.json` beside the
memories (names, counts and dates, never a memory's text; a resume and a `-p` run count nothing).
`/memory` shows each memory's use (`used 7 times, last 2 sessions ago`, or `never used`) and marks
one whose files are gone. At the start of a new session, before its prompt is built and with no
model call, a project memory the model saved is put away when every file path it names under the
project is gone; when it names, word for word, a command that passed in a saved session and has
since been unable to run in 2 sessions (not found, or pytest's wrong usage; a failing test or any
other exit never counts); or when it is over 30 days old and was not recalled in the last 30
sessions; at most 5 a session, oldest first. Put away means moved to `OnDemandMemory/.archived/`,
out of the index; nothing is deleted and its text is not changed. One line says so: `Put away 2
memories this project no longer uses: /memory archived`. Never put away: a memory you saved with
`/remember`, one in your own words ("remember that ..."), one marked keep, a memory whose index line is the whole fact, and anything in the user
tier. `/memory archived` lists them with the reason, `/memory keep <name>` brings one back for good
(or marks a saved one so it never moves), and `/forget <name>` deletes one. The model cannot save a
new memory under a put-away name: only you bring it back. /settings > Session > Memory upkeep turns
it off (on by default); off, nothing moves and the counts are still kept.
`scripts/measure/memory_use.py` prints each project's counts, and from the saved sessions what
corrections did: the memories a correction named, how many the model saved again, and how many of
yours it told you about; and how many were put away and brought back for each reason.

**A memory you saved comes up on its own.** When your message holds a saved memory's trigger words,
MinniCode attaches that memory to the message, with no model call: `(delivered memory:
deploy-day)`. Only memories you saved yourself (`/remember`); a memory the model saved is never
delivered, whatever it read. The model can still recall those by name. At most 2 a message and 5 a
session, each memory once; `/clear` starts the count again. A trigger fires when the start of your
message (its first 2,000 characters) holds all of its words, so a long pasted log or a diff after
your words does not bring memories up. It needs two real words: short and common words (CI, UI, DB,
"the") do not count, so `ci setup` is one word and never fires; write `ci setup steps`. A memory
you saved without triggers gets them worked out from its name and description, and saving says
which: `Delivered when you mention: run ruff, ruff before`. With /settings > Memory sources set to
Off, MinniCode does not record who saved a memory, so a memory saved then is never delivered, and
saving says so. MinniCode signs every memory file it writes; a file changed outside MinniCode (by
hand, or by a program) is neither delivered nor listed for the model until you save it again, and a
new session names it: `Left out of memory: deploy-day. ...` `/memory triggers <name>` shows them,
`/memory triggers <name> lint check, ruff format` sets your own, and `/memory` lists each memory's
triggers and how often it was delivered, marking one that came up in 8 or more of the last 30
sessions so you can narrow it. /settings > Session > Memory delivery is `mine` (the default) or
`off`.

**A long memory index is searched.** When a project's or your own saved memories pass half the
index's limit (100 lines or 12,500 characters), the model sees a subset and one line saying how
many more are saved, and finds the rest with `search_memory`, which ranks every memory by the
words of its name, description, triggers and text, on your computer with no model call. The
subset holds the memories you saved and the ones you kept first, then the most used, then the
newest. It is chosen again only when a memory is added, removed or put away, so the prompt stays
the same between chats and the provider's cache still works. A search hit counts as use for
memory upkeep.

**Memory capture (trial): proposed memories from your earlier sessions.** The first time you start
MinniCode with it, a question asks whether to try it; "Not now" is the default, and your answer
stays until you change it in /settings > Session > Memory capture. When it is on, the start of a
new session reads up to 2 earlier sessions of the project that have been idle for an hour and
proposes up to 3 memories from each: a test, lint or build command that passed in two sessions that
edited different files ("Tests passed with `pytest -q`, last on 2026-12-15."), a file you edited,
or a sentence you wrote that reads as a standing wish ("Always run the linter before you commit.").
No model call, and nothing from a model or a command's output is kept: each memory is a fixed
template. A session that read the web, an MCP result or another outside text and a `-p` run's
are never read. One line names what was proposed: `Memory capture (trial)
proposed 2 memories from earlier sessions: ...`. Nothing enters your memory until you accept it:
accepted, it is saved as captured (`via: capture`, its index line ending "(captured)"), kept, and
never delivered on trigger words. Dropped, it is not proposed again for 30 days. A proposal nobody
answers goes after 30 days. Proposals are kept in `OnDemandMemory/.proposed/`, outside the index,
so they never change a prompt. A file in `.proposed/` that MinniCode did not write as it is (a
program or a hand edit) is never listed as a proposal: it is named as left out, with only Drop.

**A correction updates the memory it corrects.** When your message reads as a correction ("no, the
package manager is pnpm now") and shares words with a saved memory, the model gets a short note
naming that memory and a dim line says `(a saved memory may be out of date: package-manager)`. If
your message does correct it, the model saves it again under the same name; if not, it ignores the
note. A memory you saved with `/remember`, or one in your own words, is never rewritten: the model tells
you, and you ask it to remember the new fact or edit it. Of a note the model saved on its own
it is told only that there is one and that a search finds it. The note carries names only, never a memory's text, names each memory once a session,
costs no request. It is a guess from words, made on purpose to
stay quiet when unsure: a message about the present moment ("don't push yet", "not now", "wait
until I say") gets no note; the project folder's own name is not a shared word; a match needs a
word of the memory's name or triggers, or three shared words; and a second memory that shares only
what a closer one shares is not named. A correction in other words gets no note, and nothing
happens.

**What the model's save cannot do.** Two rules are MinniCode's, not advice to the model, and
each is a refusal the model reads, never a question to you, with every file left as it was:

- **A memory you saved is yours.** `save_memory` over a memory saved `by: you` (`/remember`) is
  refused: `not saved: <name> (for this project) is a memory the person saved, so only they change
  it. ...`. The model tells you what it would change; you save it again with `/remember <name>:
  <text>`. A memory with no `by` line (saved by an older MinniCode, or while Memory sources was Off)
  counts as yours too, so upkeep never puts it away and the model cannot rewrite it. One exception:
  while Memory sources is Off no save records who made it, so there a memory with no `by` line can
  be updated by the model, and one marked `by: you` is still refused. Your own saves replace
  any memory. The same holds for a memory in your own words: only a new "remember that ..." from you
  replaces it, and only when it is about the same thing.
- **One name, one tier.** `save_memory` under a name that is saved only in the other tier
  (for this project, or about you) is refused: `not saved: a memory named <name> already
  exists about you, for every project. To update that one, save it with scope "user"; for a
  different fact, use another name.`. Otherwise a correction could leave a stale original
  beside a new copy. You may still keep one name in both tiers on purpose with `/remember`;
  `recall_memory` then reads the project's, and the model may update the one it saved.

`/remember` routes by kind:

| Text | Where it lands |
|---|---|
| plain text, or `note <text>` | a saved memory: `type: note`, description from the first sentence, slug from `<slug>: text` if given, else derived from the first few words |
| `gotcha`, `rule`, `next`, `command` `<text>` | a section of `MINNI.md`; an enforceable shape ("never touch legacy/", "always run pytest -q") also becomes config |
| `local <text>` | `MINNI.local.md` |

A note's text can still carry an enforceable shape even though it saves a memory instead of
appending to `MINNI.md`: `/remember never touch legacy/` both saves a memory and adds the
protected path. `/forget <name>` deletes a memory and rebuilds the index; there is no tool for
this, it is user-only. `/memory` (no argument) shows the project/local memory files and the
saved-memory index; `/memory <name>` shows one memory's file verbatim. `/status` reports the
count.

Like project memory, a saved memory's provenance is honest in the prompt: "may have been written
by you in an earlier session," never presented as the user's own instructions.

### Config file and project memory

Two optional JSON files, read at startup: `.minnicode.json` in the working root, then
`config.json` in MinniCode's home (project file wins; CLI flags and `MINNI_*` env vars beat both).

**Keys, the local model and the memory path are user-only** and are ignored if they appear in
a project's `.minnicode.json`: `nvidia_api_key`, `openrouter_api_key`, `anthropic_api_key`, `local_port`,
`local_model`, `local_cloud_fallback`, `start_provider`, `claude_effort` and `user_memory_path` (and the retired
`backend_url`, `api_key`, `trusted_backend_hosts`). A project file travels with a repository, and
none of those should be decided by a repository you just cloned. Tools also
refuse to write `.minnicode.json` at all, so the agent cannot grant itself unattended commands by
editing its own settings. Environment variables come from `.env` in MinniCode's home and nowhere
else, never from the directory you happen to launch `minni` in.

**What MinniCode starts on is your choice.** When you have more than one way to run set up (a
local model, an NVIDIA key, an OpenRouter key, an Anthropic key), MinniCode asks once
which every session should start on, and saves it as `start_provider` in your own `config.json`;
the Models screen's **Start on** (`/models`) changes it, and the first one set up there becomes it. Until you
choose, the order is: a local model, NVIDIA, OpenRouter, Anthropic. On the `anthropic` provider,
`claude_effort` in your `config.json` (`low`, `medium`, `high`, `xhigh` or `max`) sets how hard
Claude thinks on every step; the default is `medium`. The session
report (`scripts/measure/session_cost.py`) shows those thinking tokens as reasoning tokens. If your choice stops being set
up (a key removed), MinniCode starts on the next one and says so. It starts on that provider's
default model; `/model` and `/provider` change the running session only, and `provider` and
`model` are never read from `config.json`.
**A project's `.minnicode.json` cannot choose the provider or model**: a repo
you clone must not move you from your local model or Claude onto the cloud. If it asks for one,
MinniCode says so once ("this project asks for openrouter; you start on local") and you can
switch with `/provider`. A flag or `MINNI_PROVIDER`/`MINNI_MODEL` you set yourself still does.

```json
{
  "auto_approve_edits": false,
  "test_command": "python -m pytest -q",
  "memory_file": "MINNI.md",
  "auto_approve_commands": ["python -m pytest", "ruff check"],
  "compact_at_tokens": 600000,
  "theme": "nebula",
  "save_sessions": true,
  "protected_paths": ["legacy/**", "config/prod.yaml"],
  "reminder_every": 12,
  "thinking": "off",
  "evict_tool_results_over": 2500,
  "evict_in_turn_after": 2,
  "max_tokens": 16384,
  "daily_request_limit": 50
}
```

- `test_command` goes into the system prompt with an instruction to run it after code changes;
  `/test` runs it directly, and the model's `run_tests` tool runs it without asking and returns
  only the summary and the failures (pytest-aware), not the whole log.
- `auto_approve_commands`: these shell commands run without an approval prompt (your test and
  lint commands), also with more words and common options for well-known programs, in the
  project's own folder; everything else still asks.
- `compact_at_tokens`: the session summarizes older turns once the measured context reaches this
  many tokens (default 600000), or the history's estimated size does when the provider reports no
  usage at all. When MinniCode knows the model's window (learned from a provider's "too long"
  message, or from OpenRouter's public catalog, read without a key at most once a day) it
  compacts earlier if 75% of the window minus `max_tokens` is lower, never below 5,000, and
  caps `max_tokens` to the model's reply limit. `/status` shows both. A request the model still
  refuses as too long is summarized once and retried; 0 turns size compaction off.
- `evict_in_turn_after`: inside one long message, once the context passes half of
  `compact_at_tokens`, every result over `evict_tool_results_over` characters outside the newest
  this-many tool rounds is stubbed the same way, all at once (default 2; 0 disables). One big
  drop keeps the provider's cached prefix whole for many calls after it. A long message whose
  context still passes `compact_at_tokens` is also summarized between rounds, keeping the newest
  rounds and your request word for word.
- `daily_request_limit`: how many free-model requests your OpenRouter key gets a day (50 on an
  unfunded key, 1000 after a one-time $10 credit). MinniCode counts the requests OpenRouter
  answers on this computer and shows the count in the status bar and `/status`. The status bar also shows this session's tokens; MinniCode warns once when you get close to a limit and says how to keep working (`/provider`). Without an
  NVIDIA key it warns once at 80% and stops a long task at a checkpoint near 90%; with one there
  is no wall to stop at, since MinniCode moves to NVIDIA when OpenRouter's day is spent. When OpenRouter says the key is spent, MinniCode says so at once with the reset time
  instead of retrying. 0 turns the count off. When you save the key, and once a day after,
  MinniCode asks OpenRouter what the key's day is and counts against that number instead. A key
  whose account bought credits is not held to the free models' 20 requests a minute on a paid
  model.
- `evict_tool_results_over`: a tool result from a turn that has already ended, longer than this
  many characters, is replaced with a one-line stub naming the tool and its main argument before
  the next model call (default 2500; 0 disables). Every model call resends the whole history,
  so a large `read_file` or `search_files` result nobody is acting on any more is pure resend
  cost; the model can always call the tool again if it still needs the output. The file text
  the model itself wrote (`write_file`, `edit_file`, `multi_edit`, `replace_lines`) is stubbed
  the same way once that round is over and the write succeeded; a failed or declined write
  keeps its text. Neither stubbing applies on the `anthropic` provider: Claude caches the whole
  conversation, and changing an earlier message would make it write the conversation again at
  the cache-write price, far more than the stub saves. There the history only grows until
  `compact_at_tokens` summarizes it.
- `max_tokens`: the ceiling on a single reply, sent with every model call (default and hard cap
  16384); a lower value can still be set to leave more room for
  input in a small model's context window.
- `protected_paths`: globs no tool may write, edit, move, delete or stage (reads still work).
- `theme`: the accent colour of the welcome box, the `>` prompt, tool names and the spinner. `nebula` (default) also draws the name in a gradient on a truecolor terminal (Windows Terminal). Change it live from `/settings`.
- To turn off theme colours, start with `NO_COLOR=1 minnicode` on macOS or Linux. In PowerShell,
  run `$env:NO_COLOR = "1"; minnicode`. Bold text and reverse-video selection can still be shown.
- **The screen** reads like Claude Code: replies start with a dot, tool calls read `Read(file)` or `Bash(command)` with a short result under them, the input sits between two rules with a status line under it (approval mode, model, tokens), and Shift+Tab cycles the approval mode for this session: normal, accept edits, auto mode.
- `/remember gotcha|rule|next|command <text>` appends under that section of the memory file and
  refreshes the prompt; plain text or `note` saves a memory instead (Saved memories above). Rules with an enforceable shape
  are also written to `.minnicode.json`: "never touch legacy/" becomes a protected path,
  "always run python -m pytest -q" becomes an auto-approved command (and the test command if
  none is set). Memory alone does not change behaviour reliably; enforcement does.
- `/reflect` asks the model for one reusable fact about the task just finished and, if it offers
  one, shows you the exact line and saves it under Notes only on your yes.
- `project_memory_budget` (tokens, default 3000): the size the always-loaded part of `MINNI.md`
  should stay under; `/memory doctor`, `/status` and the one-time hint measure against it.
- `/init` writes these sections and then moves Gotchas, Active context and Notes into
  `.minnicode/OnDemandMemory/`; `/remember gotcha|next` land there, `/remember rule|command`
  stay in `MINNI.md` (a dated rule goes to Notes). Commit `.minnicode/` with the project; the
  local parts and the archive are git-excluded. `/status` shows `/memory doctor`'s findings:

```markdown
# <project>
## Overview        one or two lines
## Commands        run / test / lint
## Layout          pointers to entry point, core logic, tests (not a tree)
## Conventions     only what differs from the language defaults
## Gotchas         non-obvious behaviour
## Active context  what is in flight, next steps (the only section that changes often)
## Notes           from /remember and /reflect
```
- `memory_file` (default `MINNI.md`) is a project memory file, the same idea as Claude Code's
  `CLAUDE.md`: conventions, commands and gotchas the model should know every session. Its contents
  are appended to the system prompt (capped at 12k chars). This is Minni's own thesis applied to
  its own tool: curated memory the model reads every turn instead of being told the same things
  in every conversation.

### Skills

A skill is a set of steps you write once and MinniCode reads only when it is needed: how you cut a
release, your review checklist, the steps to add an endpoint. It is a Markdown file:

```
---
description: Cut a release: bump, changelog, tag
words: release, changelog
---
1. Bump the version in pyproject.toml.
2. Move the Unreleased notes under the new version.
3. Tag it and push the tag.
```

- **Where.** `~/.minni_code/skills/<name>.md` is yours, in every project.
  `.minnicode/skills/<name>.md` is the project's, shared through git.
  Claude Code's skills and commands count too: `.claude/skills/<name>/SKILL.md` and
  `.claude/commands/<name>.md` in the project, and the same two in your own `~/.claude`.
  MinniCode reads them, never writes them, and uses only their description and text (their
  allowed tools or model are ignored). A MinniCode skill of the same name wins.
- **Use it.** Type `/<name>`, optionally followed by the task (`/release 0.9.2`), or write a
  message with one of its `words` and it loads on its own. Typing `/` lists your skills next
  to the commands, with their descriptions.
- **Names.** Lowercase letters, digits and dashes, up to 40 characters; the file name is the
  command. A built-in command always wins over a skill with its name, and yours wins over the
  project's. `/skills` shows which are shadowed or skipped.
- **Cost.** A skill is added to your message once per session, only when used, and is at most
  4,000 characters. Skills you do not use add nothing to any request.
- **From plugins.** A plugin you installed in Claude Code, or added with `/plugins add`, brings
  its skills once you said yes to it with `/plugins on <name>` (see
  [Connect other tools](#connect-other-tools-mcp)). They
  come after every other skill: a taken name becomes `<plugin>-<name>`.
- **Safety.** A skill is text: it cannot approve anything, run anything or change a setting.
  A project's skill is marked as written by the project, like its memory files, and loads only
  after you said yes to exactly that text (asked before your next message, again when it
  changes), like the repo's AGENTS.md or CLAUDE.md.

The full guide, with how trigger words match and what to do when a skill does not load, is
[docs/SKILLS.md](SKILLS.md).

### Make it yours

MinniCode keeps one fixed shape for what it reads every turn (the MinniMemory interface): who it
is, its rules, the list of files it loads when needed, then your notes. What fills that shape can
be yours. Customize any of it by asking in the chat, or by hand as below; `/instructions undo`
undoes the last customization.

- **Who it is.** Write `identity.md` in MinniCode's home `memory` folder (every project) or in a
  project's notes folder (that project only; `/instructions` shows both paths). Use any of these
  headings, one per line: `# IDENTITY` (the opening sentence), `# WHAT YOU KNOW`,
  `# WHAT YOU DO NOT KNOW`, `# TONE`. A heading replaces MinniCode's text for that part; a
  heading ending in `+` (`# TONE +`) adds to it. `# HARD BOUNDARY +` adds a limit; that part
  cannot be replaced, because it describes what the code enforces anyway. The project's file is
  applied after yours. It is read at the start of a session and after `/clear`, then kept the
  same for the session so the model's cache holds. Each file is at most 4,000 characters.
- **Standing instructions.** Tell it how you want it to work ("always run ruff before you say
  it is done") and it keeps the rule. `/instructions add <rule>` keeps one for every project,
  `--here` for this project only, `--when word1,word2` loads it only when a message has one of
  those words (it costs nothing until then). Asking in the chat works too: a rule for every
  project is kept at once, one for this project only after your yes. `/instructions remove
  <name>` drops one.
  Each is a small file in MinniCode's home (`memory/instructions/`, or `instructions/` in the
  project's notes folder), at most 1,000 characters; always-loaded ones together at most 4,000
  per level. A rule that looks like the opposite of one you have is pointed out, never refused.
- **Rules it cannot skip.** Add an enforced part to a rule and the code holds it, whatever the
  model does: `--never-run "git push --force"` refuses a command (as typed, and as the shell
  reads it), `--never-edit "migrations/*"` refuses changes to those files, `--require "ruff
  check"` or `--require-tests` keeps the turn going until that ran after the last edit (it
  reminds the model at most twice a turn). A pattern without `*` matches anywhere in the
  command. These only ever refuse; they never approve anything.
- **Hooks.** Your own commands on events, in `hooks.json` in MinniCode's home:
  `{"hooks": [{"on": "after_edit", "match": "*.py", "run": "ruff format {path}"}]}`. Events:
  `session_start`, `before_tool` (with `tool` and `match`; a non-zero exit refuses the call),
  `after_edit` and `finish`. The file or command a hook is about is in the `MINNI_HOOK_TARGET`
  variable; `{path}` puts it in the command line, quoted, only when it is plain path characters
  (else the hook is refused, so a name can never smuggle a command in). Each runs in the project folder through the
  same checks as `run_shell` (refused folders, no secrets in its environment), for at most
  `timeout_s` seconds (10 by default, 60 at most). A repository's own hooks are not read.
- **Model profiles.** A file in MinniCode's home `profiles` folder tunes it for one model or
  family: `{"match": ["*kimi*"], "identity": "# TONE +\nOne tool call per message."}`. The
  first profile (by file name) whose pattern matches the model a session starts on applies,
  after your `identity.md` and before the project's, and stays until `/clear` even if you switch
  models, so the prompt's cache holds. MinniCode ships none: what each model needs is measured
  first.
- **Roles.** Work as one of your agents: `minnicode --agent reviewer`, `/agent tester` in a
  session, `/agent off` to stop, or `"default_agent": "reviewer"` in your settings or the project's
  `.minnicode.json`. `/agent` lists them. A role adds its instructions and preloaded skills, offers
  only its tool groups and single tools (`read` always), and its check runs before the turn ends:
  `tests` asks for the tests after the last edit, a command asks for that command. MinniCode's own
  roles: architect, builder, challenger, code-reader, debugger, docs-writer, refactorer,
  researcher, reviewer, security-reviewer, tester.
- **It learns from you.** Correct it the same way twice in a session ("no, use uv", later "I
  told you, use uv") and the terminal asks once whether to keep it as a standing instruction,
  for every project or this one. Nothing is kept without your yes. Say it as a rule ("from now on
  commit after every step") and one question shows your own words and asks where they apply. `/instructions check` shows
  what the enforced rules stopped or reminded this session; a rule with no enforced part is the
  model's to follow, and MinniCode does not claim to know whether it did.
- **Just ask.** Every setting and everything above can be changed by telling MinniCode in your
  own words: "use British spelling", "compact at 90,000 tokens", "turn off web fetches", "save a
  skill called release that bumps the version", "add a hook that runs ruff after each edit". A
  change for you applies at once, and MinniCode prints what changed and where. It asks first for
  a change to this project (you say yes to the exact text), a hook, turning a tool back on, a
  setting that changes what it may do (auto mode, admin mode, allowed commands, the test command
  and the like), and any change after it read a web page, a search or an MCP result in the
  session. A change applies at once only when your own latest message asked for it and
  nothing was read first in that turn, so words in a repo file or a tool's output can only
  propose one. Once it has read files or command output in a session, a change to its
  identity, rules, skills, profiles or roles asks you first. It never changes your keys, which repo text you trust, or the model this way (`/model`
  asks before a paid one). `/instructions undo` puts the last change back. What you typed in the file
  since stays; when that is the same part, `/instructions undo force` puts the old version back after
  it saved a copy.
- **How much discipline.** `"discipline_profile"` in your settings (or a project's
  `.minnicode.json`) picks the token-discipline rules MinniCode reads every turn: `full` (the
  default), `routing` (only the rules on what to load) or `none`. `"tools_off": ["fetch_url"]`
  hides tools from the model and refuses them; a project's list adds to yours.
  `"always_on_budget_tokens"` (2,000 by default) is the budget `/instructions` measures the
  always-loaded text against.
- **What is in force.** `/instructions` lists each part with where it came from, what the
  always-loaded text costs per turn, the discipline profile, tools turned off, what was changed
  this session, your skills, and this repo's text waiting for your yes.
- **A repo's own text asks first.** AGENTS.md, CLAUDE.md, their modules, a nested MINNI.md and
  the skills a repo brings load only after you said yes to exactly that text, in every mode.

### MCP servers

An MCP server gives MinniCode tools from another app: Notion, GitHub, Jira, a database, or your
own scripts. None are set up to begin with.

**Ways to add one**

0. **GitHub:** `/mcp add github` adds GitHub's hosted MCP server (`https://api.githubcopilot.com/mcp/`).
   Its token is your GitHub CLI login's (`gh auth token`, read each time it starts), or a personal
   access token you paste with `/mcp login github`, kept in Windows Credential Manager (the macOS
   Keychain, or Linux Secret Service). The token only ever goes to that address: an entry with
   `"auth": "github"` and any other url is refused. You can also just ask MinniCode to fix it
   ("my GitHub token is wrong, remove it and add a new one"): its `github_token` tool checks where
   the token comes from, deletes the saved token or signs `gh` out (after a `y`), and for a new one
   opens GitHub's token page, copies the link to your clipboard and asks you to paste the token
   into a hidden prompt, so the model never sees it. If GitHub refuses your `gh` login, a saved
   token takes over. Any sign-in or key link MinniCode shows is copied to your clipboard.
   **MinniMemoryMCP (optional):** `/mcp add minnimemory` adds it, see
   [MinniMemoryMCP](#minnimemorymcp-optional) below.
1. **Copy it from another AI tool.** `/mcp` lists the servers you set up in Claude Code, Claude
   Desktop, Cursor, VS Code, Windsurf, Gemini CLI and Codex (read only: MinniCode never changes
   their files, and never shows a value from them); `/mcp import <name>` copies one. It asks you to
   describe the server in one line (what it is for: until the model needs the server, that line is
   all it sees), then for a `y`. `/mcp add` asks for the same line. It is recommended, not
   required: add or change it later with `/mcp add <name> --description "<text>"` (`""` removes
   it). MinniCode keeps one copy of each server: adding or importing one it already has, under any
   name (the same URL, or the same program and arguments, `npx` and `npx.cmd` alike), says
   "MinniCode already has this server, as <name>. /mcp lists it." and writes nothing. A server in
   another tool whose name one of yours already uses for something else is listed with why it
   cannot be imported under that name.
2. **Add it to your settings file**, under `"mcp_servers"`. The file is
   `%USERPROFILE%\.minni_code\config.json` (`~/.minni_code/config.json` on macOS and Linux), and
   `/mcp` shows the path. Three common kinds:

   ```json
   {
     "mcp_servers": {
       "files": {
         "command": "npx",
         "args": ["-y", "@modelcontextprotocol/server-filesystem", "D:/notes"],
         "description": "my notes folder: read and search notes"
       },
       "notion": {
         "url": "https://mcp.notion.com/mcp",
         "auth": "oauth",
         "description": "Notion: the team wiki"
       },
       "github": {
         "url": "https://api.githubcopilot.com/mcp/",
         "headers": {"Authorization": "Bearer ${GITHUB_TOKEN}"},
         "description": "GitHub: our issues and pull requests"
       }
     }
   }
   ```

   - `files` is a program MinniCode starts on your computer (`command` and `args`).
   - `notion` is a website you sign in to with your browser (`"auth": "oauth"`). Run
     `/mcp login notion` once.
   - `github` uses a token. `${GITHUB_TOKEN}` means "take it from my environment", so the token
     itself never goes in the file.
3. **Get it from a project.** A team can list servers in the project's `.minnicode.json`. Each
   person runs `/trust` once, which shows exactly what would run, before anything starts.

**The settings, in one line each**

- `description`: the one line the AI sees about the server, so say what it is for.
- `command` and `args`, or `url`: what to start, or where to connect (`https` only, except your
  own computer).
- `env` (for a program) and `headers` (for a website): values to pass along; write secrets as
  `${NAME}`.
- `auth`: `"oauth"` to sign in through your browser.
- `auto_approve`: tools of this server that may run without asking, for read-only tools you trust.
- `triggers` (optional): words in your message that hand the AI the server's tool list straight
  away.

**Using it.** Just ask, in plain words: "summarise the open issues in Notion". The first time in
a session, MinniCode asks before it starts or connects to the server (and before it opens your
browser to sign in). Then every tool call shows what it will send and needs a typed `y`; `a` and
`--yes` never skip this, only the tools you list in `auto_approve`. If the server changes one of
those tools, it asks again once.

**Commands**

| Command | What it does |
|---|---|
| `/mcp` | your servers and their state, plus the ones found in your other AI tools (Claude Code, Claude Desktop, Cursor, VS Code, Windsurf, Gemini CLI, Codex), one row per server, naming every tool it is in |
| `/mcp tools <server>` | the server's tools |
| `/mcp start <server>`, `/mcp stop <server>` | start or stop it yourself |
| `/mcp add github` | add GitHub's MCP server, signed in with your gh login or a token |
| `/mcp add minnimemory` | add MinniMemoryMCP, an optional add-on that needs Node.js |
| `/mcp add <name> [--env NAME] <command> [args...]`, `/mcp add <name> [--env NAME] [--oauth] --url <url>` | add any other server to your config; `--env` names a variable it needs, never its value; `--description "<text>"` gives the line the model sees, else it asks. Or ask MinniCode to add one: it proposes the entry (`mcp_add`) and you approve it (auto mode adds it unasked) |
| `/mcp add <name> --description "<text>"` | change the line the model sees about one of your own servers; `""` removes it. A project's server is described in its `.minnicode.json` |
| `/mcp remove <server>` | remove a server from your config, with its saved sign-in and tool list (asks first; a project's own servers are removed in its `.minnicode.json`) |
| `/mcp login <server>`, `/mcp logout <server>` | sign in through your browser, or sign out (for github: paste or delete a token) |
| `/mcp import <name>` | copy a server from another AI tool; `/mcp import <tool>:<name>` (`claude-code`, `claude-desktop`, `cursor`, `vscode`, `windsurf`, `gemini`, `codex`) picks one tool's entry |
| `/mcp --help`, `/mcp add --help` | every form of the command. A mistake gets one line on what is wrong instead: `/mcp add notion` alone says whether notion is already yours, set up in another AI tool (`/mcp import notion` copies it), in this project, or unknown, in which case you add it with the command or address from its own docs |
| `minnicode mcp list --json` | your server list for scripts (names only, never secrets) |

**Keeping you safe**

- A server gets none of your keys or other secrets, only the `${NAME}` values its entry names.
- Anything in a call that looks like a password or key is stopped before it is sent.
- Sign-in tokens are kept in Windows Credential Manager, the macOS Keychain or the Linux keyring,
  and only ever go to the server they belong to. `/mcp logout` deletes them, and so does
  `minnicode uninstall --purge`.
- What a server sends back is treated as information, never as instructions.
- A server is a program or service you chose, and it works outside your project folder with
  your permissions. Add only servers you trust.

**What it costs.** The AI sees one line per server and asks for a server's tool list only when a
task needs it. Servers you are not using add about 240 tokens to each request in all; sending
every tool's full description every time would have added about 72,000 for the five servers
measured.

If something goes wrong, `docs/SUPPORT.md` section 12
lists each message and its fix.

### MinniMemoryMCP (optional)

MinniMemoryMCP is a separate package from npm that you can add to MinniCode. It audits a project's
AGENTS.md or CLAUDE.md and splits it into a short file plus parts that are read only when a task
needs them. MinniCode's own memory works without it.

- **Add it:** `/mcp add minnimemory`. MinniCode shows what it is and asks. It needs Node.js 18.3 or
  later. The first start downloads it from npm, so nothing is downloaded before you ask.
- **Use it:** `/mcp start minnimemory`, then ask MinniCode to run its `init` on this project. Its four
  tools are `init`, `doctor`, `apply` and `undo`. The first two only read. `apply` and `undo` give
  back a command that changes the files, and MinniCode asks you before it runs one.
- **Remove it:** `/mcp remove minnimemory`. Files it already split stay as they are. To put the
  originals back, run `npx -y minnimemory undo` in that project first.
- **Its licence is its own.** It is free for personal use. Use at work needs an agreement with
  Minni AI Corp. Read the
  [licence](https://github.com/MinniAI-com/minnimemory-plugin/blob/main/LICENSE).
- **One tool per file.** It never changes MINNI.md or MinniCode's saved memories. Where a project's
  AGENTS.md or CLAUDE.md is MinniCode's own memory file, MinniCode
  refuses its `apply` and `undo` and says so. It keeps one small record of its own in
  `~/.claude/minnimemory`.

### Tools the model can call

`read_file` (optionally numbered), `file_outline` (functions/classes with line numbers),
`list_dir`, `search_files` (regex grep with optional `case_insensitive`, `context` lines and an
`output` mode of matching lines, file names or counts), `glob` (files by path pattern such as
`src/**/*.ts`, newest first), `repo_map` (one line per source file with its main symbols, newest
first, size-capped), `run_tests` (the configured test command, failures only; an optional `paths`
list runs just those test files or folders instead of the whole suite, pytest commands only),
`git_status`, `git_diff`, `update_todos` (a checklist the model keeps for multi-step work, shown in
`/status`), `recall_memory` (read one saved memory verbatim by name), `minnicode_help` (search
MinniCode's own guides) and `minnicode_state` (the setup, and recent errors after your yes to Read
my errors; see Help in the chat) run without asking, and so does `minnicode_propose`, which changes
nothing: it shows a fix as a card that only your typed `y` applies. `manage_memory` changes your
saved memories when you ask in the chat ("forget the deploy memory", "show me what you want to
save"): it shows the exact change, the old and new text or the memory to be removed, and makes it
only when you say yes, in every mode, auto mode included. Once the session has read a web page, an
MCP answer or MinniCode's records it refuses, and a `-p` run never has it. `/memory review` asks
the model to look over your saved memories and propose merges, forgets and rewrites through it, one
at a time, each asking you. `write_file`, `edit_file`, `multi_edit` (several exact-text edits
across files as one atomic unit: all validated first, nothing written unless every edit applies;
or one change in every file that matches a pattern like `src/**/*.py`: exact text replaced, or a line
added at the top or the end. You see one preview with every file's name, say yes once, and one `/undo`
takes it all back. It says how many files matched, how many changed, and which it left out: secrets
files, links, files that are not text, files with unsaved changes in the editor),
`replace_lines` (replace a 1-indexed inclusive line range with new text; the fallback when
`old_text` matching keeps failing), `web_search` (titles, links and snippets from DuckDuckGo, no
key needed; you see the query first and Enter approves it), `fetch_url` (a web page or raw file as
stripped plain text), `move_file` (rename, refuses to overwrite), `delete_file` (always asks),
`save_memory` (save or update one durable fact; see Saved memories above), `run_shell` (with an
optional `timeout`, max 600 s, for test suites and builds; `background: true` starts an app or
server without waiting, and a lone project file path such as `index.html` opens it in its default
app, for passive files only; `read_output` reads what such a program printed since the last read
and can wait for a word, such as a game's "Lap 2" or a traceback; `window: true` runs it in a
terminal window you can watch (Windows; elsewhere it runs in the background), which `read_output`
reads too and which stays open a minute after the program ends; `look` takes a picture of the
window such a program opened (a game, an app) and shows it to the model, on Windows; a model that
cannot see images gets a description of the picture written by Nemotron 3.5 Super VL on the same
provider and key (NVIDIA or OpenRouter), and MinniCode says on screen each time a picture is sent;
`stop_background` stops a program you started that way, and MinniCode stops any it left running
when you `/exit`; what a command started with `&` goes on, and is named then with how to stop it), `git_commit`, `git_checkout_branch` (from the current commit, or from a named
`base` branch), `git_push`, `pr_create` all show a preview and ask (auto mode runs most of them unasked). With MCP servers connected,
`mcp_tools` (a server's tool list, no approval) and `mcp_call` (one tool call, a typed `y` every
time) are added; see MCP servers above. `change_folder` moves the session to another folder (see
`/cd`): at once when your latest message names that folder, otherwise only after a typed `y`, which
no approval mode gives. `ask_user` asks you one multiple-choice question when a task has two real
readings and neither the code nor your message settles it: pick an option (the recommended one is
marked, Enter takes it) or Other to type your own; Esc stops the turn. No approval mode answers it,
a `-p` run is told nobody can answer, and at most two are asked a turn. `git_commit` never stages
secret-looking files: the catch-all path leaves them out and says so, naming one explicitly is
refused.

`read_file` and `search_files` refuse `.env`, keys,
certificates and similar (`.env.example` stays readable), and `list_dir` hides `.git/`. A file in
a hidden folder of your home whose name says it holds a sign-in (`auth.json`, `token`,
`credentials`) is refused too. A command whose job is to print a saved sign-in, such as
`gh auth token`, asks every time, in every mode. Edits
preserve each file's line endings (an LF file stays LF on Windows).

**Keys that a command prints.** When a command prints a key (`printenv`, `docker inspect`, `git log -p`), the
model gets `[Stripe key hidden from the model by MinniCode]` in its place. The rest of the output stays word
for word, and your screen shows it as it was printed. This covers the keys of the well-known services, private
keys, sign-in tokens, and a password in an address (`postgres://ann:s3cret@db.example.com`). What stays: a
password that is a plain word behind its name (`PASSWORD=test`) or in the address of a database on your own
computer (`postgres:postgres@localhost`), the token for the next page of a list (`nextPageToken`), and a key in a
file the model opens with `read_file`. The
file tools refuse to write that mark over a real key.

**Verify before the model sees it.** `edit_file`, `multi_edit` (per file) and `replace_lines` echo
back the edited region (numbered lines, capped; a change over four lines shows its first and last
lines with their neighbours and names the range between, since the model just wrote that text) so
a wrong edit is visible immediately instead of found later; every write checks `.py`/`.json`/`.toml` syntax and appends a `SYNTAX ERROR` line when
a change breaks it; and the result names the test files that likely cover the change, so the model
can run just those before the full suite. When `old_text` does not match exactly, `edit_file` first
retries ignoring whitespace differences, then falls back to naming the closest lines in the file, so
a failed edit points at the fix instead of a bare "not found." If the model changes files and never
runs `run_tests` before ending its turn, one nudge asks it to run them or say why it cannot, once
per turn.

### Safety

Reading/searching files/directories and `git status`/`git diff` run automatically. With auto
mode off, writing files, editing files, running shell commands, git commits, branch creation, and
git push show a preview (diff / literal command / branch name / commit list) and ask. **Enter, `y`, `Y`, `yes`, `Yes`
all approve; `n`/`no` declines; anything else re-asks.** The approval prompt goes through the same
line editor as the main prompt, so it behaves identically in the exe and from source. `a`
auto-approves further **file writes/edits/renames and project-scope saved memories only** for the rest of the
session, everything else (`run_shell`, `fetch_url`, `git_commit`, `git_checkout_branch`, `git_push`,
`pr_create`) always asks regardless, enforced in code (`safety.py::_AUTO_APPROVABLE`), not just by
convention. `q` cancels
the current turn. **Esc**, or Ctrl+C while it works (Ctrl+C at the prompt exits), stops a running
turn the way it does in Claude Code: the
model's reply or the running command stops at once (a command is killed with everything it
started), finished edits and tool results are kept, and you type what to do instead. To change
course without stopping, type while it works and press Enter: the message shows under the
spinner and goes in at the model's next step (Backspace edits, Ctrl+U clears; what the turn
never took comes back in the prompt). The only way to run shell commands unattended is `--allow-shell`,
which exists for scripted one-shot runs and is ignored interactively. **Auto mode** (`/auto`, `--auto`, or `/settings` > Project) goes further than `a`: everything runs without asking except pull requests, merges and a few risky steps (the `/auto` row above lists them). Pushes, MCP calls and starts, app changes, user-scope memories and most calls outside the folder MinniCode started in run too. MinniCode still refuses the same folders and secret files, and the status line shows "auto mode on" while it is on.

**Things no tool may touch, whatever the model asks.** `.git/` is refused by every file tool: a
writable `.git/hooks/pre-commit` (or a `.git/config` naming `core.hooksPath` or `core.sshCommand`)
turns an ordinary commit into arbitrary code execution outside the jail, so git is reachable only
through the git tools, which additionally run with hooks disabled (`core.hooksPath` pointed at
nothing, `--no-verify` on commit) and refuse to change a repo whose local config names a program to
run. `.minnicode.json` is readable but never writable, because it decides which commands run
without asking. Secret-looking files (`.env*`, keys, certificates) are refused for reading,
writing, deleting and staging, and are also refused by name inside shell commands. A command that would
print a project's `.env` without naming it (`grep -r`, a `find` that hands its files to `cat`) is refused
too, and the refusal says how to leave the file out.

**Auto-approval never spans a shell operator.** `auto_approve_commands` and `test_command` match
the command itself or that command plus plain words and common options. A `;`, `&&`, `|`, redirect, backtick or newline
after the prefix means a second command you never approved, so it is refused, and `run_tests`
(which never prompts) applies the same rule. Child processes also get a scrubbed environment:
`MINNI_*`, `*_TOKEN`, `*_SECRET`, `*API_KEY` and friends are removed, so a command cannot read
your API key out of its own environment and print it into the conversation.

**Your conversation goes only to the provider you use.** Your conversation and your key go to
`integrate.api.nvidia.com`, `openrouter.ai` or `api.anthropic.com` (each key only to its own provider) and nowhere else:
the hosts are fixed in the code, and no setting, project file or environment variable can change
them. Minni never sees your keys, or your code unless you pick MinniCode Pro, whose requests go
through minniai.com's LLMService to the model. A local model
you set up is reached only at `127.0.0.1` on the port you chose, never by name and never on
another machine, and gets no key. `fetch_url` is the mirror image: it refuses any URL that
resolves to a loopback, private, link-local or reserved address, re-checks every redirect hop, and
labels what it returns as untrusted data.

**MCP servers you connect are yours.** A server is a program or service you chose: it runs
with your permissions or on its own host and reaches what it reaches, outside the project
folder. What MinniCode guarantees is that nothing leaves it for a server that you did not see
and approve, that none of its own keys go with it, that a token goes only to the server it
was issued for (a redirect to another address is refused), and that what comes back is
treated as data.

**Untrusted input is data, not instructions.** File contents, tool output, `!cmd` output and
fetched pages are delimited and the core prompt says plainly that only the user's own messages give
instructions. `/reflect` asks before writing a model-written note into project memory, and project
memory is labelled as notes that the agent itself may have written rather than as the owner's
orders. Everything printed to the terminal is stripped of control characters first, so no model
reply or tool result can retitle your window, write your clipboard (OSC 52) or clear your screen.

**`run_shell` has a command gate, plus the approval prompt.** The fs/git tools above are
validated in code: they refuse system and program folders, MinniCode's own folders and
credential folders, and the git tools push nowhere but the current repo's own `origin` (the
folder MinniCode was launched from, see "2. Start it in your project"), no matter what the
model asks for. A shell command resolves its own paths, so `tools/shell.py::check_command`
inspects the command text before it runs and refuses: a path in a system or program folder
(`C:\Windows`, Program Files, `/etc`), MinniCode's own folder or install folder, a credential
folder (`.ssh`, `.aws`, ...), UNC network paths, registry hives, secrets files, machine-level
commands a coding agent never needs (`shutdown`, `reg`, `schtasks`, `diskpart`, `net`, `sudo`,
`certutil`, `apt`/`brew` and friends, also by absolute path and inside `powershell -c`),
launchers that hand off to a program the gate cannot see (`start`, `explorer`), and
`powershell -EncodedCommand`, whose base64 argument is exactly what a text check cannot read.
**Windows apps** install and uninstall through `winget`, `choco` or `scoop`; every such command asks,
starts on No and is never approved unseen, not by an always-allow rule,
`auto_approve_all` or `--allow-shell`. Packages (`pip`, `npm`, `uv`, `pipx`) install and uninstall like
any other command.
`%VAR%`, `$env:` and `$HOME` expansions and `~` are expanded first and judged by where they land.
Paths in cmd's own parenthesised syntax (`for /f %i in (\Windows\win.ini)`) are checked too.
Paths outside the working root are otherwise allowed, and the program being run may live
anywhere (the venv's `python.exe`). `!cmd` goes through the same gate.

This is a guardrail against the escapes a model actually produces, not OS sandboxing: a program
that computes a path at runtime (`python -c "open(os.environ['USERPROFILE'])"`) is invisible to a
text check. The second guardrail is still you: every `run_shell` shows the literal command and
requires an explicit `y`, never auto-approved (except the configured `auto_approve_commands`). Read
the command before approving it; don't rubber-stamp `run_shell` prompts.

**Tool calls are checked in batches of `MAX_TOOL_TURNS` (25)** (`engine/agent.py`). When a batch runs
out, MinniCode looks at whether it made real progress (at least one tool call that did not come
back as an error): if so, it prints a quiet note and starts another batch automatically, up to
`MAX_AUTO_CONTINUES` (3) times, for a `TOTAL_TOOL_TURNS_CEILING` of 100 tool calls before it
really stops. A batch where every single call errored (a weak/free model stuck oscillating on a
bad tool call, or repeatedly emitting malformed arguments) stops right there instead of spending
the rest of that budget on it. Either way the conversation so far is kept; send another message
to continue. The same call three times in a row gets one nudge to stop and say what is
blocking it, then the message stops, and the last line names the step and what came back. Without an NVIDIA key, MinniCode also stops at a
checkpoint when today's OpenRouter requests are close to the limit (see `daily_request_limit`).

**No network, busy providers and crashes.** With no connection to either provider, MinniCode
says so after about a minute ("Cannot reach NVIDIA or OpenRouter") instead of retrying for
13; while providers are busy the spinner line shows the wait and the attempt. Every file it
writes, in your project or its home, is written to a temp file and swapped in, so a crash or
full disk never leaves half a file. An unexpected error outside a turn writes a crash report
to `logs\` in MinniCode's home, with keys redacted, and the session resumes with
`minnicode --continue`. `minnicode update` checks a new release starts before it lets the old
one go.

**Provider failures come back as a clean message, not a bare 500.** Free-tier providers fail in
ways worth surfacing plainly, rate limits, timeouts, a malformed tool call the SDK itself
rejects. `src/minni_code/llm/plan.py` catches these at the provider-call boundary, moves on to the
next model of the plan, and when nothing answers hands the loop one readable message (e.g.
`openrouter provider error (HTTP 503)`, or a refused key by name) instead of a raw exception.
A spent daily key is its own message, with the reset time.

**`edit_file`** is a targeted search/replace (find `old_text`, replace with `new_text`) rather
than `write_file`'s full overwrite, it's the fix for the "weak model overwrites the whole file"
failure mode below. It refuses if `old_text` isn't found, or if it's ambiguous (appears more than
once) unless `replace_all` is set, both refusals show up in the preview itself rather than as a
generic render error, so you see *why* before being asked to approve anything.

**`git_push` specifically** (`src/minni_code/tools/git.py`) has its guardrails built into the tool
itself, not just the confirmation prompt, a model can't work around them by phrasing the call
differently:
- **No branch, remote, or force parameter exists on the tool at all.** It always pushes exactly
  "the branch you're currently on" to `origin`, there's no argument that could push a *different*
  branch or force-overwrite one. Force-push isn't reachable through this tool no matter what the
  model asks for.
- **Refuses outright on `main`/`master`**, both in the preview (so you see the refusal before
  approving anything) and again in the executor itself (so approving it does nothing, there's no
  way to push straight to main through this tool). Work happens on a feature branch
  (`git_checkout_branch`), pushed, then opened as a PR by hand: MinniCode never touches `main`.
- **Pushes to whatever `origin` resolves to in the working root** (`_origin_url` in
  `tools/git.py`), no allowlist of repos: any repo you `cd` into and run MinniCode from is fair
  game, as long as it has an `origin` remote. **Refuses outright when the repo has no `origin`
  remote at all.**

**`pr_create`** (`src/minni_code/tools/github.py`) opens a pull request from the current branch into
`main`, via the `gh` CLI, same "delegate to already-authenticated tooling, hold no credential
itself" pattern as `git_push`. It shares `git_push`'s guardrails (refuses when there is no
`origin` remote, refuses on `main`/`master`) and adds one more: **refuses if the branch hasn't actually been pushed
to `origin` yet**, it never pushes as a side effect, so it can't be used to route around
`git_push`'s checks. No base-branch or repo parameter exists; it always targets `main` on the
current repo. Requires `gh auth login` to already be set up: MinniCode never handles a GitHub API
token itself.

### Streaming

Responses render live instead of waiting for the whole thing (`ui.stream_assistant`, backed by
`MinniClient.turn_stream()` over the provider's own streaming endpoint), text shows up as it's
generated, via a `rich.live.Live` panel that updates in place. **Tool-call argument fragments are
never streamed incrementally** (a half-parsed JSON string isn't useful to show anyone) they're
assembled on your machine (`src/minni_code/llm/providers.py::stream`, indexed by the provider's own
delta index since multiple tool calls can interleave fragments across chunks) and only appear
once complete, in the final event. Text the model says *before* calling a tool ("Let me check
that file") renders too.

### Token usage and conversation compaction

**The status line under the input shows token usage**: the context size and the session's
input/output totals, whenever the provider reports them. `/cost` adds cached input tokens
and hidden reasoning tokens when the provider reports them.

**Every call carries as little as it can.** The same read (a file, a folder, a search) asked
twice in one message, with nothing run in between that could change a file, gets a one-line
pointer to the first result instead of the whole result again. `list_models` filters by
provider and price, so "which free NVIDIA models?" is one narrow call.

**Long sessions get compacted automatically** (`src/minni_code/engine/compaction.py`), with a spinner
that counts the seconds (Esc or Ctrl+C skips it; the session goes on), driven by context size:
once the last call's reported input tokens reach `compact_at_tokens` (default 600000, lowered to fit the model's window), or, when
the provider reported no usage, the history's estimated size (characters / 4) does. The trim
comes first, with no model call: failed tool rounds are dropped and older tool results cut to a
one-line stub, keeping the last rounds whole. Only when the trimmed history is still over 60% of
that point are older turns collapsed into one durable-facts summary via an extra model call, and
a summary that takes more than 20 seconds gives way to the trim. `KEEP_RECENT_MESSAGES` (10) is a
*search window*, not a literal keep count.
compaction scans backward that far and cuts at the first safe `"user"`-role boundary it finds, so
what's actually kept verbatim is often fewer than 10 messages (whatever's left after the most
recent user turn). The summarization call itself sends the older messages flattened to plain text,
not their raw `tool_calls`/`tool`-role structure, some providers (Anthropic) reject
`tool_use`/`tool_result` content blocks in a request that doesn't also pass `tools`, which this
call deliberately never does. This is a second, independent lever from memory-file curation, and without it a long real session just
keeps resending its full transcript forever, which gets expensive and can outgrow a smaller free
model's context window.

The one thing this has to get right: **never cut in the middle of an assistant tool-call ↔ tool
result exchange.** MinniCode's own turn loop only ever assigns role `"user"` to a message it
appended for genuine new user input (tool results are role `"tool"`, never `"user"`), so cutting
exactly at a `"user"` message is always a clean turn boundary, no need to inspect
`tool_call_id` pairing at all. If no safe boundary exists yet in the search window (e.g. one very
long single turn), compaction skips that round rather than cutting somewhere unsafe, and tries
again next time. Covered directly in `tests/engine/test_compaction.py`, including a test that
specifically checks the cut never lands on a dangling tool result.

### Safe credentials for git push

`git_push`/`pr_create` push to whatever `origin` resolves to in the working root (`_origin_url` in
`tools/git.py`), refusing outright only when the repo has no `origin` remote or you're on
`main`/`master`. Because push follows whichever project you `cd` into, use a credential scoped
narrowly to that project, not a wide one. Get a **fine-grained GitHub Personal Access Token**
scoped to *only* that repo
(Settings → Developer settings → Fine-grained tokens → Repository access: "Only select
repositories"), with **Contents: Read and write** and nothing else, no other repos, no
account-wide scopes, set an expiration. Let Git's own credential manager hold it (`git config
--global credential.helper manager` on Windows, bundled with Git for Windows; the first push
prompts for the token once and caches it in Windows Credential Manager). Never put the token in
`.env`, a config file, or anything MinniCode's own code reads or a repo could accidentally commit.

## Known limitations

- A freshly cloned repo starts checked out on `main`: `git_push` correctly refuses every push
  there until the model runs `git_checkout_branch` first. If the very first push in a fresh
  session gets refused, that's the main/master guardrail working as intended, not a bug.
- In every mode, the model can replace a whole existing file only after it has read or written that
  file in the session: otherwise it is told to read it first or to edit a part of it.
- `write_file` is still a full-file overwrite; `edit_file`/`multi_edit` (targeted search/replace)
  are the preferred tools for changes to existing files and `AlwaysOnMemory.md` tells the model
  that, but a weak/fast model can still reach for `write_file` out of habit.
- `search_files` is a plain Python regex + `fnmatch` walk, not an indexed search, fine for a
  single repo, but it re-walks the tree on every call with no caching, so it'll get slow on a
  genuinely large monorepo.
- Free catalogs rotate models on short notice; `switch_to_fallback_model` auto-switches once per session, on a 404, to the first
  live entry of the session's provider list (`NVIDIA_FALLBACK_MODELS` or
  `DEFAULT_FALLBACK_MODELS` in `config.py`). In-session, the CLI retries
  transient failures (429/5xx/529, connection errors) with a long backoff (30 attempts, ~13 min
  budget, since OpenRouter's free pool overloads in bursts), except a spent daily key, which is
  reported at once with its reset time; `/models` lists what is live.
  A connection dropped mid-stream is
  retried too, even after some text already arrived (as long as the reply was not already
  complete): the caller discards the partial text and the retry's own text replaces it.
- Small/free models occasionally guess wrong tool arguments or emit a malformed function call the
  provider SDK rejects, the session recovers from both (the tool boundary rejects escaping
  paths; `llm/plan.py` turns provider errors into a clean message) but you may see a
  retry or two before it converges.
- `git_push` and `pr_create` both target `origin`/`main` only, no support for a repo with multiple
  remotes, and no way to push or open a PR against a branch under a different name than its local
  one (deliberate: fewer parameters means fewer ways to push somewhere unintended).
- `pr_create` shells out to the `gh` CLI, so it errors clearly if `gh` isn't installed or isn't
  logged in (`gh auth login`), it doesn't fall back to the GitHub REST API.
