# Changelog

What changed in each MinniCode release, for the people who use it. Every PR that changes
behaviour adds a line under **Unreleased**; a release renames that heading to the version and its
date. Newest first. Versions follow `MAJOR.MINOR.PATCH`.

## Unreleased

## 0.30.0 (2026-12-30)

Ask for work by the name your project's notes give it, and all its steps come with your message. For everything
else, MinniCode brings only the sections it needs. Please update with `minnicode update`.

- Project notes that are split into files: a message now brings the sections it needs, at most two, and not a
  whole file. That usually takes fewer tokens. MinniCode also finds a fact by its own words, not only by the
  words in the list.
- Steps in the notes, such as a release checklist, come whole when you name the work. For example, "make the
  release" brings all the steps of a section called Release. When they are too long for that, MinniCode is told
  to open the rest before it starts. It can now read up to 12,000 characters of a notes file at once, three
  times as much as before.
- When a `MINNI.md` is too long for your model, MinniCode loads it up to the end of a section. The model then
  knows what is missing and where to read it.
- When MinniMemoryMCP has split your `AGENTS.md`, its list of notes stays in place while MinniCode works in the
  project, and MinniCode reads those notes.
- On Windows, `docker run org/app:1.0` and `docker build -t org/app:1.0 .` now run.

## 0.29.1 (2026-12-30)

Repairs. Long project notes reach the model whole, two windows no longer lose each other's messages, and
everyday commands on Windows run. Please update with `minnicode update`.

- A long `AGENTS.md` or `CLAUDE.md` now reaches the model whole on most models. Before, everything after
  12,000 characters was left out without a word, and the model could say that a rule was not there. If the file
  is too long for your model, MinniCode loads it up to the end of a section and tells you once. The model then
  knows where the rest is and can read it.
- You can have the same conversation open in two windows without losing messages. The window that saves second
  goes on as a conversation of its own and says so.
- A command with one very long word in it, such as a small picture as text, no longer freezes the session. When
  you press Esc before a command has started, it does not start.
- A key you press before a question is on the screen no longer answers it.
- On Windows, everyday commands that MinniCode refused now run. Examples are `go test ./...`,
  `git show main:src/app.py`, `git clone git@github.com:org/repo.git`, `git push origin HEAD:feature/x`,
  `docker run -v ./data:/data`, `curl localhost:8000/health` and `pytest tests/test_x.py::TestA::test_b`.
- MinniCode asks the model what it did not check only when nothing was run after the last change. That saves one
  request in most messages that change a file.
- When MinniCode deletes an old conversation, the pictures in it are deleted too. What background programs had
  printed before MinniCode was closed by force is deleted at the next start.
- More commands that would show a private file, such as `.env`, are refused.

## 0.29.0 (2026-12-30)

When a command prints a key, MinniCode now hides it from the model. The model learns that a key was there and
which kind it was. On your screen the output stays as it was printed.

This is about what a command prints. A file that the model opens still reaches it as it is, with any key in
it. `.env` and the other secrets files are refused, as before.

On macOS and Linux the model can also check a web page with `node` without being refused. When you leave,
MinniCode names what is still running. The message box keeps words whole. Please update with `minnicode update`.

### Keys in what a command prints

- In place of the key the model gets `[Stripe key hidden from the model by MinniCode]`. It gets the rest of the
  output word for word. `printenv`, `docker inspect`, `git log -p` and a build log are examples.
- MinniCode knows the keys of NVIDIA, OpenRouter, Anthropic, OpenAI, GitHub, GitLab, AWS, Google, Slack, Stripe,
  npm, PyPI, Hugging Face, Groq, xAI, SendGrid, Docker and DigitalOcean. It also knows private keys, sign-in
  tokens, HashiCorp Vault's `secret_id`, the token of a Facebook page, and a password in an address such as
  `postgres://ann:s3cret@db.example.com`.
- Two things stay readable, because the model needs them for its work: the plain password of a database on your
  own computer (`postgres:postgres@localhost`), and the token for the next page of a list.
