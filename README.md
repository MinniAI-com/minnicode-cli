<p align="center">
  <a href="https://minniai.com/minnicode">
    <img src=".github/assets/logo.png" alt="Minni AI logo" width="120">
  </a>
</p>

<h1 align="center">MinniCode</h1>

<p align="center">The open source, low-cost, open-model coding agent for your terminal.</p>

<p align="center">Made by <a href="https://minniai.com">Minni AI</a>. In beta.</p>

<p align="center">
  <a href="CHANGELOG.md"><img alt="Version" src="https://img.shields.io/badge/dynamic/toml?url=https%3A%2F%2Fraw.githubusercontent.com%2FMinniAI-com%2Fminnicode-cli%2Fmain%2Fpyproject.toml&query=%24.project.version&style=flat-square&label=version&color=8c7dff"></a>
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/license-MIT-8c7dff?style=flat-square"></a>
  <a href="https://github.com/MinniAI-com/minnicode-cli/actions/workflows/ci.yml"><img alt="Tests" src="https://img.shields.io/github/actions/workflow/status/MinniAI-com/minnicode-cli/ci.yml?branch=main&style=flat-square&label=tests"></a>
  <img alt="Windows, macOS and Linux" src="https://img.shields.io/badge/runs%20on-Windows%20%7C%20macOS%20%7C%20Linux-8c7dff?style=flat-square">
</p>

<p align="center">
  <a href="https://minniai.com/minnicode">Website</a> ·
  <a href="docs/GUIDE.md">Guide</a> ·
  <a href="docs/LOCAL_MODELS.md">Local models</a> ·
  <a href="docs/SUPPORT.md">Support</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

<p align="center">
  <img src=".github/assets/minnicode.png" alt="The MinniCode terminal in auto mode. It was asked to build a budget tracker app with charts. It wrote index.html with 234 lines, ran a check that passed and said the app is built." width="820">
</p>

<p align="center">If MinniCode helps you, <a href="https://github.com/MinniAI-com/minnicode-cli">star it on GitHub</a>.</p>

---

## Install

**macOS and Linux**

```bash
curl -fsSL https://minniai.com/install | sh
```

**Windows** (PowerShell, no administrator rights needed)

```powershell
irm https://minniai.com/install | iex
```

