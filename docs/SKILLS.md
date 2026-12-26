# Writing skills

A skill is a set of instructions you write once and MinniCode hands to the model only when it is needed:
your release steps, a review checklist, how to add an endpoint in this project. It is a plain
Markdown file. This guide covers writing one, getting it to load when you want, and fixing one
that does not.

## A first skill

Save this as `~/.minni_code/skills/standup.md` (on Windows,
`%USERPROFILE%\.minni_code\skills\standup.md`; create the `skills` folder if it is missing):

```
---
description: Write my daily standup note
words: standup, daily update
---
Write a standup note in exactly three lines: Yesterday, Today, Blockers.
Base it on `git log --since=yesterday` and the uncommitted diff.
Keep each line under 15 words. Do not change any files.
```

Start MinniCode and type `/`: `/standup` is in the menu. Pick it, or type `/standup`, and the
model gets the steps along with your message. MinniCode prints `(loaded skill: skill/standup)`
when it does.

## Where skill files go

| Folder | Whose | Shared |
|---|---|---|
| `~/.minni_code/skills/` | yours, in every project | no, it is in your own MinniCode home |
| `.minnicode/skills/` in the project | the project's | yes, through git, with everyone who clones it |

If you set `MINNI_CODE_HOME`, your folder is `skills` inside that instead.

Plugins you installed in Claude Code bring skills too: see [Skills from plugins](#skills-from-plugins).

## The file

- **The name is the command.** `release.md` is `/release`. Use lowercase letters, digits and
  dashes, up to 40 characters. `Release.md` or `my skill.md` is skipped, and `/skills` says why.
- **The frontmatter is optional.** If you use it, it must be the very first thing in the file,
  between two `---` lines. Two keys are read; anything else is ignored:
  - `description:` one line. It shows in the `/` menu, in `/help` and in `/skills`. Write
    what the skill does, so you can pick it from the menu.
  - `words:` trigger words, separated by commas (see below).
- **The body** is everything after the frontmatter. It is sent to the model as written.
- **The limit** is 4,000 characters of body. A longer skill is skipped, not cut, so the model
  never gets half a checklist. Split a long one into two skills.

## Two ways a skill loads

Both are plain rules in MinniCode, not the model's guess, so a skill loads every time one of
them matches and never otherwise.

1. **You type its command.** `/release` on its own, or with the task after it:
   `/release 0.10.0`. The menu that opens when you type `/` lists every skill you can use.
2. **Your message contains one of its words.** With `words: standup, daily update`, any
   message containing "standup" or "daily update" loads it.

A skill loads **once per session**. The second time it matches, the model already has it, so
nothing is sent again.

### How words match

- **Case does not matter.** `standup` matches "Standup" and "STANDUP".
- **Whole words only.** `release` matches "cut a release" and "release 0.10", but not
  "released", "prerelease" or "releases". List the forms you actually type:
  `words: release, releases, releasing`.
- **A phrase works.** `daily update` matches only those two words together.
- **Pick words you only use for this task.** `test` would load the skill on half your messages.
  `changelog` or `standup` is specific enough.
- **Leave `words` out** for a skill you only want when you type its command.

The model is not told your skills exist. A message that means "write my standup" but uses
none of the words ("what did I do yesterday?") does not load it. Add the words you would
naturally type, or use the command.

## Writing a good skill

- **Write instructions to the model**, not notes to yourself: "Run the tests with
  `python -m pytest -q` before you say it is done", not "tests: pytest".
- **Number the steps** when the order matters. Models follow a numbered list more reliably
  than a paragraph.
- **Say what not to do** if it matters: "Do not push", "Do not edit files outside `api/`".
- **Name the real files and commands** of the project. The model does not have to search for
  what the skill tells it.
- **Keep it short.** A free model follows ten clear lines better than a long document.
  Loading is guaranteed; how closely the model follows the steps depends on the model.

## What a skill cannot do

A skill is text. It cannot approve a command, run anything, change a setting or reach past
the folder MinniCode is working in. Every command and file change it leads to still asks you
the usual way. A project's skill is marked to the model as written by the project, not by
MinniCode, the same way a project's memory files are.

That matters for skills that come with a repository you cloned: read `.minnicode/skills/`
like any other file in a project you do not know.

## Skills from plugins

A plugin you installed in Claude Code (`~/.claude/plugins/installed_plugins.json`) brings its
`skills/<name>/SKILL.md` and `commands/<name>.md`. MinniCode uses them where they are, never
copying or changing the plugin, and only after you said yes to that plugin's card:

- `/plugins` lists each plugin found: its version and author, where it is, every skill it would
  add, its MCP servers, and what is never used (its hooks and scripts never run).
- `/plugins on <name>` shows the card and asks. The
  yes is pinned to the exact files shown: when Claude Code updates the plugin, or anyone edits
  it, the plugin is off until you look again.
- `/plugins off <name>` stops using it. Nothing in its folder changes.
- A plugin's skill is delivered like any other, once per session, with the note that it comes
  from the plugin. One longer than 4,000 characters delivers its first 4,000 and the file's
  path, so the model reads the rest when the task needs it.
- Plugins reach only a session you drive: never `minnicode -p`, and a
  role never preloads a plugin's skill.
- `/plugins add <git address | folder | name@list>` adds a plugin of your own: a copy in
  MinniCode's home (`<home>/plugins/<name>/`), off until the same yes. Its skills then work the
  same way. `/plugins browse` shows the lists of plugins on this computer to pick one from.

## When names clash

- **A built-in command wins.** A skill named `status.md` never runs; `/status` is MinniCode's.
- **Yours wins over the project's.** If both have `release.md`, `/release` is yours.
- **A plugin's skill comes last.** When its name is taken (by a built-in command, yours, the
  project's or Claude Code's own), it is named after its plugin: `/superpowers-brainstorming`.

`/skills` shows each skill that lost, and to what.

## When a skill does not load

Type `/skills`. It lists every skill file it found, and for each one that cannot be used, the
reason:

| `/skills` says | Fix |
|---|---|
| nothing about your skill | The file is not in either folder, or does not end in `.md`. |
| `skipped: the name must be lowercase letters, digits and dashes` | Rename the file. |
| `skipped: longer than 4,000 characters` | Shorten the body, or split it into two skills. |
| `shadowed by the built-in /name` | Rename it; built-in commands always win. |
| `shadowed by your skill` | You have one with the same name; rename one. |
| `(loaded this session)` | It loaded already. It is not sent twice in one session. |

If the skill is listed and fine but a message did not load it, check the words: whole words
only, so "released" does not match `release`. A project skill reached through a link or
junction is never read.

A new skill is picked up at the next prompt; there is no need to restart. An edit to a skill
that already loaded in this session reaches the model in the next session (or after `/clear`).