- This is about what a command prints, and about the kinds above. A file that the model opens still
  reaches it as it is, with any key in it. `.env` and the other secrets files are refused, as before.
- Other passwords and keys, such as a short password you chose yourself, can still reach the model.
- MinniCode's file tools do not write that text into a file, so it does not take the place of a real key. The
  answer says how to change the other lines.
- Where a long output is cut, no half of a key is left. Reports to Minni hide more keys too.

### What MinniCode refuses, and what runs now

- MinniCode reads a command more closely before it runs it. More commands that would show a secrets file or
  change the machine are refused.
- On macOS and Linux, a command that would change a program outside your project through a link is refused. The
  answer names the real file. A virtualenv's `python` is such a link. Removing or replacing the link itself
  still works.
- On macOS and Linux, a check with `node -e` runs when its code has a regular expression in it, such as
  `html.match(/<script>([\s\S]*?)<\/script>/)`. Before, it was refused as if it could name a secrets file. It
  is still refused on Windows.
- On Windows, `certutil -hashfile` runs now. It only reads the file.

### Your files

- MinniCode's file tools no longer change a read-only file. The answer says that the file is read-only and
  which command allows it. Before, the file was changed without a word. A shell command can still change
  one.
- A line break in a file's name no longer starts a line of its own in what MinniCode shows and what the
  model reads.

### The session

- The message box no longer breaks a line in the middle of a word. A word that does not fit goes to the next row.
- When you leave MinniCode, it names what a command left running, such as `npm run dev &`, and how to stop
  it. It does not stop that by itself. On Windows, MinniCode cannot see such programs.
- A message that is only a rule, such as "always use tabs", no longer gets "the model stopped before doing
  the work".
- A rule you type keeps its first words. "In the tests, from now on use fixtures" is saved whole. What you
  say a text says, such as "The README says: from now on ...", is not taken as your rule.
- With an OpenRouter key, each request also says that MinniCode is a command line agent. OpenRouter lists apps by
  that. Nothing about you is added.

## 0.28.0 (2026-12-26)

In 0.27.0 and older, closing the window in the middle of a request could lose the request. MinniCode now keeps
it, and `minnicode --continue` goes on from there.

It also writes files that repeat themselves, asks again for an answer that broke off, and stays usable while a
command prints without end. What you type during the questions at the start no longer answers them. Please
update with `minnicode update`.

### When the window closes in the middle

- A window that is closed, or a MinniCode that is killed, in the middle of a request no longer loses the
  request or the step it was in. `minnicode --continue` says at which step it was cut and which files had
  changed by then, without git too. The model is told the same.
- A session opened again says that `/undo` takes back only what changes from there on. `/undo` with nothing
  to take back says why.
- `/undo` after a request you stopped before it changed a file names the request before it, which it would
  take back, and asks first.

### Files and answers that arrive whole

- MinniCode writes files that repeat themselves, such as a map of zeros, equal rows of a table or an SVG
  grid. Before, it took the good answer for a model stuck in a loop, threw it away up to four times, and the
  file was never written.
- An answer that breaks off because the connection closed is no longer shown as a whole one. MinniCode asks
  for it again, then for the rest, and says so when it stays a part.
- When a model sends nothing as its first answer, MinniCode asks again, twice at most. If there is still
  nothing, it says so and keeps your request. Before, the message ended with "(no response)".
- After a short break in the connection, or a few errors of the provider, MinniCode goes on within seconds.
  Before, it paused the only model for two minutes, for the next request as well. The wait on the screen
  counts down.
- The model is told to write a long new file in parts. Before, a first file past the reply limit was thrown
  away and written again.

### Commands and searches with a lot of output

- A command that prints without end no longer fills the memory or freezes MinniCode. Its start and its end
  are kept, and Esc gives the screen back at once.
- A hook stopped at its time limit ends with everything it started.
- While a long command, tool or MCP call runs, the line says that it is still running. Before, it said that
  MinniCode waits for the model.
- A search in minified files gives the part of the line around each match, and at most 20,000 characters in
  all. Before, one search could fill the whole conversation and end the request.

### The questions MinniCode asks