Open a new terminal, go to a project folder and type `minnicode`. You do not need Python or
anything else installed first.
([What the install does](docs/GUIDE.md#install-update-and-uninstall-in-detail).)
To run it from this code instead, see [Running from source](docs/GUIDE.md#running-from-source-developers).

## An open source coding agent for your terminal

MinniCode is our own low-cost, open-model coding agent, open source under the MIT License. It
works in your terminal, like Claude Code. You tell it what you want in plain words. It reads your
code, makes the changes, runs your tests and uses git.

- **You pick the model.** NVIDIA, OpenRouter, Claude on your own Anthropic key, or a model on your
  computer, including free ones. It runs on your own key.
- **It gets on with the work.** In auto mode, the choice Enter picks the first time you start in a
  folder, it edits files, runs commands and pushes without asking. It stops before pull requests,
  merges and a few risky steps. Turn it off with `/auto off` and it asks before each edit and
  command. `/undo` puts back the files it edited in its last turn, and leaves alone what you typed
  since.
- **It plans bigger jobs.** `/plan <task>` writes a plan for you to read, and `/go` carries it out.
- **It keeps memory small.** Our memory layer is built in: a short core loads every turn, and the
  rest only when a task needs it. For Claude Code and Codex, that is
  [MinniMemoryMCP](https://minniai.com/minnimemorymcp).
- **It connects to your tools.** GitHub, MCP servers, and your own [skills](docs/SKILLS.md).
- **Your model keys stay on your computer.** They are saved in your system's credential store and
  sent only to the service they belong to. Minni never sees them. Here is
  [everything MinniCode sends](#what-minnicode-sends).

## Start a project

Open a terminal in any project folder and type `minnicode`. It works right there, on that
folder, and in a subfolder of a git repo it shares the whole repo's memory. Nothing is moved
or set up first, and nothing of MinniCode's own is written into your project: what it learns
about you, and about each project, stays in MinniCode's home and follows you into every folder
(see [Project memory](docs/GUIDE.md#config-file-and-project-memory) and [Saved memories](docs/GUIDE.md#saved-memories)). The first time it opens a project that has a
`MINNI.md` from an older MinniCode, it copies that file to its home once and leaves the one in
the project as it is.

You can also keep one folder that holds every project: see [The workspace](docs/GUIDE.md#the-workspace).

## Sign in, or go on without an account

The terminal works without an account on your own model key. The first time you start `minnicode`
it shows the sign-in: press `k` for **Continue without an account (use your own key)**, and it
does not ask again. MinniCode Pro needs a minniai.com account, and
`minnicode login` signs in at any time. Your keys and your memory stay on your computer either
way. A run with `-p` on your own key needs no account.

More on each way to sign in: [Signing in](docs/GUIDE.md#signing-in).

## Choose a model: NVIDIA, OpenRouter, Claude or Ollama

The first time, MinniCode opens its **Models** screen: each way to reach a model with its status.
Set one up, then **Start MinniCode**. Later, `/models` (or `/settings`, **Models**) opens it again.

To change a key later (say, a new API key): `/models`, then **NVIDIA**, **OpenRouter** or **Anthropic**, and
**Replace the key** or **Remove the key**.

| Option | Cost | Good to know |
|---|---|---|
| **NVIDIA key** | free, about 40 requests a minute | the key starts with `nvapi-` |
| **OpenRouter key** | free, 50 requests a day | the key starts with `sk-or-`; one task takes about 5 to 10 requests |
| **Anthropic key** | paid per use, billed by Anthropic | runs Claude; the key starts with `sk-ant-` ([details](docs/GUIDE.md#use-claude-on-your-own-anthropic-key)) |
| **A model on your computer** | free, works offline | needs Ollama, LM Studio or similar ([details](docs/LOCAL_MODELS.md)) |
| **MinniCode Pro** | our paid plan | no key of your own, signed in ([minniai.com](https://minniai.com/pricing)) |

To get a free key (MinniCode opens the page for you): open
**https://build.nvidia.com/settings/api-keys** or **https://openrouter.ai/settings/keys**, sign in
or create a free account, create a key and paste it into MinniCode.

With both keys, NVIDIA goes first and OpenRouter takes over when NVIDIA is busy. The first option
you set up is what sessions start on; the screen's **Start on** row changes it.

## Ask for something

Type what you want, in plain words, and press Enter:

```
add a --dry-run flag to sync.py that prints the plan and writes nothing
```

MinniCode reads the files it needs, makes the change, runs your tests if the project has them, and
tells you what it did.

## Update or remove

```
minnicode update      # get the latest version
minnicode uninstall   # remove MinniCode (asks before deleting your settings)
```

Something wrong? `minnicode diagnose` looks at what went wrong on this computer and tells you the
fix. If that does not help, `minnicode report` writes a file you can attach to a support
request. Neither sends anything anywhere.

## Safety

Reading/searching files/directories and `git status`/`git diff` run automatically. With auto
mode off, writing files, editing files, running shell commands, git commits, branch creation, and
git push show a preview (diff / literal command / branch name / commit list) and ask.

**Auto mode** (`/auto`, `--auto`, or `/settings` > Project) goes further: everything runs without
asking except pull requests, merges and a few risky steps. MinniCode still refuses the same folders and
secret files, and the status line shows "auto mode on" while it is on.

The whole safety model, with what it does not cover: [Safety](docs/GUIDE.md#safety). To report a
security problem, see [SECURITY.md](SECURITY.md).

## What MinniCode sends

- **Your model provider** gets the code and instructions MinniCode works on, under that
  provider's terms, on your own key: NVIDIA, OpenRouter, Anthropic, a local model
  or an endpoint you added.
- **minniai.com** is contacted only for these:
  - **The update check.** Each time an installed copy starts, it asks for the latest version,
    sending its version number. minniai.com records that request with your IP address and the
    approximate location worked out from it (https://minniai.com/privacy). When a newer one is out,
    MinniCode installs it before it runs. Offline, it starts as usual. A copy run from a source
    checkout never checks.
  - **Sign-in**, when you run `minnicode login`. The sign-in screen of a first start also asks it
    which ways to sign in are on, and sends nothing about you.
  - **MinniCode Pro**, when you pick it: your turns go through Minni AI's LLMService to its
    models. Minni keeps usage counts and cost, never your prompts.
  - **A report**, only when you press Send after seeing it in full.
  - **`minnicode update`**, when you type it: the same check, then the download, recorded the same
    way.
- **Your model keys never go to minniai.com.**
- Commands and tools you approve, such as a `git push` or an MCP server you added, reach wherever
  they point.

## Common questions

### Is MinniCode open source?

Yes. The MinniCode terminal agent is open source under the MIT License, and
[the code is on GitHub](https://github.com/MinniAI-com/minnicode-cli).
[MinniCode Desktop](https://minniai.com/minnicode), a separate app that is in development, is not.
MinniCode Pro, our paid plan, is not part of it either. To see what other agents'
licenses allow, read
[open source coding agents compared](https://minniai.com/learn/open-source-coding-agents).

### Which models does it run?

Any model from NVIDIA or OpenRouter on your own key, free ones included. Claude on your own
Anthropic API key. A local model through Ollama or LM Studio, or any OpenAI-compatible endpoint.

### Can it run on a local model?

Yes, with no key and no account with a model provider. MinniCode can set up Ollama for you, and it
works offline once the model is on your computer. The steps are in
[an open source coding agent on a local model](https://minniai.com/learn/open-source-coding-agent-local-model).

### How is it different from Claude Code and OpenCode?

Claude Code is Anthropic's agent and is not open source. MinniCode is, and it runs on the model you
pick. OpenCode is also open source under the MIT License and runs the model you pick. It has
an app with windows and a phone app today, and it can start with no key. MinniCode works in the terminal, sends
a small memory each turn and stops before pull requests and merges. Side by side:
[MinniCode vs OpenCode](https://minniai.com/learn/minnicode-vs-opencode).

### Is MinniCode the same as MiniCode?

No. They are two different projects. MinniCode has two n's and is made by Minni AI.

## Read more

| Where | What is in it |
|---|---|
| [The guide](docs/GUIDE.md) | everyday use, every command and setting, memory, skills, MCP servers, safety, limits |
| [Support](docs/SUPPORT.md) | every message MinniCode shows when something goes wrong, and its fix |
| [Models on your computer](docs/LOCAL_MODELS.md) | setting up Ollama, LM Studio and others |
| [Skills](docs/SKILLS.md) | writing your own steps and using them by name |
| [Changelog](CHANGELOG.md) | what changed in each release, also [on our website](https://minniai.com/minnicode/changelog) |

## Get help

- **Something is not working:** run `minnicode diagnose`, or find the message in
  [Support](docs/SUPPORT.md).
- **A bug, an idea or a question:** [open an issue](https://github.com/MinniAI-com/minnicode-cli/issues/new/choose).
- **A security problem:** report it privately, see [SECURITY.md](SECURITY.md).

## Contributing

Bug reports and small fixes are welcome. [`CONTRIBUTING.md`](CONTRIBUTING.md) says how to run MinniCode
from source, test it, find your way around the code, and what happens to your pull request.

## License

MinniCode is licensed under the [MIT License](LICENSE). The license does not cover Minni
AI's names and logo: see [TRADEMARKS.md](TRADEMARKS.md). MinniCode bundles open-source
packages under their own licenses, listed in
[THIRD_PARTY_NOTICES.txt](src/minni_code/THIRD_PARTY_NOTICES.txt) (`minnicode --licenses`
prints it). Your code, files and API keys stay yours. Site terms and privacy:
https://minniai.com/terms and https://minniai.com/privacy.