- A request typed while MinniCode still asks its questions at the start (GitHub, auto mode and the others,
  also after `/cd`) is no longer taken as the answer. It waits in the prompt.
- A rule you type, such as "from now on write the tests first", gets one question, which shows your own words
  and asks where they apply. Before, it got two.
- After a web page, MinniCode asks in more cases before a command changes your project's notes or a saved
  memory, also when you allowed commands beforehand.
- After the work, MinniCode asks the model one closing question at most, for example to run the tests. The
  answer to your request is the last thing on the screen.

### Commands that MinniCode refused, or hung on

- MinniCode no longer hangs before it runs a command with a wildcard that goes through the whole disk. A
  wildcard that stands for too many files is refused with the reason, and the model names the files or a
  smaller folder.
- On macOS and Linux, a search for a comment, such as `grep -rn '/*' src`, runs again.
- On macOS and Linux, longer commands that run the project's own Python, such as
  `PYTHON=.venv/bin/python make test`, run again when the virtualenv links to a Python in a system folder.
- More commands that would show a secrets file are refused, among them searches that would print an ignored
  `.env` of your project.

### Smaller changes

- After a terminal window was closed in the middle, the next session uses the Minni AI Chrome window that is
  still open. Before, Chrome could not be opened again until you quit it by hand.
- In Chrome, a key can be held down.
- On Windows, a program that crashed in its own terminal window could be reported as ended without an error.
  MinniCode now reports the crash.
- On Python 3.10, MinniCode no longer reports a syntax error in a correct `.toml` file.
- `/cd` to a folder that is not there and a page read in Chrome no longer show words meant for the model.
- A folder MinniCode may not write in is named plainly.
- File names with line breaks are shown on one line.
- A repository made with `git init` during a session is known at the next message.
- The compaction line counts the summary, not the wait.
- A file pattern may list characters, as in `odd_[02468].md`.
- A closed window leaves no crash report.

## 0.27.0 (2026-12-26)

MinniCode Pro costs $19.99 a month. 0.26.0 still showed $20 on its screens.

Once MinniCode has read a web page, it now asks you before it saves a memory or changes your project's
notes, in auto mode too. The list of your MCP servers hides more passwords, and everyday commands such as
`ls *.json` and `rm -rf build/*` run again. Please update with `minnicode update`.

### A question after a web page

- Once a session has read a web page, a search or an MCP server, saving a memory and changing the project's
  notes (`MINNI.md`) ask first, also in auto mode and after you chose `a` for edits. A page could ask for a
  note that later sessions would read. The question starts on No, and `/clear` ends that.
- A `minnicode -p` run cannot ask. Once it has read one of these, it does not save and says so.
- A key or a password is refused in the project's notes, as it already was in a memory.

### What MinniCode refuses, and how to go on

- `ls *.json`, `cat *.yml` and `find . -name '*.json'` run again. MinniCode refused them in every project,
  because the pattern could also mean `credentials.json`. In a plain command it now looks at the files that
  are there, refuses only when a secrets file is among them, and says which one to leave out. Where it
  cannot tell what a pattern stands for, as in `cat $dir/*.json`, it still refuses. So do
  `cat credentials*.json` and `cat .env*`. On Windows nothing changes.
- `rm -rf build/*`, `cp src/* out/` and `rm -rf .minnicode/worktrees/*` run again. MinniCode refused them in
  every project, because the `*` could also mean the folder where another program keeps its records.
- A command that would print a whole folder, such as `grep -rn word .`, is refused when the folder holds a
  file that is always a secret, such as `credentials.json`, an SSH key, `.netrc` or `*.tfstate`. For a `.env`
  it was so already. MinniCode says how to leave the file out.
- If you keep a folder of your own in a project's `.minnicode/`, such as `.minnicode/notes/`, MinniCode now
  reads it but no longer writes in it, because another program may keep its plan there. Keep it in `docs/`
  instead, or put the file directly in `.minnicode/`.

### Your MCP servers

In earlier versions the list of your MCP servers could show a password on your screen. Please update.

- `/mcp` and `minnicode mcp list` hide more of what looks like a password: the one in a database's address
  (`postgres://user:password@host/db`), in `Password=...`, after `--secret-key`, and a long key in a
  server's address.

### An older git

- With a git older than 2.38, as on Ubuntu 22.04, MinniCode refuses a git command where it sees that a
  downloaded folder only looks like a repository, because such a folder can make git start a program. It also
  says once that your git is old. With a newer git it has git itself refuse such a folder.

### Smaller changes

- The program you install is now built from the code you can read in this repository.
- 0.24.0 is the oldest version you can go back to with `minnicode update --version`. Older ones can run a
  program that a downloaded project names in its git settings, and are no longer offered. MinniCode says so
  in plain words, and shows minniai.com's own answer for a version it stops offering later.
- A command with a null character in it is refused with a plain sentence instead of an error.
- The terminal's code, help, guide and support text are about the terminal alone now. What only another app
  needs is no longer in them.
- The guide says how to turn off the theme colours with `NO_COLOR`. Thanks to
  [Thisismeyassine](https://github.com/Thisismeyassine) ([#13](https://github.com/MinniAI-com/minnicode-cli/pull/13)).

## 0.26.0 (2026-12-25)

In 0.25.2 and older you could lose work. A turn that failed, or that you stopped with Ctrl+C, was dropped
from the conversation. `/undo` and the model could write over lines you had typed, and what a command
changed could not be taken back. This release fixes that. Please update with `minnicode update`.

### Your work is safe

- When a turn fails part way, your message and every finished step stay in the conversation, and
  MinniCode says so. Type `continue` and the model goes on from there. This covers a provider that stops
  answering, a reply that is cut off and an error inside MinniCode.
- Ctrl+C while MinniCode works keeps your message and the finished steps too, as Esc does. Ctrl+C at the
  prompt still exits.
- `/undo` takes back the whole last turn, however many files it changed. Before, only the last 50 changes
  were kept.
- `/undo` no longer writes over what you typed. A file that changed after MinniCode's last edit stays as
  it is, the other files go back, and MinniCode names the one it left. `/undo force` puts that one back
  too, after it saved a copy of the file and printed where.
- After a command or an MCP call, MinniCode names the files of your project that changed while it ran, and
  `/undo` puts them back, text you had not committed included. It first saves what each file held until
  then, for 30 days, in a folder only you can open. This needs git in the project. MinniCode only reads
  from git and makes no commit and no stash. It says so when it cannot put a file back, such as a file
  over 5 MB or a secrets file. Files git ignores and files outside the project are not covered.
- `/undo` after a turn that only ran commands or called an MCP server no longer takes back an earlier turn
  as if it were the last one. It says what stays.
- The model can no longer replace a whole file it has neither read nor written in the session. It reads
  the file first or edits a part of it.
- The same holds for a file that changed since the model read it, because you typed in it or a program
  wrote it. The model reads it again before it writes. Your edit counts even while MinniCode is waiting
  for your yes.
- `/init agents` leaves `AGENTS.md` alone when it changed while MinniCode was drafting or while you read
  the draft. The draft then goes beside it, in `AGENTS.minnicode.md`, and MinniCode says so.
- Undoing a customization (`/instructions undo`, or by asking) keeps what you typed in its file since. For
  a setting, only that setting goes back. When the same part changed, the file stays as it is, and
  `/instructions undo force` puts the old version back after it saved a copy.
- What Chrome saves in your project, a screenshot or a download, can be taken back with `/undo`, and is
  not written over a file you saved while Chrome was still working.

### Your .env file

In earlier versions a file search could show your project's .env file to the model. Please update.

- MinniCode refuses more commands that would print a `.env` file of your project. The refusal says how the
  command does run. Commands that only count, list or move files run as before.

### New

In earlier versions a program on your computer could give MinniCode a command such as `/remember` as if
you had typed it. That is closed. Please update.

- "Put this line at the top of every Python file" is one step now. MinniCode finds every file the pattern
  matches, shows you one preview with all their names, asks once where it asks, and one `/undo` takes it
  back. It says how many files matched, how many changed and which it left out, such as secrets files.
  Before, the model edited them one by one, 361 calls for 173 files in our test, and it missed nine.
- When you ask MinniCode to remember something and the model saves nothing, MinniCode asks it once more. If
  there is still no save it tells you "Nothing new was saved.", whatever the reply says.
- When you ask MinniCode to remember something, for example "remember that I prefer tabs", new sessions see
  the sentence you typed. What the model writes down on its own is no longer listed to them. They see how
  many such notes there are, and a search finds them, marked as the model's. `/memory` says which notes are
  in your own words. Notes you already have stay as they are.
- Commands such as `/remember` and `/trust` only count when a person types them. A script can no longer send
  them, and a script that pipes `/remember`, `/instructions` or `/settings` into MinniCode stops working.
  Such a script cannot change your settings by asking either. Other tasks with `minnicode -p` work as before.
- The box that asks before an MCP call shows the whole call. Before, each argument was cut after 97
  characters, so the end of a long database query was never on the screen. A long call is folded. The box
  says how many lines are hidden and still shows the last ones, and `v` shows them all.
- A long answer from an MCP server can be read to its end. The model still gets the first 8,000 characters,
  and the whole answer is kept in a file that only you can open until you leave MinniCode or type
  `/clear`. Before, the rest was gone.
- A task that ends with a branch, a commit, a push or a pull request no longer makes the provider read the
  whole conversation again as new. In our test with 20 steps, a branch and a commit, the newly read
  tokens went from 113,619 to 43,602. Every request is 526 tokens longer for it.

### Smaller changes

- MinniCode no longer hangs in auto mode on a git or gh command with a long row of options.
- When MinniCode ends a turn early because the model keeps asking for the same step, or because every
  step fails, the last line says which step and what came back.
- A good result is no longer taken for a failure because of its first word. In a project with an `errors/`
  folder or a `failed.log`, MinniCode could stop with "the last 6 steps all failed" while every step had
  worked. A failing MCP server, `git push` or pull request now counts as a failure and is shown as one.
- A `minnicode -p --json` run gives the reason of every early end as `stopped`, and its `result` is always
  the model's own last words.
- In a `minnicode -p --json` run, the model is told that nobody is there to say yes. After three such
  answers in a row for one tool, the tool is switched off for the rest of the run and the model is asked
  to finish without it.
- A search that only skips hidden files runs now, such as `find . -name '*.py' ! -path '*/.*'` or a `grep`
  with `--exclude-dir=.git`. A `grep` for a word with an r in it, written `-eerror`, is no longer refused
  as a search of the whole project.
- When an MCP server takes longer than 120 seconds, MinniCode tells it to stop, and the model reads that
  the step may still have been done.
- An MCP server that speaks only the newer version of MCP gets a message that says so and what to use
  instead.
- A model that uses another agent's name for a tool, such as `grep`, `bash` or `str_replace`, is told
  MinniCode's name for it and how to call it. The short descriptions of the tools are whole
  sentences now.
- Seven tools had only their inner name on the screen, such as `change_folder`. They have plain names now.
- The question before a step says `q=no and stop`. It said `q=quit`, but it only ends the current turn.

## 0.25.2 (2026-12-25)

- MinniCode now starts on Nemotron 3.5 Super VL with an NVIDIA or an OpenRouter key, unless you chose
  another model. Nemotron 3.5 Lightning is the backup. NVIDIA stopped answering for Nemotron 3 Ultra,
  the old first choice, and OpenRouter's free copy of it runs at NVIDIA too.
- You can still pick Nemotron 3 Ultra with `/model`. While it does not answer, the next model does, and
  MinniCode says so once in the session.
- Adding an NVIDIA key no longer fails because one model is down or slow. MinniCode asks the next model
  instead.
- A memory with a dot in its name is now saved, with hyphens in the name ("hello.py location" becomes
  `hello-py-location`). Before, it was refused.
- On Windows, leaving MinniCode with `/exit` while a program it started still runs in the background no
  longer leaves that program's output file behind.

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
