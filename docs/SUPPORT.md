# MinniCode support runbook

For whoever answers a customer. Find the symptom, check the cause, give the fix. Each entry says
which version it applies to.

Keep it in step with the code: a change that adds a refusal, a message or a limit adds a line
here in the same PR.

Fixes are written to the person using MinniCode: `minnicode diagnose` (0.10.1 and later) shows an
entry's Cause and Fix to them when an error in their event log matches its quoted message. After
changing an entry, run `python scripts/render/render_support.py` and `python
scripts/render/render_help.py` (a test fails until you do).

## First, ask for these

- **What `minnicode diagnose` printed** (0.10.1 and later): the runbook entries it matched on
  their computer, with the fix. Often it has already told them.
- **The file `minnicode report` writes** (0.8.6 and later). From 0.10.1 it starts with the
  runbook entries `minnicode diagnose` matched. It has the version, the OS, which
  keys are set (never the keys), the settings, the newest errors and the newest crash reports,
  and nothing about their code or prompts. Most of the list below is in it.
- `minnicode --version` and the OS (Windows, macOS, Linux).
- The output of `/status` in the project where it happens.
- `/memory doctor` output (0.8.0 and later).
- Whether the project is shared with teammates through git.
- The exact message MinniCode printed. Most entries below are found by that text.

Never ask a customer to paste a key, a `.env` file or `MINNI.md` content that may hold one.

## Quick facts

- Project memory lives in `MINNI.md` and `MINNI.local.md` (this machine only). In the terminal
  both are in MinniCode's home, `projects/<slug>/notes/`, never in the project;
  `/status` and the model's ENVIRONMENT name the folder.
- After `/memory apply --write` (0.8.0), `MINNI.md` is a short core plus a list; the rest sits
  in `.minnicode/OnDemandMemory/<name>.md`, loaded only when a message mentions one of the
  module's trigger words, or when the model calls `recall_memory("<name>")`.
- `.minnicode/manifest.json` records hashes of what MinniCode wrote. MinniCode's own code
  writes it; the agent's file tools cannot. A shell command the customer approved with a typed
  `y` can, and that change shows as MM010 in `/memory doctor`.
- `.minnicode/archive/` holds the verbatim copy taken before every split. It is git-excluded,
  so it exists only on the machine that made the split.
- MinniCode reads `AGENTS.md` (else `CLAUDE.md`) as project memory only when there is no
  `MINNI.md`. Its memory commands (`/memory`, `/remember`, `/reflect`, `/init`'s split) never
  write either file; the agent's file tools can edit them, at the approval prompt, when the
  customer asks. `/remember` asks before it creates a `MINNI.md` that would replace them (see
  section 3).

---

## 1. Splitting MINNI.md (`/memory apply`)

### "No MINNI.md in the working root. /init writes one." or "No MINNI.md for this project yet. /init writes one."
- **Cause:** nothing to split.
- **Fix:** run `/init`. On a project with no `MINNI.md`, `/init` writes one and splits it at
  once.

### /init agents wrote nothing, or "AGENTS.md here is a memory stub that an app wrote"
- **Cause:** `/init agents` drafts the repo's `AGENTS.md` and writes it only after your yes.
  It wrote nothing when: you chose No, Enter or Esc; the reply had no draft ("No
  AGENTS.md was proposed"); the draft matched the file ("already says this"); it held something
  shaped like a key or password; it ran past 300 lines. It does not run in a `-p` run (nobody to
  say yes), and it leaves a stub that an app keeps for its own memory alone. While it runs, the file tools are
  refused ("nothing is written until the person says yes"). `CLAUDE.md` is read, never changed.
- **"AGENTS.md changed while MinniCode was drafting" / "… while you were reading":** you saved the file,
  or a command wrote it, before the draft was written. MinniCode cannot tell which, so the file stays as
  it is and the draft can only go beside it, in `AGENTS.minnicode.md` (or `AGENTS.minnicode-2.md` when
  you have written in an earlier one).
- **Fix:** run `/init agents` again in a terminal session and pick "Yes, write AGENTS.md", or
  "Write it to AGENTS.minnicode.md instead" to compare first.

### "No MINNI.md here. MinniCode reads AGENTS.md but never splits it"
- **Cause:** the project keeps its notes in `AGENTS.md`/`CLAUDE.md`. MinniCode loads that file
  and its memory commands never change it.
- **Fix:** nothing is wrong. To use MinniCode's split instead, `/init` writes a
  `MINNI.md` of its own; from then on `MINNI.md` is loaded instead of `AGENTS.md`.

### "AGENTS.md is too long for this model to load completely. MinniCode has lines 1 to 298 of 476 and can read the rest when needed."
- **Cause:** `AGENTS.md` (or `CLAUDE.md`) takes more than a tenth of what this model can take at once,
  and it rides along with every request. MinniCode loads it up to the end of a section, and the
  model knows which sections are missing and on which lines they are. Said once for the same file
  and model; `/status` shows it at any time.
- **Fix:** none needed. For the whole file, pick a model with a larger context (`/models`), or make
  the file shorter. When the provider does not say how large a model's context is, MinniCode counts
  with 128,000 tokens until it does.

### "MINNI.md: nothing to move; every section is stable core"
- **Cause:** every heading is one MinniCode keeps always loaded (Overview, Commands, Layout,
  Conventions, or a heading naming a rule, style, policy and the like) and none is dated status.
- **Fix:** nothing to do; the file is already lean.

### "MINNI.md: already split; /memory doctor checks it for drift."
- **Cause:** the file starts with `<!-- minnimemory:stub v1 -->`. A split is never re-split.
- **Fix:** none needed. `/memory apply --write` on a split file only refreshes the manifest:
  it records the hashes after hand edits, adopts a module the module list names that the
  manifest does not, and rewrites an unreadable manifest (see section 5). It asks only when
  one of those would change something.

### "line N holds a credential-shaped string; nothing is split until it is removed" (MM008)
- **Cause:** a key, token or private key in the memory file. MinniCode refuses to copy it into
  a new file.
- **Fix:** remove the line, and **rotate that key** (make a new one, revoke the old): it has been in a file
  the model reads, and possibly in git history. Then run `/memory apply` again.

### "O11 high .minnicode/OnDemandMemory/README.md: exists and MinniCode did not write it"
- **Seen as:** "MINNI.md: not split." followed by `O11 high .minnicode/OnDemandMemory/README.md:
  exists and MinniCode did not write it; nothing is split until it is moved or deleted, so it
  is never overwritten`.
- **Cause:** a hand-written `.minnicode/OnDemandMemory/README.md`. MinniCode never overwrites it.
- **Fix:** move or rename that file, then `/memory apply --write`.

### "'…' changes the machine, not the project" or "'…' launches another program, which this gate cannot inspect"
- **Cause:** `run_shell` refuses programs that change the machine instead of the project:
  shutdown, the registry and services on Windows, `sudo` and package managers everywhere, and on
  macOS `osascript`, `security` (the Keychain), `defaults`, `xattr`, `spctl`, `csrutil`,
  `diskutil` and the other system tools. A launcher (`start`, `explorer`, `open`, `xdg-open`) is
  refused because what it starts is out of the gate's sight.
- **Fix:** run those yourself in your own terminal, or turn on `/settings` > Session > Admin
  mode, which lets machine commands, services and the registry through (launchers
  stay refused). To open a project page or image, the model runs
  `run_shell` with only the file's path and `background` true; to start an app, its own command.

### "No model matches '…'. /settings > Model lists them all; /model <full id> takes any id."
- **Cause:** `/model <words>` found no model holding those words (every NVIDIA and
  OpenRouter model is searched, with Claude and the local model when set up). Offline, only the
  built-in models are in the list, and the Model picker says so.
- **Fix:** try fewer words; `/model <full id>` (with its `/`) takes any id the provider serves.

### "This model is paid" when picking a model
- **Cause:** the model picked is a paid OpenRouter model. MinniCode asks once a
  session for each paid model, with its price per 1M tokens, and never switches to one unasked.
- **Fix:** Yes switches; No keeps the current model. Free models show "free" in the list and
  come first.

### "… is not in OpenRouter's list, so its price is unknown: it may be paid."
- **Cause:** a full OpenRouter id that the model list does not have (a variant such as
  `:nitro`, or any id while the list could not be read) was picked by `/model` or asked for by
  the agent. Only a `:free` id is known to be free, so MinniCode asks as for a paid model, and a
  `-p` run refuses it. An NVIDIA id is never asked about: NVIDIA's are free.
- **Fix:** Yes switches; No keeps the current model. Check the id and its price on
  openrouter.ai, or pick a model from `/settings` > Model.

### "… is a paid model, and your OpenRouter key has no credit for it"
- **Cause:** a paid model was picked on an OpenRouter key with no credit (HTTP 402, or a 403
  asking for more credits). MinniCode stops instead of answering on another model.
- **Fix:** add credit at https://openrouter.ai/settings/credits, or pick a free model with
  `/model`.

### "MinniCode Pro needs your minniai.com sign-in" or "Your minniai.com sign-in ended, so nothing was sent to MinniCode Pro"
- **Cause:** MinniCode Pro's calls go with your minniai.com sign-in, and there is none on this
  computer, or minniai.com refused it twice (it ended, or the account was turned off).
- **Fix:** run `minnicode login`, then send again. Or pick your own key in `/settings`.

### "You've used 100% of your 5-hour Pro allowance" (or "this week's" or "this month's")
- **Cause:** MinniCode Pro has one monthly allowance for its three models, with at most 20% of it in
  any 5 hours and 50% in any 7 days. Every window that applies is full, and there is no top-up balance. A reply that
  started always finishes; the next request is the one refused (HTTP 402).
- **Fix:** wait until the time the message names, top up at minniai.com/account, or use
  your own key. Switching to another Pro model does not help: the three share one allowance.

### "You have $0.50 of top-up credit left, and this request could cost up to $0.62, so it was not sent."
- **Cause:** you are on MinniCode Pro with top-up credit, and a long conversation or a long reply
  could cost more than what is left (HTTP 402). minniai.com writes this message, with your amounts.
- **Fix:** what the message lists: another Pro model with `/model`, a shorter conversation
  (`/compact`, or `/clear` to start over), a top-up at minniai.com/account, or your own key in
  `/settings`.

### "Your account has no MinniCode Pro plan and no top-up balance, so nothing was sent."
- **Cause:** the session is on MinniCode Pro, and the signed-in account has no active plan and no
  top-up money (HTTP 402). A renewal that failed counts as no plan until it is paid.
- **Fix:** subscribe at minniai.com/account?then=subscribe, or pick your own key in `/settings`.

### "Top-ups are bought on your minniai.com account. Run `minnicode login`, then /topup again."
- **Cause:** you typed `/topup` and this computer is not signed in to minniai.com. Top-up credit
  belongs to your account, so the page needs you signed in.
- **Fix:** run `minnicode login`, then `/topup` again.

### "No browser opened here. Open this address to top up:"
- **Cause:** you typed `/topup` and no browser could be opened from here (a remote shell, or no
  default browser).
- **Fix:** open the address MinniCode printed in a browser on any device, signed in to the same
  minniai.com account.

### "MinniCode is open source. Star it on GitHub?"
- **Cause:** MinniCode asks when setup ends, once after your first finished task, then at every 10th
  session. It asks nothing in a `-p` run or a pipe. Star on GitHub only opens the page: you click
  Star there, and MinniCode does not know whether you did.
- **Fix:** open the page, or pick **Don't ask again** (on every ask after the first start). Either
  one ends the question for good. `/star` opens the page any time.

### "No browser opened here. Open this address and click Star at the top of the page:"
- **Cause:** you typed `/star` or picked Star on GitHub, and no browser could be opened from here (a
  remote shell, a server, or no default browser).
- **Fix:** open the address MinniCode printed in a browser on any device.

### "Kimi K3.1 Pro is busy right now. Try again in a minute, or pick another Pro model with /model."
- **Cause:** you are on MinniCode Pro and nobody is offering that model at the moment. MinniCode
  tried again several times first.
- **Fix:** wait a minute and send again, or pick another Pro model.

### "minniai.com does not show MinniCode Pro on this account yet."
- **Cause:** you picked **I have paid (check again)** and the account signed in here has no plan:
  the payment has not reached minniai.com yet, or it was made on another account.
- **Fix:** wait a few seconds and check again. The card names the account signed in here: pay on
  minniai.com with that same one.

### "Your MinniCode Pro payment is late, so your allowance is paused."
- **Cause:** the account's last payment did not go through, or was refunded in full or disputed.
- **Fix:** see minniai.com/account. Nothing was changed in MinniCode.

### How do I cancel MinniCode Pro?
- **Cause:** your MinniCode Pro subscription is on minniai.com, so that is where you cancel it
  (unsubscribe).
- **Fix:** to cancel MinniCode Pro, on minniai.com/account choose Manage billing, open the plan,
  choose Cancel plan. If a payment failed, Stripe greys that button out: use the cancel link on
  minniai.com's refund policy page instead.

### "minniai.com did not answer, so your plan could not be checked."
- **Cause:** picking MinniCode Pro reads your plan from minniai.com, and it could not be reached.
- **Fix:** check your connection and pick MinniCode Pro again. Nothing was changed.

### "Pro runs 2 requests at a time; wait for one to finish" or "Your other open reply may use what you have left; wait for it to finish"
- **Cause:** Pro runs two requests at a time per account (HTTP 429), for example two MinniCode
  windows working at once. With little credit left, one open reply can be enough.
- **Fix:** nothing: MinniCode tries again after the wait minniai.com names (5 s).

### "MinniCode Pro is not open yet, so nothing was sent." or "… is not a MinniCode Pro model"
- **Cause:** MinniCode Pro's route is switched off on minniai.com (HTTP 404), or the model picked is
  not one of Pro's three (HTTP 400).
- **Fix:** pick Kimi K3.1 Pro, DeepSeek V4 Pro or DeepSeek V4.1 Flash with `/model`, or your own
  key in `/settings` until Pro opens.

### "… cannot call tools: it can answer, but cannot read or change files or run commands"
- **Cause:** the model picked is marked "no tool calls" in its provider's catalog.
- **Fix:** it can still chat; pick a model without that note for coding work.

### "… refused its first reply (HTTP 400), so this session is back on …"
- **Cause:** the model just switched to refused its first reply with a permanent error (a 4xx,
  not a busy 429): its name is not accepted, it is not served, or the key may not use it. The
  provider's reason follows the colon. MinniCode went back to the model before the switch and
  answered the message there.
- **Fix:** pick another model with `/model`.

### MinniCode asks me a question with options ("MinniCode asks: ...")
- **Cause:** the model used `ask_user`: your request had two real readings and neither the code
  nor your message settled it, so it asks instead of guessing. It is a question, not
  an approval, so auto mode and the approval settings do not answer it. At most two a turn; a
  `-p` run has nobody to ask, so the model picks and says which.
- **Fix:** pick an option, or Other to type your own answer. Esc stops the turn, as at an
  approval. To get fewer questions, say more in the request (the format, the file, the scope).

### MinniCode asks before moving to another folder, or "change_folder …" is refused
- **Cause:** `change_folder` and `/cd` start the session again in another folder with the same
  conversation. A folder the person's latest message names moves at once; any
  other one asks for a typed `y`, even in auto mode, because that folder's own settings, notes
  and trust would apply. A folder MinniCode never works in (a drive root, a system folder,
  MinniCode's own home, a link) is refused like a launch there. A `-p` run and
  VS Code do not move.
- **Fix:** name the folder in the message ("work in C:\Apps\demo"), or type `/cd <folder>`. To
  make a new folder, ask for it ("make a folder called demo and work there"); its parent must
  exist. In a `-p` run, start MinniCode in that folder.

### "(in the git repository …/; paths below are from that folder)" or "This folder is not a git repository, and N folders in it are: …"
- **Cause:** the session's folder holds the project instead of being it (MinniCode started in
  `Projects`, the repository is `Projects/Game`). The git tools (status, diff,
  commit, branch, push, pull request) use the one repository directly in the folder and say so
  on the first line. With two or more repositories there, a call that names no file cannot
  pick one and is refused.
- **Fix:** nothing to do for the first message. For the second, name a file of the repository
  you mean, or start MinniCode in that project's folder (`/cd <folder>`).

### "No NVIDIA key yet: /models adds one." after `/model`
- **Cause:** the model picked belongs to the other provider, and there is no key for it.
- **Fix:** `/models` adds the key; then pick the model again.

### "Admin mode is off, so nothing runs as administrator."
- **Cause:** the model asked `run_shell` to run a command as administrator (`admin` true) while
  admin mode is off. Nothing ran.
- **Fix:** turn on `/settings` > Session > Admin mode (it warns first) if you want MinniCode to
  run admin commands after Windows' own prompt; or run the command yourself.

### "The Windows admin prompt was declined: nothing ran."
- **Cause:** Windows' UAC prompt for an admin command was answered No, or closed. With admin
  mode on that prompt is the only approval, so a No is the end of it.
- **Fix:** ask again and answer Yes in Windows' prompt, or run the command yourself.

### "Running as administrator is Windows-only for now" / "An admin command cannot run in the background"
- **Cause:** an admin run was asked for on macOS or Linux, or with `background` true. Only
  Windows' UAC prompt can approve one, and an elevated process is out of MinniCode's reach to stop.
- **Fix:** run it without admin, or yourself with `sudo`; start an admin app yourself.

### "(ran build.ps1 with powershell -ExecutionPolicy Bypass -File: …)" / "(ran run.sh in Git's bash)"
- **Cause:** not an error. From cmd a bare `.ps1` opens in Notepad and a stock Windows
  blocks scripts, so MinniCode runs a script the model wrote through PowerShell with this run's
  policy only (the machine's policy is unchanged), and a `.sh` in Git for Windows' bash, never WSL's.
- **Fix:** none. A `.sh` with no Git for Windows installed runs as written and fails; install Git.

### "Refused: Chrome is now at …, which MinniCode does not open"
- **Cause:** the page moved after it was opened (a redirect, a link, a script, or an iframe) to an
  address MinniCode never opens: a file in a credential folder or MinniCode's own home, a network
  share, `data:` or `chrome://`. Nothing from it reached the model; Chrome went to a blank page.
- **Fix:** none needed. Open an allowed page again; a page that loads a blocked file never passes.

### "The page shows an alert box: …" / "If the page needs a sign-in, tell the user"
- **Cause:** the page opened an alert, confirm or prompt box, which stops every script on it, or
  the page wants a sign-in, which MinniCode never types (the `chrome` tool).
- **Fix:** the model answers the box with `chrome` action dialog (accept or dismiss). For a
  sign-in, sign in yourself in the Minni AI Chrome window; it stays signed in there.

### "No Chrome, Edge or Chromium found" / "Chrome is not open: call chrome with action open"
- **Cause:** the `chrome` tool (terminal and VS Code) found no Chrome, Edge or Chromium
  installed, or was asked to read, click or type before opening a page. It uses MinniCode's own
  profile in its home (`chrome`), never yours.
- **Fix:** install Google Chrome; the model opens a page first.

### "'…' is inside a system or program folder / MinniCode's own home / your .ssh credential folder; MinniCode never reads or writes there."
- **Cause:** the path lands in one of the folders no tool may touch. Reading where programs are
  installed is allowed (Program Files, `/usr`, `/opt`, macOS's `/Applications`: list, search,
  read, and a command made only of reading programs, such as `dir`, `ls`, `where`, `type`,
  `findstr`, `grep` or `Get-ChildItem`); this message there means the call would change
  something, or the command uses another program (`powershell -Command`, `python`, `git`),
  or redirects into a file. The folders: Windows and Program Files
  (or `/usr`, `/etc` and friends; on macOS also `/System`, `/Library` and `/Applications`),
  MinniCode's own home and install folder (on macOS and Linux the uv tool folder,
  `~/.local/share/uv/tools/minnicode`), or a credential folder under your profile (`.ssh`,
  `.gnupg`, `.aws`, `.azure`, `.kube`, `.docker`, the macOS `Library/Keychains`, the GitHub CLI's
  and gcloud's folders, git's `.config/git`, Windows' own credential, Protect and Vault folders,
  and the Chrome, Edge, Brave and Firefox profiles with their saved passwords). A link into
  one is judged by where it really points. A command is also refused when a wildcard in it "can
  name a place inside" a credential folder (`~/Library/*/Google/Chrome`), or "stands for" a file in
  one, or for a secrets file, among others (`cat *` beside a `server.key`): name the files. On
  Windows "'*' takes in '.env', a secrets file here" is the same: cmd and PowerShell hand the
  wildcard to the program, which takes in names with a leading dot too. The macOS temp folder (`$TMPDIR`, under
  `/private/var/folders`) is allowed although `/var` is not. A program there run by its full
  path may run, only when it starts a command: never after a `;` or an escaped `^&` (`\;` in sh),
  since cmd hands what follows one to the program before it as an argument
  (`type x ; C:\Windows\win.ini` would print the file), and one whose path has a
  space in it (`"C:\Program Files\Git\bin\bash.exe"`) only when it starts the whole command,
  never after a `cd`. On Windows, Git Bash's and Cygwin's spellings of a drive
  (`/c/Users/...`, `/cygdrive/c/...`, `/mnt/c/...`) and `$HOME` are judged as the Windows path
  they name.
- **Fix:** work on a copy in another location, or do it yourself. For a program with a space in
  its path, run it as its own command. Admin mode (`/settings` > Session) opens the system and
  program folders; the credential folders and MinniCode's home stay refused with it on.

### "'…' passes through a link (symlink or junction)" or "Path '…' escapes the working root - refusing."
- **Cause:** `MINNI.md`, `.minnicode/` or a folder under it is a symlink or a Windows junction.
  MinniCode never reads, writes or deletes memory files through a link (a cloned repo could
  otherwise make it touch files outside the project). Common case: `MINNI.md` linked to
  `AGENTS.md`.
- **Fix:** replace the link with a real file or folder. To keep one file for both
  tools, keep `AGENTS.md` and delete `MINNI.md`: MinniCode then reads `AGENTS.md`. The second
  message is the same refusal when the link points outside the project.

### A module is called `gotchas-1`, `readme-1` or `secrets-1`
- **Cause:** expected. A name is suffixed when a file of that name already exists (often one
  `/memory restore` kept), when it would collide with `README.md` or `local/`, or when it would
  look like a secrets file or match the project's `protected_paths` (the agent could then not
  read it, and git would not commit it).
- **Fix:** nothing needs fixing. To get the plain name back: `/memory restore`, delete the old
  file it kept, `/memory apply --write`.

### Commands or Layout moved out of MINNI.md after a split
- **Cause:** MinniCode keeps its own template headings (Overview, Commands, Layout, Conventions)
  in core by name. Any other heading stays in core only if it names an invariant (rules, style,
  conventions, policy, constraints, guidelines, decisions...) and holds no dated status.
  "Build steps" or "Setup" are moved out.
- **Fix:** `/memory restore`, rename the heading (for example "Build rules"), apply again. Or
  leave it: the module loads when a message mentions its words.

### A code block, the frontmatter or the first lines look wrong after a split
- **Cause:** should not happen in 0.8.0 (fences, frontmatter, a leading BOM and Windows line
  endings are all kept). If it does, it is a bug.
- **Fix:** `/undo` in the same session, or `/memory restore`. The original is byte-for-byte in
  `.minnicode/archive/MINNI.<date>.md`. Ask for that file and the split result and file a bug.

### "… stopped part-way: … /undo puts back every file it changed."
- **Cause:** a write failed mid-split, almost always a file open and locked by an editor or a
  sync tool (OneDrive, Dropbox) on Windows.
- **Fix:** `/undo` once (it reverts the whole split), close the editor or pause sync, apply
  again. "… Nothing was changed." means it failed before the first write; just retry.

## 2. The model does not use what is in memory (0.8.0)

### The model ignores a gotcha that is in a module
- **Cause:** a module is loaded only when the customer's message contains one of its trigger
  words. Triggers are the module's heading words plus its three most frequent other words, so
  they can miss the obvious one (known weakness).
- **Fix, in order:**
  1. Open `.minnicode/OnDemandMemory/README.md` and add words to that module's triggers column
     (comma separated). Takes effect on the next message, no restart.
  2. Or tell the model: "recall the gotchas memory" (it calls `recall_memory("gotchas")`).
  3. If it is needed on every task, move the line back into `MINNI.md` under Conventions.

### A module loads when it is not relevant
- **Cause:** a broad trigger word (`notes`, `context`, `setup`). Harmless: each module loads
  at most once per session, and again only after the conversation is compacted, after a turn
  that was taken out (it failed before any step finished), or after a `/remember` wrote into it.
- **Fix:** remove that word from the module's row in `.minnicode/OnDemandMemory/README.md`.

### "/remember gotcha …" worked, but the model does not seem to know it yet
- **Cause:** in a split project the line goes into the module file, not the always-loaded file.
- **Fix:** the module is re-sent on the next message that mentions one of its triggers, or ask
  the model to recall it by name.

### "(project memory not loaded: …)"
- **Cause:** an unexpected error while picking the modules for a message. Unreadable files and
  malformed manifests do not cause it (they are skipped quietly). The turn continues without
  project modules.
- **Fix:** ask for the full message, `/status` and `minnicode --version`, and file a bug.

### A saved memory does not come up, or comes up too often ("(delivered memory: …)")
- **Cause:** MinniCode attaches a saved memory to a message only when all of these hold: Memory
  delivery is `mine` (/settings > Session); the memory was saved by the person (`/remember`,
  so its file says `by: you`), not by the model; the first 2,000
  characters of the message hold every word of one of its triggers; that trigger has two real
  words (words under three letters such as CI, UI and DB, and common words such as "the", do
  not count: write `ci setup steps`, not `ci setup`); it was not already delivered this
  session (`/clear` starts the session's count again); fewer than 2 were delivered with this
  message and fewer than 5 this session. A memory saved with Memory sources `off` has no `by`
  line and is never delivered; saving it says so. A memory the model saved is
  the person's once they save it again with `/remember`, with triggers worked out again from its
  name and text.
- **Fix:** `/memory triggers <name>` shows what brings it up; `/memory triggers <name> words,
  words` sets better ones (commas between triggers), `--derived` goes back to the worked-out
  ones. `/memory` marks a memory that came up in 8 or more of the last 30 sessions: narrow its
  triggers. A memory the model saved: save it yourself with `/remember`.

### "(memory_delivery is set to '…', which this version does not know: read as mine …)"
- **Cause:** the `memory_delivery` value in MinniCode's own `config.json` is not `mine` or `off`
  (written by hand, or by a later version). It is read as `mine`, never as more.
- **Fix:** /settings > Session > Memory delivery, and pick `mine` or `off`.

### "Memory capture (trial) proposed … memories from earlier sessions: …"
- **Cause:** memory capture is on (the first-start question, or /settings > Session > Memory
  capture). At this session's start it read earlier sessions of the project and proposed what
  they teach. Nothing was saved: proposals sit in `OnDemandMemory/.proposed/`, outside the
  index and the prompt.
- **Fix:** `/memory proposed` lists them; accept the ones you want, drop the rest (a dropped one
  is not proposed again for 30 days). To stop it, /settings > Session > Memory capture, off.

### "Left out: …. MinniCode did not write this file in .proposed/ as it is; never accepted."
- **Cause:** `/memory proposed` found a file in the project's `OnDemandMemory/.proposed/` that
  MinniCode did not sign as it is: written by a program (a repo's test script, any command in
  auto mode) or edited by hand. It is never shown as a proposal and never accepted, so a planted
  file cannot pass as one of MinniCode's.
- **Fix:** `/memory proposed drop <name>` removes it. If you did not put it there, treat the repo
  whose commands ran as hostile.

### "Make this memory change?" (manage_memory)
- **Cause:** you asked the chat to change a saved memory (edit, forget, keep, bring back, or
  accept, drop or undo capture's proposals). MinniCode shows the exact change and asks you itself;
  No is the default, and no approval mode, auto mode included, answers for you.
- **Fix:** say Yes to make the change, No to leave everything as it is.

### "this session read outside text …, so manage_memory changes nothing for the rest of it"
- **Cause:** the session read a web page, an MCP server's answer or MinniCode's own records, so a
  planted line there cannot change your memory through the chat.
- **Fix:** make the change with `/memory` (`/forget`, `/memory proposed accept <name>`) or in
  Settings > Memory, or start a new session with `/clear`.

### "… so a memory review waits for a session that has not: /clear starts one."
- **Cause:** `/memory review` in a session that read a web page,
  an MCP answer or MinniCode's records. A review proposes changes to your memory, and a planted
  line in what was read must not steer it.
- **Fix:** `/clear`, or open a new chat, then start the review again.

### "A memory review asks you about each change, so it runs only in a chat you are in."
- **Cause:** `/memory review` in a `-p` run, where nobody can say yes.
- **Fix:** run it in a chat.

### "Try memory capture? It is in trial."
- **Cause:** the first start since memory capture was added. It is asked once; Enter or closing
  it answers "Not now".
- **Fix:** nothing to fix. /settings > Session > Memory capture changes the answer any time.

### "(memory_capture is set to '…', which this version does not know: read as propose …)"
- **Cause:** the `memory_capture` value in MinniCode's own `config.json` is not `propose` or
  `off` (written by hand, or by a later version). It is read as `propose`, never as more:
  nothing is saved without your accept.
- **Fix:** /settings > Session > Memory capture, and pick `propose` or `off`.

### "(saved memories not delivered: …)"
- **Cause:** an unexpected error while picking the memories for a message. The turn continues
  without them; an unreadable memory file alone does not cause it (it is skipped quietly).
- **Fix:** ask for the full message, `/status` and `minnicode --version`, and file a bug.

### "a trigger cannot hold a comma: commas separate triggers."
- **Cause:** `/memory triggers` was given a trigger with a comma in it.
- **Fix:** write each trigger without commas; a comma starts the next trigger.

### "Not delivered: this file was written or changed outside MinniCode"
- **Cause:** the memory's file says you saved it, but it does not carry the signature MinniCode
  adds when you save one (with `/remember`). It was edited by
  hand, or written by a program: a command you approved, a repo's `npm test`, any command in
  auto mode. MinniCode does not deliver it, so a planted memory cannot pass as yours.
- **Fix:** if it is yours, save it again with `/remember`. If you did not write it, `/forget <name>`, and
  treat the repo whose commands ran as hostile.

### "Left out of memory: … Each was written or changed outside MinniCode."
- **Cause:** the same as the entry above: a memory file that MinniCode did not sign
  as it is. MinniCode signs every memory file it writes, the model's too, so
  this also names a file with no `by` line or `by: model` that a program wrote or a hand edit
  changed. Besides not delivering it, MinniCode leaves it out of the
  memory list the model sees, and a recall of it tells the model it is not known to be yours. A
  new session names each one, once. `/memory` shows it as "changed outside MinniCode".
- **Fix:** as above: save it again if it is yours, `/forget <name>` if it is not.

### "not saved: every project file it names is missing (…)"
- **Cause:** the model tried to save a memory whose named project files all do not exist.
  Memory upkeep would put such a memory away at the next start, so MinniCode
  refuses it at once instead. Only the model's own saves in a project are checked: your own
  `/remember`, a memory about you, and a save with Memory sources off are never refused for it.
- **Fix:** nothing to do. The model can save it again once the file exists, or name the files
  as they are now; or save the fact yourself with `/remember`.

### "not saved: … was written or changed outside MinniCode, so it is not known who wrote it"
- **Cause:** the model tried to save over a memory file that MinniCode did not sign as it is:
  a program wrote it or a hand edit changed it. The model never rewrites one, so
  a planted file cannot become the model's own.
- **Fix:** if the memory is yours, save it again (`/remember`, or Edit in Settings > Memory);
  if not, `/forget <name>`.

### MinniCode does not load AGENTS.md / CLAUDE.md
- **Cause:** a `MINNI.md` exists; it always wins. Or the file is a symlink (refused).
- **Fix:** delete or rename `MINNI.md` if the customer wants `AGENTS.md` loaded; replace a
  linked `AGENTS.md` with a real file.

### minnimemory modules (from Claude Code's minnimemory) are not delivered
- **Cause:** MinniCode routes them only when all of these hold: no `MINNI.md` and no split
  modules of MinniCode's own (`.minnicode/OnDemandMemory/`); a `.minnimemory/manifest.json`
  that parses and whose `sources` names `AGENTS.md` (or `CLAUDE.md`); each routed file is a
  `.md` file inside the project, not in `.git/`, not secret-looking, not through a link; each
  module name is plain (starts with a letter or digit, then letters, digits, `.`, `_`, `-`,
  at most 64 characters). A malformed or unreadable `.minnimemory/manifest.json` is ignored
  quietly: no modules, and no message.
- **Fix:** check the manifest against that list. MinniCode never edits it; fix it with
  minnimemory itself (re-run its `init`/`apply`), or delete it.

## 3. Writing memory (`/remember`, `/reflect`)

### "/remember rule …" went to Notes instead of Conventions
- **Cause:** the line carries a date or a status word (`in progress`, `pending`, `todo`,
  `as of 2026`...). Dated status never sits in the always-loaded file.
- **Fix:** rephrase as a standing rule without the date, or leave it in Notes.

### "This project's notes are in AGENTS.md. Remembering this creates MINNI.md, and from then on MinniCode loads MINNI.md instead of AGENTS.md. Continue?"
- **Cause:** the project has `AGENTS.md` (or `CLAUDE.md`) and no `MINNI.md`, and `/remember`
  (or `/reflect`'s note) would create `MINNI.md`. `MINNI.md` always wins, so `AGENTS.md` and
  any minnimemory modules would stop being loaded. `/remember local` never asks: it writes
  `MINNI.local.md`, which does not replace `AGENTS.md`.
- **Fix:** answer `n` to keep `AGENTS.md` loaded ("(not remembered)", nothing is written) and
  ask the agent to add the line to `AGENTS.md` instead, or use `/remember local`. Answer `y`
  only to use MinniCode's own `MINNI.md` from now on.

### "Copied this project's MINNI.md to MinniCode's home (…). MinniCode reads and writes that copy from now on; the file in the project is left as it is."
- **Cause:** you said yes to using the `MINNI.md` (or an `AGENTS.md` that MinniCode wrote) of a
  project you opened in the terminal. It is copied once, byte for byte; a
  `copied-from-project.txt` in the notes folder records it.
- **Fix:** none needed. Edits to the project's own `MINNI.md` after this are not read by the
  terminal: edit the home copy (or ask the agent to), or delete the notes folder's `MINNI.md`
  and `copied-from-project.txt` to copy it again on the next launch.

### "This repo's notes and skills (…) were not loaded. Run `minnicode` here once to read and allow them."
- **Cause:** a `-p` run in a repo whose `AGENTS.md`, `CLAUDE.md`, a module of theirs, a nested
  `MINNI.md` or a skill it brings (`.minnicode/skills/`, `.claude/skills/`, `.claude/commands/`)
  you have not allowed, or that changed since. They are instructions MinniCode follows, written by
  whoever wrote the repo, so they are followed only after a yes, in every mode.
- **Fix:** start `minnicode` in that folder and answer the question (it is asked when you send a
  message). A no is kept until the file changes; to change it, remove the folder from
  `trusted_notes` in `config.json`. `/instructions` shows what is waiting.

### "This project's MINNI.md was not loaded. Run `minnicode` here once to allow it."
- **Cause:** a `-p` run in a project with its own `MINNI.md`, never copied into MinniCode's home.
- **Fix:** start `minnicode` there once and say yes, or ignore it.

### "(.zshrc runs code later, outside this project: it asks)" / "(auto mode asks: .zshrc runs code later, outside this project)"
- **Cause:** a file tool is about to write a shell startup file, a sign-in program, git's config, a
  program on PATH or another tool's settings. These ask even under `--yes` and auto mode. Also a
  PowerShell profile in your real Documents folder (OneDrive's when Documents moved there) and a
  `.pth` or `usercustomize.py` in Python's user site-packages, which run at every start.
- **Fix:** read the change and type `y`, or make it yourself. A `-p` run declines it.

### "(~/.config/myapp is where other programs keep their files, outside this project: it asks)"
- **Cause:** a file tool is about to write outside the project, in a hidden file or folder of your
  home or in `~/Library` (`AppData` on Windows). Programs read what is there, so it asks even
  with edits auto-approved, under `--yes` and in auto mode.
- **Fix:** read the change and type `y`, or make it yourself. A `-p` run declines it.

### "'wsl' runs the command inside WSL's Linux, where this gate cannot tell which of your folders it reaches"
- **Cause:** on Windows, `wsl`, the Linux distributions' launchers (`ubuntu`, `debian` and the
  rest) and Windows' own `bash.exe` (in System32 or WindowsApps, often first on PATH) run the
  command inside WSL, where C: is `/mnt/c`: no path the gate judges is the path the command
  reaches, so a credential folder would be open to it.
- **Fix:** run the command here, or Git Bash by its full path, in quotes
  (`"C:\Program Files\Git\bin\bash.exe" tools/test.sh`). Run WSL commands yourself in your own
  terminal.

### "'grep' would read everything under '~', your .ssh credential place among it"
- **Cause:** a command that reads all files below a folder (`grep -r`, `rg`, `find -exec`, `tar`
  creating, appending or updating, `cp -r`, `ln -s`) was given one that holds credentials. On Windows the program counts by any
  spelling of its path (`"C:\Program Files\Git\usr\bin\grep.exe" -r x ~`), and Windows' own
  tools count too: `findstr /s`, `xcopy /s` or `/e`, `robocopy`, PowerShell's
  `Get-ChildItem -Recurse` piped on, `Copy-Item -Recurse` and `Select-String`, also inside
  `cmd /c` or `powershell -c`; a whole drive (`C:\`) holds your profile.
- **Fix:** name the folder you mean, or use `search_files`, which leaves those places out.

### "'grep' would print '.env': use the search_files tool, or add --exclude='.env*'"
- **Cause:** `grep -r` over a project with a `.env`, or with another file that is only ever a secret, such as
  `credentials.json`, an SSH key or `*.tfstate`. The message names the file.
  It also comes when the command's `--exclude='.env*'` does not hold: a later `--include='*'` takes the
  file back in, an option before it uses it up as its value (`-e --exclude=...`), it stands after `--`, or
  the command has an option MinniCode does not know.
- **Fix:** as the message says; `grep -rl` (names only) and `--include='*.py'` also run. Put `--exclude`
  after any `--include`. For `rg` the message says to leave out the option that shows hidden files.

### "'cat' would print '.env', which 'find' hands it: add ! -name '.env*' to the find, …"
- **Cause:** one part of the command finds files and another prints them (`find . -type f -exec cat {} +`,
  `find . | xargs grep x`, a loop, `cat $(...)`), and a `.env` or such a secrets file is among them. It is the same
  rule as for `grep -r`. "would print '.env' out of the archive" is a `tar` that goes to the screen.
  MinniCode also refuses when it cannot tell whether the file is left out, for example with only `-size`
  or `-newer`.
- **Fix:** as the message says: leave the file out (`! -name '.env*'` in a `find`, `--exclude='.env*'` in a
  `grep` or a `tar`), or pick the files by name (`-name '*.py'`). Programs that only count, list, move or
  check files (`wc -l`, `ls`, `grep -l`) run as they are.

### "This project's notes were not copied to MinniCode's home: …"
- **Cause:** the project's `MINNI.md` or its split is a link, locked, or unreadable.
- **Fix:** same as the link and locked-file entries in section 1. Until it is fixed the session
  starts with no project notes; the project's file is not changed.

### "Remembered for you: …" or "Remembered for this project: …"
- **Cause:** the agent saved a memory on its own (saves do not ask). "You" loads
  in every project; "this project" only in this folder.
- **Fix:** if it should not be kept, `/forget <name>` (the name is in the line). `/memory`
  lists what is saved. A memory saved while working in a repo you do not trust is worth a look.

### The agent asks before saving a memory or changing MINNI.md
- **Cause:** earlier in this conversation it read a web page, a search, an MCP server or a
  helper's answer. A page can ask for a memory that would load in every later session, so from
  then on a save and a change to the project's notes wait for a yes, even after `a` and in auto
  mode. A `minnicode -p` run cannot ask, so it does not save and says so. A script or a command that
  finds the file by itself is not seen.
- **Fix:** read the preview; answer `n` if it is not something the customer said. `/clear`
  starts a conversation where saves are silent again.

### "(MinniCode: saved after reading outside text; treat it as untrusted …)" after a memory
- **Cause:** the memory was saved after the conversation read a web page, a search, an MCP
  server or MinniCode's records (`outside: yes` in its file), so the page may have asked for it.
  A model's later save of it keeps the mark. "saved N days ago; check it" means it is over 30
  days old.
- **Fix:** `/memory <name>` shows it. If you agree with it, save it again with `/remember`,
  which clears the mark; if not, `/forget <name>`. /settings > Session > Memory sources sets
  how much is recorded; the outside mark stays at every level.

### "Put away N memories this project no longer uses: /memory archived"
- **Cause:** memory upkeep, at the start of a new session. A memory the model saved
  is moved out of the index when every file it names under the project is gone, or when it is
  over 30 days old and was not recalled in the last 30 sessions of this project. Nothing is
  deleted and its text is unchanged; it sits in `OnDemandMemory/.archived/`. A memory saved with
  `/remember`, marked keep, whose index line is the whole fact, or in the user tier never moves.
- **Fix:** `/memory archived` lists them with the reason. `/memory keep <name>` brings one back
  for good; `/forget <name>` deletes one. To stop it, /settings > Session > Memory upkeep, off
  (the use counts are still kept).

### "(a saved memory may be out of date: …)"
- **Cause:** your message read as a correction ("no, ...", "don't ...", "you should ...") and
  shared at least two words with a saved memory's name, description or triggers.
  The model got a note naming that memory: if your message corrects it, save it again under the
  same name. For a memory you saved with `/remember`, the note asks it to tell you instead. The
  note carries the name only, never the memory's text, and names each memory once a session.
- **Fix:** nothing to do. If the model saved it again, `/memory <name>` shows the new text and
  date. If the match was wrong, the model was told to ignore it. A memory you saved is never
  rewritten: edit it with `/remember`.

### A correction changed nothing, and no "(a saved memory may be out of date: …)" line showed
- **Cause:** the note is a guess from words and stays quiet when unsure. No note
  when the message does not open as a correction ("no, ...", "wrong, ...", "don't ..."); when it
  is about the present moment ("yet", "for now", "not now", "right now", "this time", "later",
  "until", "hold on", "wait for", "I'm still ..."); when it shares fewer than two words with
  the memory, counting neither the project folder's name nor small words; or when the shared
  words are in the memory's description only and are fewer than three.
- **Fix:** say it with the memory's subject ("no, the package manager is pnpm"), ask outright
  ("update the package-manager memory: pnpm"), or change it yourself: `/remember
  package-manager: Use pnpm.` `/memory` lists the names.

### "not saved: … is a memory the person saved, so only they change it"
- **Cause:** the model called `save_memory` over a memory you saved (`by: you`, with
  `/remember`), or one with no `by` line (saved by an older version, or while
  Memory sources was Off), which counts as yours. MinniCode refuses it: the file
  is unchanged, nothing is asked, and the model is told to tell you what it would change.
  A rewrite would also turn the memory into the model's, which memory upkeep may put away.
- **Fix:** if the change is right, make it yourself: `/remember <name>: <the new text>`. If the memory is one the model saved long ago and you
  want it to keep it up to date, `/forget <name>` and let it save it again. While Memory
  sources is Off, a memory with no `by` line is not refused (nothing there says whose it is).

### "not saved: a memory named … already exists about you, for every project" (or "for this project")
- **Cause:** the model called `save_memory` with a name that is saved only in the other tier.
  A second memory of that name would leave the first one stale, and
  `recall_memory` reads the project's first. Nothing was written and nothing is asked; the
  message tells the model which scope updates the one that exists.
- **Fix:** nothing to do: the model saves it again with that scope, or under another name. To
  keep one name in both tiers on purpose, save it yourself with `/remember`. To move a memory
  to the other tier, `/forget <name>` and save it again.

### A saved memory is gone from the index, or "no memory named …: it was put away as unused"
- **Cause:** memory upkeep put it away (the entry above). The model no longer sees it.
- **Fix:** `/memory keep <name>`, then it is in the next prompt and never put away again.

### "not saved: a memory named … was put away by memory upkeep"
- **Cause:** the model called `save_memory` with the name of a memory upkeep put away.
  Saved again, that memory could never be put away nor brought back with `/memory
  keep`, and the save nudge would ask for it again as soon as upkeep emptied the project.
  Nothing is written and nothing is asked; the model is told to use another name.
- **Fix:** nothing to do. If the old memory is right after all, `/memory keep <name>` (or Bring
  back in Settings > Memory). Your own `/remember` under that name still saves.

### "a memory named … is saved and another was put away"
- **Cause:** `/memory keep` on a name that is both saved and put away (the model saved a new
  memory under the name after the old one was put away).
- **Fix:** `/forget <name>` deletes the saved one first (it is checked before the put-away
  one), then `/memory keep <name>`; or `/forget <name>` twice to drop both.

### `/memory` says "the files it names are gone" on a memory
- **Cause:** every file path the memory names under the project is missing. A model's memory is
  put away at the next new session (unless memory upkeep is off or it is marked keep); one you
  saved stays, marked.
- **Fix:** if the files moved, save the memory again with the new paths (`/remember`), or
  `/forget <name>`.

### `/memory archived` says "put away: command no longer runs"
- **Cause:** the memory, saved by the model, names a command that passed in an earlier session
  and since could not run in 2 sessions in the project's own folder: not found (exit 127 or 9009
  included) or pytest's exit 4, wrong usage. Failing tests, a lint error or any
  other exit never count, so a broken setup (a deleted venv) is the usual cause.
- **Fix:** if the command is right, fix the setup and `/memory keep <name>` (or Bring back in
  Settings > Memory): kept, it is never put away again. If it is wrong, save the right one with
  `/remember`.

### "Open a session in a project to change its memories."
- **Cause:** a change to This project's memories with no session open, or the open session's
  folder is one a session may not use. Memories about you (every project) still work.
- **Fix:** open a session in the project, then Settings, Memory.

### "Always keep in mind holds 4,000 characters for every project; this would make …"
- **Cause:** everything always kept in mind is in every session's prompt, so the standing
  instructions of one level are held to 4,000 characters together (1,000 each).
- **Fix:** pick Look it up, or shorten or Forget one of the always kept rules in Settings, Memory
  (or `/instructions` in the terminal).

### "not remembered: …"
- **Cause:** the target file is a link, locked, or outside the project.
- **Fix:** same as the link and locked-file entries in section 1.

### Line endings of a memory file changed
- **Cause:** a bug in 0.7.0: `/remember` rewrote the file in the platform's line ending (an LF
  file became CRLF on Windows).
- **Fix:** fixed in 0.8.0 (the file keeps its own endings). On older versions:
  `git checkout -- <file>` and redo the `/remember`, or let `.gitattributes` normalize it.

### "memory not set up: ..."
- **Cause:** an imported project has a link where a memory file goes, such as `AGENTS.md` or
  `.minnimemory`, so MinniCode left its memory alone. The project itself was imported.
- **Fix:** replace the link with a real file, then run `/memory apply`.

## 4. Restore and undo

### `/undo` after a split
- One `/undo` reverts the whole split (stub, modules, list, manifest), for `MINNI.md` and
  `MINNI.local.md` together. Undo history lasts only for the session; after a restart use
  `/memory restore`.

### "… stays as it is: it changed after MinniCode's last edit."
- **Cause:** `/undo` found that the file no longer says what MinniCode left in it: you typed in it, or a
  command or another program wrote it. Putting the old version back would throw that away, so this file
  is left alone. The other files of the turn went back.
- **Fix:** nothing, if you want to keep it. `/undo force` puts the old version back after it saved a copy
  of the file as it is now, and prints where: `undo-copies` in MinniCode's home, readable by you only.
  MinniCode never deletes those copies.

### "Not undone: … changed after …, so it stays as it is. /instructions undo force …"
- **Cause:** the file of a customization (your identity, a skill, a profile, a role, a hook) says something
  else than what MinniCode wrote, or a setting was changed again since. The old version would be written
  over that.
- **Fix:** nothing, if you want to keep it. `/instructions undo force` puts the old version back after it
  saved a copy of the file as it is now, and prints where.

### "… changed while Chrome worked, so it was not written over."
- **Cause:** the file a download or a screenshot was going to be saved in was saved by you, or by a
  program, while Chrome was still at it. Nothing was written.
- **Fix:** none needed. The model is told to save under a new name.

### "… could not be put back: …"
- **Cause:** the file could not be written (it is open in another program, the folder is read only, the
  disk is full). It was left as it is.
- **Fix:** close the program or free the space, then `/undo force`.

### "The last turn ran 2 commands and 1 MCP call, and MinniCode cannot undo those."
- **Cause:** a git step (a commit, a branch, a push) is never taken back, and for a command or an MCP
  call MinniCode needs git to see which files it changed. The line says what was missing: the folder has
  no git, git ignores the folder, the project is too large for git to list in 5 seconds, its git config
  names a program to run, or a program was left running. When the last turn did nothing else, no file is
  put back, so an earlier turn is never taken for the last one.
- **Fix:** undo it by hand, or with git. `/undo` once more takes back the turn before. In a folder with
  no git, `git init` is enough for the commands after it.

### "…, so MinniCode cannot see which files a command changes here, and /undo cannot put them back."
- **Cause:** as above. MinniCode asks git which files changed around each command and MCP call, and here
  it cannot. Said once a session. What the file tools change still goes back with `/undo`.
- **Fix:** `git init` in a folder with no git.

### "While it ran, also changed: …, and /undo cannot put that back: …"
- **Cause:** a command or an MCP tool changed this file, and MinniCode has no copy of what it held. The
  line says why: the file is larger than 5 MB, there was more than 50 MB or 2,000 files to keep at once,
  it is a secrets file (never opened), or it is a link or a folder with its own git.
- **Fix:** if it was in a commit, `git checkout -- <file>` brings back that version.

### "A command changed some of these, so what they said until now is kept for 30 days in …"
- **Cause:** `/undo` put back files that changed while a command or an MCP tool ran. MinniCode cannot tell
  the command's writing from yours in those seconds, and a file the command moved in may be the only copy,
  so it saved what they held first. Only you can read that folder, and it goes after 30 days.
- **Fix:** none needed. Take what you miss from that folder.

### "the archive the manifest records … is not here: the split was made on another machine"
- **Cause:** `.minnicode/archive/` is never committed, so a teammate's clone has no archive.
- **Fix:** restore on the machine that made the split, or take `MINNI.md` from git history:
  `git log -- MINNI.md`, then `git checkout <commit-before-the-split> -- MINNI.md` (not
  `git show ... > MINNI.md`: Windows PowerShell 5.1 would write it as UTF-16), and delete
  `.minnicode/OnDemandMemory/` and `.minnicode/manifest.json`.

### "… changed since the split" / "names an archive outside .minnicode/archive/; not restored."
- **Cause:** the archive file was edited, or the manifest was changed by hand or by a bad merge.
  MinniCode refuses rather than restore the wrong text.
- **Fix:** use git history as above.

### Restore "kept, edited since the split: …"
- **Cause:** those module files were edited after the split; restore never deletes an edit.
- **Fix:** copy anything worth keeping back into `MINNI.md`, then delete the listed files by
  hand.

### Restore "kept, added after the split: …"
- **Cause:** those modules were adopted by `/memory apply --write` after the split. Their text
  is in no archive, so restore never deletes them.
- **Fix:** copy what is worth keeping into `MINNI.md`, then delete the listed files by hand.

### Restore "kept, not provably in the archive (the manifest was rewritten): …"
- **Cause:** the manifest was unreadable and `/memory apply --write` rewrote it. A module whose
  text is in the newest archive was recorded as part of the split (restore deletes it when
  unedited); these ones are not in that archive, so restore keeps them.
- **Fix:** copy what is worth keeping into `MINNI.md`, then delete the listed files by hand.

### Restore says "(the newest; the manifest records no archive)"
- **Cause:** the manifest names no archive, usually because it was rewritten after it became
  unreadable. Restore uses the newest `.minnicode/archive/MINNI.<date>.md`.
- **Fix:** check that copy is the one wanted before answering `y`; otherwise use git history as
  above.

### Restore saved `MINNI.<date>.stub.md`
- **Cause:** the short `MINNI.md` had edits since the split; restore saved them first.
- **Fix:** merge the lines from `.minnicode/archive/MINNI.<date>.stub.md` back into `MINNI.md`.

## 5. Teams and git

### A teammate does not get the module files
- **Cause 1:** the modules were never committed. Check `git status`.
- **Cause 2:** `.git/info/exclude` holds a `.minnicode/` line written by MinniCode before 0.8.0,
  which hides the whole folder from git. Check with
  `git check-ignore -v .minnicode/OnDemandMemory/gotchas.md`.
- **Fix:** 0.8.0 narrows that line to `.minnicode/worktrees/` on the next `/worktree` or
  `/memory apply --write`; the apply says ".git/info/exclude: the old .minnicode/ line now
  reads .minnicode/worktrees/, so the memory modules can be committed". On the spot: edit `.git/info/exclude` and change the line to
  `.minnicode/worktrees/`. Then commit `.minnicode/OnDemandMemory/`, `.minnicode/manifest.json`
  and `MINNI.md`.
- `MINNI.local.md`, `.minnicode/OnDemandMemory/local/`, `.minnicode/local-manifest.json` and
  `.minnicode/archive/` are excluded on purpose; they stay on one machine.

### `/memory doctor` reports MM010 ("changed outside MinniCode")
- **Message:** `MM010 med <file>: the stub changed outside MinniCode. Your edit is kept; only
  the manifest's hashes are stale: /memory apply --write refreshes them.` (or "the module
  list", "module <name>"). A deleted file says "was removed outside MinniCode; /memory apply
  --write records it".
- **Cause:** someone edited the stub, the list or a module by hand or in another tool (a
  teammate's commit, a merge). Edits through MinniCode's file tools (`edit_file`,
  `write_file` and the like), `/remember` and `/reflect` never show up here. An edit made by a
  shell command (`sed`, a script), even one the agent ran, does show up as MM010.
- **Fix:** if the edit is wanted, `/memory apply --write` records the new hashes; the edit is
  kept. A removed module: restore it from git, or let `/memory apply --write` record the
  removal.

### MM010 "a module added outside the manifest; …"
- **Cause:** a `.md` file was put in `.minnicode/OnDemandMemory/` by hand. It comes with MM004.
  The message ends one of three ways:
  - "it is never delivered until the module list (README.md) names it; then /memory apply
    --write adopts it": nothing lists it, so no message ever loads it.
  - "the module list names it, so /memory apply --write adopts it": ready to adopt.
  - "the module list names it, but it is not adopted: …": its name is reserved (`readme`,
    `local`), looks like a secrets file, is covered by `protected_paths`, it is a link, or
    "MINNI.md has no OnDemandMemory list to take its line" (the list markers were deleted
    from `MINNI.md`; take it back from git).
- **Fix:** to keep it as a module, add a row for it to `.minnicode/OnDemandMemory/README.md`
  (`` | `extra.md` | word, other word | extra: open when word, other word | ``), then
  `/memory apply --write`. The approval prompt shows the exact line it adds to the list in
  `MINNI.md` (`+ - extra: open when word, other word`); the module is recorded as adopted and
  both findings clear. Only plain trigger words (lower-case letters, digits, spaces, `-`, `_`)
  go into that line; anything else in the row is left out, and the module's name is used when
  nothing is left. A module listed twice is adopted once. Otherwise copy its text where it
  belongs (a listed module or `MINNI.md`) and delete the file. A name that is refused needs
  renaming first.

### MM010 "the manifest is unreadable; /memory apply --write rewrites it"
- **Cause:** `.minnicode/manifest.json` exists but does not parse (a bad merge, a hand edit,
  a truncated file). Until it is fixed the project does not count as split for `/status`, and
  `/remember` writes to `MINNI.md` instead of the modules.
- **Fix:** `/memory apply --write`. It rewrites the manifest from the current files: the stub,
  the module list and the modules it lists. No archive is recorded, so a later `/memory restore`
  uses the newest archive and says so; it deletes an unedited module whose text is in that
  archive and keeps any other ("not provably in the archive"). Or take the manifest back from
  git.

### Every module shows as changed for one teammate
- **Cause:** line-ending conversion (`core.autocrlf`). Fixed in 0.8.0: hashes ignore `\r\n`
  versus `\n`.
- **Fix:** upgrade; then `/memory apply --write` once.

### The agent says it cannot edit `.minnicode/manifest.json`
- **Cause:** by design; no file tool writes the manifest, MinniCode's own code does. Any
  other `manifest.json` in the project is writable.
- **Fix:** edit `MINNI.md` or the module; MinniCode updates the manifest itself.

### "Refused: '.minnicode/notes/plan.md'. MinniCode writes only in its own folders in .minnicode/, because another program may keep its plan in the others."
- **Cause:** a tool or a command would write, move or delete something in a folder in `.minnicode/` that is
  not MinniCode's: its own are `skills/`, `OnDemandMemory/`, `archive/` and `worktrees/`. Such a folder can
  hold what another program runs, and MinniCode cannot tell it from a folder of yours. Reading it,
  committing it and copying it work.
- **Fix:** keep the file in `docs/`, or directly in `.minnicode/`. To keep using the folder, move it out of
  `.minnicode/` yourself, in your own terminal: `mv .minnicode/notes docs/notes`.

### "No branch or commit named '…' in this repository."
- **Cause:** the agent asked `git_checkout_branch` to start a branch from a base that does not
  exist (a typo, or a remote branch never fetched). Nothing was switched.
- **Fix:** `git fetch`, or name an existing branch. Every new branch reports what it was
  created from ("created from 'main' at 1a2b3c4"), so a wrong starting point shows at once.

## 6. The audit (`/memory doctor`, `/status`, 0.8.0)

`/memory doctor` reads and never writes, and makes no model call. Each finding is one line:
`<rule> <severity> <file>: <message>`. A clean project prints "project memory: no findings".
`/status` shows only the count, "N memory finding(s): /memory doctor lists them", under its
`memory:` line. None of these findings
blocks `/memory apply` (a credential in an unsplit file does, by its own check: see MM008 in
section 1).

### "No MINNI.md. MinniCode reads AGENTS.md but never splits it or audits it"
- **Cause:** the project has `AGENTS.md`/`CLAUDE.md` and no `MINNI.md`. MinniCode does not audit
  a file it does not own.
- **Fix:** nothing is wrong. If minnimemory compiled that file, its own `doctor` checks it.

### "/memory doctor: … escapes the working root" or "… passes through a link", and `/status` shows "memory audit refused: …"
- **Cause:** `.minnicode/`, the module folder or a module file is a symlink or a junction. The
  audit refuses rather than read through it.
- **Fix:** same as the link entry in section 1: replace the link with a real folder or file.

### MM001 high "the always-loaded core is N tokens, over the 3,000 budget"
- **Cause:** `MINNI.md` (or, after a split, its core plus the list) is longer than
  `project_memory_budget`. Every request pays for it.
- **Fix:** `/memory apply` shows what would move; `/memory apply --write` does it. On a file
  that is already split, move a core section into a module by hand, or raise the budget.
- **Very large files:** a file over 200,000 characters is not parsed by the audit or the hint
  (they run often); it gets MM001 from its size and the credential scan only, and the hint reads
  "MINNI.md is about N tokens, over the 3,000 budget; /memory apply shows what would move". A
  module that large gets MM009 "the module is N tokens, too large to check by section".

### MM003 high "'Active context' is volatile (O8 …) and always loaded"
- **Cause:** a dated or status section (Status, Roadmap, Active context, Notes with entries,
  dated list items, "in progress", "blocked on") sits in the always-loaded file. Also
  "volatile text above the first heading".
- **Fix:** on an unsplit file, `/memory apply --write` moves it to a module. On a split file
  (someone added a status section to the stub), move those lines into the `notes` or
  `active-context` module, or use `/remember next …`, which routes there.

### MM004 low "no OnDemandMemory list line names this module"
- **Cause:** a module file the stub's list does not name, usually one added by hand (see the
  MM010 "added outside the manifest" entry in section 5) or a list line deleted by hand.
- **Fix:** as for that MM010 entry. If a list line was deleted, take `MINNI.md` back from git.

### MM006 low "the list line for <name> is N characters, over 120"
- **Cause:** a list line in `MINNI.md` was lengthened by hand. Long lines cost tokens on every
  request.
- **Fix:** shorten it to a few trigger words. Triggers that steer loading belong in the module's
  row of `.minnicode/OnDemandMemory/README.md`, not in the list line.

### MM008 high "line N holds a credential-shaped string"
- **Cause:** a key or token in `MINNI.md` or in a module file.
- **Fix:** remove the line and **rotate that key** (see the MM008 entry in
  section 1).

### MM009 low "'<heading>' is N tokens with no H3 subheading"
- **Cause:** one module section is over 800 tokens with no `###` headings, so it loads whole
  even when only part of it is needed.
- **Fix:** add `###` subheadings, or trim old entries (a long Notes module is the usual case).
  Optional; nothing breaks.

## 7. Settings

### A command runs without asking and the user does not know why
- **Cause:** a saved rule: someone answered `s` (always allow) at that command's prompt in this
  folder, or the command starts with an entry of `auto_approve_commands`. The line
  "(auto-approved by auto_approve_commands: ...)" is printed either way; `/status` shows
  "allowed: N saved command(s)".
- **Fix:** `/settings`, This project, Allowed commands, Enter on the rule, Remove. Saved rules are in the
  user's `config.json` under `allowed_commands`, per folder.

### A command asks although a "don't ask again" rule was saved for it
- **Cause:** a rule covers the command word for word, or with more words and the
  common options MinniCode knows for that program. Any other option, a program it has no list
  for, a path outside the project, or the same command run in a subfolder asks.
- **Fix:** save the exact command: choose "don't ask again" at its prompt.

### git says `cannot use bare repository` in a command MinniCode ran
- **Cause:** git in MinniCode's commands uses a bare repository only when the
  command names it. Normal repositories and worktrees, also of a bare one, work as usual.
- **Fix:** `git --git-dir=<folder> ...`.

### A command is refused because a folder "looks like a git repository"
- **Cause:** git before 2.38 uses any folder that holds what a repository holds, and runs the programs
  that folder's settings name. A downloaded project can bring one along. A newer git is told by
  MinniCode to refuse such a folder.
- **Fix:** update git. If it is a bare repository of your own: `git --git-dir=<folder> ...`.

### MinniCode says "Your git is ..." when it starts
- **Cause:** a downloaded folder can look like a repository and make git start a program. MinniCode tells
  git to refuse such a folder, and git before 2.38 does not know that setting. There MinniCode refuses
  the commands where it sees it. It cannot see a script that starts git by itself. It says this once for
  each version of git.
- **Fix:** update git. On Ubuntu 22.04: `sudo add-apt-repository ppa:git-core/ppa`, then
  `sudo apt update` and `sudo apt install git`.

### `s` is not offered at a shell prompt
- **Cause:** by design for a command with `&&`, `;`, `|` or a redirect (a rule never matches a
  chain), for a command run in another folder than the project's, for every tool but `run_shell`, and in `-p --json` runs.
- **Fix:** approve with `y`, or run the parts as separate commands.

### The Model list for OpenRouter is short
- **Cause:** by design. It lists only OpenRouter's `:free` models that can call
  tools; a paid one fails on an unfunded key and costs money on a funded one.
- **Fix:** a paid model can still be typed by name with `/model <id>`.

### "Warning: you chose to start on PROVIDER, which is not set up any more; starting on OTHER"
- **Cause:** the saved start choice (`start_provider`) names something no longer set up: its key
  was removed, Claude was turned off, or the local model was removed outside `/settings`.
- **Fix:** `/settings`, Provider, Start on, to pick again; or set that provider up again.

### "What should MinniCode start on?" every launch
- **Cause:** should not happen: the answer, or the default when the question is closed, is
  saved to `config.json` in MinniCode's home. If it repeats, that file cannot be written (check
  its permissions, or `minnicode report`).

### "Warning: this project asks for PROVIDER; you start on OTHER"
- **Cause:** the project's `.minnicode.json` has a `"provider"` key. A project
  file cannot choose the provider or model: the user's own choice wins, so a cloned repo cannot
  move them from a local model or Claude onto the cloud.
- **Fix:** nothing is wrong. `/provider PROVIDER` switches for that session if the user wants
  what the project asks for. The team can drop the key, or name its preferred model in the
  repo's README.

### "Ollama did not start. Open the Ollama app yourself (or run: ollama serve), then choose Look again."
- **Cause:** the local model setup found Ollama installed but not running, started
  `ollama serve`, and nothing answered on 127.0.0.1:11434 within 20 seconds: another program
  holds the port, or Ollama failed on start.
- **Fix:** open the Ollama app or run `ollama serve` in a terminal to see its own error, then
  choose Look again in the menu.

### "The download did not finish: …"
- **Cause:** the local model setup asked Ollama to download a model and it stopped: the
  network dropped, the disk is full, or Ollama's own error (shown after the colon).
- **Fix:** choose the download again; Ollama carries on where it stopped. With a full disk,
  free the size shown in the choice first.

### "winget ended with code …" / "winget could not start"
- **Cause:** the local model setup ran `winget install Ollama.Ollama` and Windows' installer
  failed or is not usable on this account.
- **Fix:** install Ollama from https://ollama.com/download, then choose Look again.

### "Cannot reach your local model server at 127.0.0.1:PORT"
- **Cause:** the session runs on a local model and nothing listens on that port: the server is
  not started, or it listens on another port.
- **Fix:** start it (`ollama serve`, or LM Studio's local server) and resend; or `/settings`,
  Local model, to pick the right server; or `/provider openrouter` to go back to the cloud.
  A cloud session with a local model last in its chain reports the cloud's own
  failure (a spent day, a busy model), not the local server's.

### "MinniCode could not send the request to … (…Error: …). Nothing was retried."
- **Cause:** building or sending the request failed inside MinniCode, not at the provider (a
  bug, or text it could not encode). It stops at once and no model is marked as failing.
- **Fix:** resend; if it repeats, `/report` with the error, or `/clear` to start a fresh
  conversation.

### "Your local model server at 127.0.0.1:PORT does not have MODEL"
- **Cause:** the model was removed or renamed on the server.
- **Fix:** `ollama pull <model>` (or download it in LM Studio), or pick one it has in
  `/settings`, Provider, Local model.

### "Your local model server runs this model with N tokens of context" / "read only N tokens"
- **Cause:** the server gives the model less context than MinniCode needs (about 6k for the
  instructions alone; MinniCode asks for 16k at least). Ollama defaults to 4k on a machine under
  24 GiB of video memory and drops what does not fit without an error.
- **Fix:** Ollama: set `OLLAMA_CONTEXT_LENGTH=32768` and restart it (Windows: as a user
  environment variable, then quit Ollama from the tray and start it again), or the context
  slider in its app. LM Studio: the model's Context Length setting, then reload the model.
  More context needs more memory; if the model no longer fits, pick a smaller one.

### A local model answers badly or calls tools wrong
- **Cause:** small local models (under about 14B) choose tools and fill in arguments poorly.
- **Fix:** a larger coding model, or `/provider openrouter` for that task.

### MinniAILLMService (removed)
- **Cause:** a tester still has `minniai_password` in their config or `/provider minniai` in a
  habit. The route is gone; the old setting is ignored and `/provider minniai` is refused.
- **Fix:** add a free NVIDIA or OpenRouter key in `/settings`, or your own
  Anthropic key.

### "MINNI_CONTROL_CASE=pre-interface: measurement control case" / `/status` shows "control:"
- **Cause:** the environment variable `MINNI_CONTROL_CASE` is set. It runs MinniCode with its
  memory as in 0.5.0, for benchmark comparisons only: no topic files are delivered, `AGENTS.md`
  is not read, and the system prompt is the old one. Nobody using MinniCode should have it set.
- **Fix:** unset it (`Remove-Item Env:MINNI_CONTROL_CASE` in PowerShell, `unset
  MINNI_CONTROL_CASE` in bash) and restart MinniCode. Any value other than `pre-interface` stops
  MinniCode at startup with "is not a control case".

### `protected_paths` with a dot folder (`.github/**`) is not enforced
- **Affected:** 0.7.0 and earlier. A `protected_paths` entry starting with `.` or `./` never
  matched, so the agent could edit and stage those files. Entries without a leading dot work.
- **Fix:** fixed in 0.8.0. Releases before 0.24.0 are no longer offered, so `minnicode update`
  (or the install line). If the customer listed `"github/**"` as a workaround, it can go.
- **Also:** if the customer relied on protection and the agent may have touched those files,
  have them review `git log -- .github/`.

### `project_memory_budget`
- Default 3,000 tokens (characters / 4) for the always-loaded `MINNI.md` core. When an unsplit
  `MINNI.md` is over it, or holds volatile sections, and `/memory apply` would move something,
  the session's ENVIRONMENT facts carry one line, "memory note: MINNI.md core is N tokens over
  budget, /memory apply would bring it to M" (or "MINNI.md holds volatile sections, /memory
  apply would bring its core to M tokens"), and `/status` prints the same line every time. The
  model gets the note once per conversation: later ENVIRONMENT updates (a git change, a model
  switch) leave it out while it is unchanged. It is said again when the note itself changes
  (`MINNI.md` was edited), and after `/clear` or a compaction that summarized it away. When it
  goes away (the file was split or trimmed), one update says "memory note: none" so the model
  drops the old advice. Never automatic; a split file never gets it. `/memory doctor` reports
  the overage as MM001.
- With no `MINNI.md`, the ENVIRONMENT facts say `memory: MINNI.md absent (AGENTS.md loaded)`
  when `AGENTS.md` (or `CLAUDE.md`) is the project memory, and `AGENTS.md lines 1 to 298 of 476
  loaded` when the file is too long for the model.

### "Warning: could not lock …; saving anyway."
- **Cause:** another MinniCode process held the lock on `config.json` (or the shared request
  count) for ten seconds. MinniCode saved anyway so a setting is never lost; if two processes
  saved at the very same moment one of the two changes may be missing.
- **Fix:** check Settings once; if a setting is gone, set it again.

### "This project's .minnicode.json names a test command, but you have not approved the file yet. /trust shows what it asks for and turns it on."
- **Cause:** `/test` was run in a project whose `.minnicode.json` has a `test_command` that
  has not been trusted. A project's test command runs unasked, so it counts only after
  `/trust`. `/status` shows "tests: (in .minnicode.json, waiting for /trust)".
- **Fix:** type `/trust`, read what the file asks for, and answer Yes.

## 8. Versions and rollback

### A customer needs the previous version back (a release broke something for them)
- **Fix, 0.8.0 and later:** `minnicode update --list` shows what can be installed;
  `minnicode update --version <older>` installs it. `minnicode update` later returns to the
  latest. On Windows, close every other MinniCode window first.
- **Fix, any version:** the install line with a version (0.24.0 is the oldest offered):
  - Windows: `$env:MINNICODE_VERSION = '0.24.0'; irm https://minniai.com/install/minnicode.ps1 | iex`
  - macOS and Linux: `curl -fsSL https://minniai.com/install/minnicode.sh | MINNICODE_VERSION=0.24.0 sh`
- **Check it worked:** `minnicode --version`.
- **Then:** note the version, the OS and what broke, so the fix lands in the next release; tell
  the customer to stay on the older one until then.
- Settings, keys, sessions and memories are untouched by any install or rollback; they live in
  MinniCode's home, not in the install.

### "MinniCode X is no longer offered: releases before 0.24.0 can run a program that a downloaded project names in its git settings" (or "... is no longer offered" from the install line)
- **Cause:** every release before 0.24.0 has that hole
  ([our notice](https://github.com/MinniAI-com/minnicode-cli/security/advisories/GHSA-6qq3-6j9q-256p)),
  so minniai.com refuses them (HTTP 410). MinniCode shows the site's own sentence when it stops
  offering a newer one. Up to 0.26.0 the same request ended in "Could not find MinniCode X on the
  download service" with "410 Gone" for 0.8.4 to 0.23.0.
- **Fix:** `minnicode update` installs the newest. 0.24.0 is the oldest offered, and anything from
  `minnicode update --list` works. A MinniCode that is installed keeps running, whatever its version.

### "The new version could not be put in place or started (Error -3 while decompressing data: incorrect header check)"
- **Cause:** 0.15.0 and 0.15.2 on Windows cannot update themselves. After the new exe was put in
  place, the running one loaded a part of itself it had not loaded yet, read it from the new
  file and failed. The update was rolled back, so the old version still works. Fixed in
  0.15.3; 0.14.0 and earlier update normally.
- **Fix:** close every MinniCode window, run the install line again in PowerShell
  (`irm https://minniai.com/install | iex`), then start MinniCode.

### "'X' is not a version" / "MINNICODE_VERSION must be a version like 0.7.0"
- **Cause:** the version must be three numbers with dots, like `0.24.0` (a leading `v` is fine for
  `minnicode update --version`). Nothing was downloaded.
- **Fix:** copy a version from `minnicode update --list`, or from
  `https://minniai.com/install/minnicode/releases`.

### "Could not find MinniCode X on the download service" / "could not find MinniCode X at ..."
- **Cause:** no release has that version, or this computer cannot reach minniai.com.
- **Fix:** check the version against the list above; check the connection (a corporate proxy can
  block it). The latest install line still works if the list does.

### After a rollback, `minnicode update` says "is up to date" when it is not
- **Cause:** should not happen: `update` compares with the latest release, not with what was
  pinned. If it does, the download service is serving an old "latest" (its release cache lasts
  5 minutes).
- **Fix:** wait 5 minutes and retry; if it persists, report it.

---

## 9. Refusals that keep the session safe (after 0.8.0)

### "X is a MinniCode tool, not a shell command: call the X tool instead of run_shell."
- **Cause:** the model typed one of MinniCode's own tools (such as `stop_background 123`) as a
  command for the shell, where no such program exists.
- **Fix:** nothing to do: the model reads this and calls the tool. If it keeps doing it, the model
  is not following tool calls well; pick another model in `/settings`.

### "The user has unsaved changes to ... in their editor. Ask them to save or discard them first; do not work around this."
- **Cause:** the editor MinniCode runs in (VS Code) has unsaved edits to that file, so MinniCode's file tools
  will not write it: a write would land under work you have not saved. The model
  sees this as a tool result and should ask you.
- **Fix:** save or discard the file in your editor, then tell MinniCode to go on. Shell commands
  and git branch switches are not covered by this check.

### "MinniCode refuses to work in '...': it is a whole drive." (or your whole home folder, a system or program folder, MinniCode's own home, the folder MinniCode is installed in)
- **Note:** since 0.16.0 the message names the one reason that applies; older versions listed
  all five.
- **Cause:** MinniCode was started in a folder it never works in: the top of a drive, a Windows
  or program folder, the profile folder itself, MinniCode's home (`.minni_code`), or (0.12.0 and
  later) the folder MinniCode is installed in, `%LOCALAPPDATA%\MinniCode`, so a session can never
  edit or delete MinniCode itself. A `MinniCode.exe` started from a folder of yours (say
  Downloads) refuses only that folder itself and the exe; from 0.16.3 a project inside it works
  (0.16.2 and older refused everything under it).
- **In a terminal** (after 0.17.2) `minnicode` asks for a folder instead: "Which folder do you
  want to work in?". Type a number, a path, or `n <name>` for a new project in the workspace. The
  message is for `-p` and pipes.
- **Fix:** start it in a project folder: `cd` into the project and run `minnicode`.

### "-p needs a project: run it inside one, or pass --project <name>."
- **Cause:** a one-shot `minnicode -p` was started in the workspace folder itself, which holds
  projects rather than being one. From 0.16.0 any other folder works where it is.
- **Fix:** run it inside a project folder, or add `--project <name>`. `minnicode list` shows the
  names.

### "No project named 'X' in <workspace>."
- **Cause:** `minnicode X` or `--project X` named a folder the workspace does not have.
- **Fix:** `minnicode list` shows the projects; `minnicode new X` starts one, and
  `minnicode import <folder or git url>` brings one in.

### "X cannot be the workspace: it is a whole drive, and MinniCode needs a folder on it." (and the other reasons below)
- **Note:** after 0.20.0 each refusal says its own reason, and when a folder would work instead,
  the terminal prints `Try: minnicode workspace "<folder>"`. That folder passed every check when it was offered,
  nothing was made for it, and it is checked again when used. Older versions said "pick a folder
  of your own, not a drive, a system folder, your profile folder or MinniCode's own" for all of
  these.
- **Cause and offered folder, by reason:**
  - "a whole drive, and MinniCode needs a folder on it": the top of a drive (`D:\`). Offers
    `D:\MinniCode`.
  - "your profile folder, which holds your app data and keys": offers `MinniCode` in it.
  - "MinniCode never works in Windows or program folders": offers the default `C:\MinniCode`.
  - "MinniCode's own folder, with its settings": its home (`.minni_code`) or install folder.
    Offers the default.
  - "your .ssh credential folder, which holds your keys" (or another credential folder): offers
    `MinniCode` in the profile.
  - "hidden settings folders (a name starting with a dot) are not a workspace": offers the folder
    it is in.
  - "another account on this computer made it, and its files could run programs as you": offers
    `MinniCode` in the profile.
  - "there is no drive Q: on this computer" or "you do not have permission to make a folder
    there": the folder could not be made. Offers `MinniCode` in the profile.
  - "MinniCode works only in folders on this computer, not a network or device path": no offer.
  - No offer also when the folder that would be offered is the workspace already, belongs to
    another account, or cannot be made.
- **Fix:** press Use <folder> instead, or pick the folder your repos are in, such as `C:\Apps`
  or `D:\code`.

### "That folder is already your workspace."
- **Cause:** the folder chosen is the workspace now. Nothing changed, so there is no restart.
- **Fix:** none needed.

### "X is a git repo, so it can't hold the workspace: its own folders would become projects and MinniCode's files would sit inside it." (or "X is inside the git repo Y, so ...")
- **Cause:** the folder chosen is a git repo's top folder, or a folder inside one (a submodule
  counts as the repo around it). As the workspace it half works: its folders say "Not a git
  repo" although git sees the repo above, Make it a git repo is refused there, the repo itself
  cannot be opened (the workspace folder is never a project), and MinniCode's home
  (`.minni_code`, with your settings, sessions and keys) lands inside the repo, where
  `git clean -fdx` would delete it. This is a warning, not a refusal: nothing was changed yet.
- **Offered folder:** the folder that holds the repo ("Use D:\code instead, where it opens as
  a project"), when it would work. When it would not (the repo is at the top of a drive, such as
  `D:\Game`), the usual `D:\MinniCode` or `MinniCode` in your profile, "then move
  or import the repo into it". When the folder that holds the repo is the workspace already, it
  says so.
- **Fix:** run the `Try:` line the
  terminal prints. To keep the folder anyway: `y` at the
  terminal's "Use it anyway? [y/N]" (Enter is no), or `minnicode workspace "<folder>" --anyway`
  where nothing can be typed. Going ahead skips only this warning: every refusal above still
  refuses.

### "Workspaces you used before, with MinniCode's files still in them:"
- **Cause:** `minnicode workspace` lists each workspace this computer used before (kept in
  `~/.minnicode_workspaces`, beside `~/.minnicode_workspace`) that still holds a `.minni_code`:
  the settings, sessions and memory copied there when it was chosen. The terminal removes
  nothing.
- **Fix:** none needed. To remove one, delete that `.minni_code` folder yourself. Your own files there stay.

### "X could not go to the Recycle Bin: …"
- **Cause:** Windows refused the move: a file in it is in use (a second MinniCode, an editor),
  or the folder is too large for the Recycle Bin.
- **Fix:** close what holds it and try again, or delete the folder yourself.

### "Could not copy MinniCode's settings to X: <file> could not be copied, because it is open in another program. Close that program and try again. Nothing changed."
- **Cause:** choosing a workspace copies MinniCode's home into it, and a settings, session or
  memory file was held open by another program (an editor, a sync tool, a second MinniCode).
  Lock files and an app's own browser files never cause this: they are made again, and a browser
  file a running app holds open (its cookies) stays behind with a note.
- **Fix:** close the program named by the file (or the other MinniCode window) and choose again.
  Nothing was changed, so the old workspace is still in use.

### "MINNICODE_WORKSPACE is set, and that variable sets the workspace. Start MinniCode without it to choose one."
- **Cause:** the `MINNICODE_WORKSPACE` environment variable overrides the chosen workspace.
- **Fix:** remove the variable (Windows: System, Environment Variables), then choose again.

### A folder of repos opens the list instead of a project
- **Cause:** in the terminal's list, a folder that only groups repos (it has no `.git` itself but
  has repos in it) is not listed; each repo in it is. A folder that groups repos keeps its own `AGENTS.md` read only.
- **Fix:** `cd` into the repo, or `minnicode <group>/<repo>`.

### "X is already in the workspace."
- **Cause:** `minnicode import` was given a folder that is already a project.
- **Fix:** nothing to import: `minnicode <name>` opens it.

### "git clone failed: ..."
- **Cause:** `minnicode import <address>` could not clone: a wrong address, no access, or no
  network.
- **Fix:** check the address with `git clone` yourself; a private repository needs your own git
  sign-in. The workspace keeps nothing from a failed clone. A clone made by MinniCode has no
  submodules and runs no git hook; a symlink in it is a plain file holding the link's text
  (`core.symlinks=false` in that clone; `git config core.symlinks true` and `git submodule
  update --init` if you want them).

### "Could not create the workspace ..."
- **Cause:** the folder set by `MINNICODE_WORKSPACE` or `~/.minnicode_workspace` cannot be created.
- **Fix:** correct or delete that setting; the default is `C:\MinniCode`, and when that cannot be
  made MinniCode uses `MinniCode` in the profile folder and remembers it.

### ".minnicode.json also holds settings you have not trusted (...); they stay off, and this change takes effect in later sessions only after /trust too. run /trust to review them."
- **Cause:** `/settings` (test command) or `/remember` (a rule MinniCode enforces) saved a change
  to the project's `.minnicode.json`, and that file also carries execution keys
  (`test_command`, `auto_approve_commands`, `auto_approve_edits`, `auto_approve_all`) that were
  never trusted, usually because they came with a cloned repo. MinniCode saved the change but
  did not trust the whole file on the user's behalf. The change applies in the
  current session; from the next launch, a change to one of those keys (a test command, an
  auto-approved command) is held back with the others until the file is trusted.
- **Fix:** run `/trust`, read the keys it lists, and say yes only to keys you wrote or agree
  with. Until then those keys stay off, your own change to one of them included; everything else in the file applies.

### "forgot X, but the memory index could not be rebuilt: ..."
- **Cause:** `/forget` deleted the memory file, then could not rewrite the index (a locked or
  read-only file in MinniCode's home).
- **Fix:** the memory is gone. The index is rebuilt on the next save or forget; if the error
  repeats, check that MinniCode's home folder is writable.

### "item #N: the text must be one line of plain text"
- **Cause:** the model's todo list had an item with a line break or an invisible character.
- **Fix:** none needed; the model rewrites it.

### ".minnicode.json is a symlink or junction; MinniCode never writes its config through a link."
- **Cause:** the project's `.minnicode.json` is a link, so a write would land in another file.
- **Fix:** replace the link with a real file (copy the contents in), then repeat the change.

### ".minnicode.json is not valid JSON; fix it by hand first, so nothing in it is lost."
- **Cause:** MinniCode will not rewrite a project config it cannot read, because it would drop
  whatever the file held.
- **Fix:** fix the JSON by hand (a missing comma or quote, usually), then repeat the change.

### "the description must be one line of plain text and it contains a line break" (or "each trigger ...", "a control or invisible character")
- **Cause:** `save_memory` or `/remember` was given a description or trigger with a line break
  or an invisible character. Each is one line of the saved-memory index or of the memory
  file's header, and a line break there could fake a section of the system prompt.
- **Fix:** nothing to do; the model rewrites it. For `/remember`, the first
  line of the text becomes the description, so start with one plain sentence.

### "N triggers, over the 10 cap" / "trigger '...' is N chars, over the 48 cap"
- **Cause:** `save_memory` takes at most 10 triggers of at most 48 characters each.
- **Fix:** none needed; the model shortens them.

### "not saved: it holds a credential-shaped string" / "not remembered: it holds a credential-shaped string"
- **Cause:** the text looks like a key, token or password. Memory is sent to the model every
  session, so MinniCode never stores one there.
- **Fix:** keep secrets in `.env`; remember where the key lives, never the key itself.

### A user-scope `save_memory` asks every time, even after `a`
- **Cause:** a user-scope memory loads into every project from then on, so each one is shown in
  full and asked, on purpose. `a` still covers project-scope memories and file edits.
- **Fix:** none; answer `y` or `n`.

### "Warning: ignoring memory_file '...': it must be a .md file name with no spaces, and never a secrets file"
- **Cause:** `memory_file` in `.minnicode.json` or `config.json` named something that is not a
  plain `.md` file name, or a secrets file such as `.env`. MinniCode uses `MINNI.md` instead.
- **Fix:** set `memory_file` to a name like `NOTES.md`, or remove it.

### "Warning: ignoring provider '...'" / "Warning: ignoring model '...'"
- **Cause:** a config file or flag named a provider other than `nvidia` or `openrouter`, or a
  model id with spaces or control characters. MinniCode starts on the default route instead.
- **Fix:** correct the value in `.minnicode.json`, or remove it.

### A MINNI.md, MINNI.local.md or nested MINNI.md that is a symlink is not loaded
- **Cause:** project memory is read only from real files inside the project, never through a
  symlink or junction, and never from a secrets file.
- **Fix:** replace the link with a real file.

### "Warning: ... config.json could not be read as JSON; it was copied to config.json.bak"
- **Cause:** MinniCode's own `config.json` was broken (hand edited) when a setting was saved.
  The old file was kept as `config.json.bak` (then `.bak.1`, ...) before the new one was
  written. A file saved with a byte order mark (PowerShell 5) is read normally and never
  backed up.
- **Fix:** copy anything still needed (a key, `trusted_projects`) from the `.bak` file back into
  `config.json`, or paste the key again through `/settings`.

### "That command failed: ... The session goes on."
- **Cause:** a slash command hit an unexpected error. The session was kept; nothing else was
  lost.
- **Fix:** note the message and the command and report it as a bug.

### A pasted line like `=== ENVIRONMENT` or `=== MINNICODE MEMORY:` shows "(quoted)" inside it
- **Cause:** text that looks like MinniCode's own fence lines is marked as quoted wherever it
  comes from the project, a tool or a paste, so it can never pass for MinniCode's own.
- **Fix:** none; this is expected.

### On Windows, a command like `build` or `gradlew test` says "'build' is not recognized as an internal or external command", though `build.bat` is in the project
- **Cause:** MinniCode, and every command it runs, never starts a program from
  the current folder by its bare name (`src/minni_code/core/winpath.py`). Windows otherwise looks there
  first, so a cloned repository that shipped `git.exe` or `gh.cmd` would run it as soon as MinniCode
  called git or gh. PowerShell and Claude Code work the same way.
- **Fix:** name the program by its path: `.\build.bat`, `.\gradlew test`. Programs on PATH
  (git, npm, python) are not affected.

### "'…' is refused: a device or network path (starting with \\) can name any folder; use a drive path."
- **Cause:** the path starts with two slashes: `\\?\GLOBALROOT\...`, `\\?\Volume{...}\...`,
  `\\.\C:\...` or a network share `\\server\share`. Windows reads these past the checks that
  keep tools out of `.ssh` and the other refused folders, so every tool refuses them.
- **Fix:** use the drive path (`C:\...`). For a network share, map it to a drive letter or copy
  the files to a local folder.

### "This repository is a partial clone, and this version of git would connect to its remote by itself. Update git to 2.45 or later to use it here."
- **Cause:** a partial clone leaves files behind for git to download when one is needed. MinniCode
  asks git questions before you have approved anything, and an older git cannot be told to stay
  offline for them.
- **Fix:** update git to 2.45 or later, or clone the repository again in full.

### "The submodule …'s local git config sets '…', which makes git run an external program. Refusing to run git here."
- **Cause:** the same as the entry below, in a submodule's own config, which git reads when it
  stages or commits.
- **Fix:** if the setting is yours and you trust it, commit in your own terminal, or remove it with
  the command the message gives.

### "This repository's local git config sets '…', which makes git run an external program. Refusing to run git here."
- **Cause:** the repo's own `.git/config` names a program git would run: `core.sshCommand`,
  `core.gitProxy`, `gpg.program`, `sequence.editor`, or a keyed one such as
  `credential.<url>.helper`, `filter.<name>.clean`, `merge.<name>.driver` or
  `gpg.<format>.program`, or `remote.<name>.receivepack`,
  `uploadpack` or `vcs`. A worktree's own `config.worktree` counts too;
  on a git too old to say which file a setting is in, MinniCode names
  `extensions.worktreeconfig` instead, since it cannot read that file. A cloned repo can carry
  these. A clean or smudge filter also stops status and diff, which answer "(git status not
  run: ...)" instead.
- **Fix:** if the setting is yours and you trust it, commit from your own terminal. Otherwise
  remove it: `git config --local --unset <key>` (`--worktree` instead of `--local` for a
  setting in `config.worktree`; `git config --show-origin --list` shows where each one is).
  MinniCode never runs git hooks either: git runs with hooks pointed at an empty folder in
  MinniCode's home.

### "'…' is not a path: a name starting with '-' reads as an option."
- **Cause:** a git tool was given a path such as `--output=...`, which git reads as an option
  (one could write over a file outside the project), so such names are refused.
- **Fix:** nothing to do: the model gives a real path. A file whose name starts with `-` is
  committed from your own terminal (`git add -- -name`).

### "Refused: '…' is a secrets file; its contents must not reach the model. Ask the user to handle it themselves."
- **Cause:** a shell command names a secrets file (`.env`, a key file), also when the name is
  split by quotes or `^` (`type .en^v`, `cat .e"nv"`) or matched by a wildcard (`type *.env*`).
- **Fix:** open the file yourself. A wildcard that fits ordinary files too (`cat *.json`) is
  refused only when a secrets file is among them, and the message names it: leave that file out, or
  name the files you want.

### "[Stripe key hidden from the model by MinniCode]" is in an answer or in an old chat
- **Cause:** a command printed a key. The model gets this mark in its place, with the kind of key it was, and
  everything else word for word. Your screen shows the output as it was printed. A chat you open again shows
  what the model got.
- **Fix:** nothing to do. The key is where it was. A command can still use it by its name (`$STRIPE_KEY`). When
  the text hidden is no key, tell us with `/report`.

### "nothing was written to pay.ini: the text has [Stripe key hidden from the model by MinniCode] in it. That stands for a real key that MinniCode hid from you in what a command printed, so these words would take the key's place."
- **Cause:** the model wanted to write a file with the mark of a hidden key in it. Your real key would have
  been replaced by those words, so nothing was written.
- **Fix:** nothing to do: the model changes the other lines and leaves that one. To put a key in a file, or to
  change one, do it yourself in your editor.

### "not run: the command has [Stripe key hidden from the model by MinniCode] in it."
- **Cause:** the model wrote a command with the mark of a hidden key in place of the key. It would have used or
  saved those words. A command that only reads runs.
- **Fix:** nothing to do: the model names the variable or the file that has the key, such as `$STRIPE_KEY`.

### "(the last characters may be half of a key: they come with the next read)"
- **Cause:** a program that still runs had printed what may be the first half of a key. Half a key is not known
  as one, so MinniCode keeps it back until the rest is there or the program ends.
- **Fix:** nothing to do.

### "Refused: '*.json' could stand for a secrets file, and this command does not show what it stands for: name the files you want, or use the search_files tool."
- **Cause:** the pattern also fits a name like `credentials.json`, and MinniCode cannot tell which files
  the command would open: the folder comes from a variable or another command (`cat $dir/*.json`), the
  pattern is in pieces, git reads its history, or an earlier part of the command may make files. On
  Windows every such pattern is refused.
- **Fix:** write the folder out in a command of its own (`cat src/*.json`), or name the files. When the
  pattern is a part of code in the command (`python3 -c "..."`, on Windows `node -e "..."` too), put the code
  in a file and run the file. The model usually does this by itself.

### "Refused: '.venv/bin/python' is a link to …, a file outside this project, and this command would write over it. To replace only the link, remove it first"
- **Cause:** a file in the project is a link to a program elsewhere, as a virtualenv's `python` is, and the
  command would write through it (`cp`, `tee`, `curl -o`, a `>`). That changes the program for every project
  that uses it. MinniCode says the same when the command names the link by a wildcard or by its folder. For a
  `chmod` or a `strip` it says "would change it".
- **Fix:** remove the link first, then copy or write the file. To make a virtualenv again, delete its folder
  and create it anew. To change the program itself, run the command in your own terminal.

### "app.py is read-only, so it was not changed. To allow it, run: chmod u+w app.py"
- **Cause:** your system marks the file as one not to change: `chmod a-w`, the lock in Finder's Get Info or
  the read-only box in Windows' Properties. MinniCode's file tools leave such a file as it is, in every mode,
  and do not delete it. Moving it still works.
- **Fix:** run the command from the message in your own terminal, then ask again. "Its permissions keep this
  account out" means that the file belongs to another account: change that yourself, or copy the file.

### "Refused: the command has a null character in it, and no shell runs one: write it without."
- **Cause:** the model wrote a command with a null character (`\0`) in it, which no program can be
  given.
- **Fix:** nothing to do: the model writes the command again.

### "Refused: MinniCode could not work out what this command does, so it was not run: write it in smaller steps, one command at a time."
- **Cause:** MinniCode's own check of the command ended in an error, so the command was not run.
- **Fix:** nothing to do: the model writes it another way. If it comes back, `/report` it with the command.

### "Refused: .minnicode.json sets what runs without asking; only the user changes it."
- **Cause:** a shell command would write the project's `.minnicode.json` (a redirect, copy,
  move, `tee`, `Set-Content`, or a link to it with `ln` or `mklink`). The file
  tools refuse it too, and a link to it by another name.
- **Fix:** edit `.minnicode.json` yourself, then `/trust` in MinniCode.

### "… is not UTF-8 text, so MinniCode will not edit it: it would change bytes it did not mean to."
- **Cause:** `edit_file`, `multi_edit` or `replace_lines` was asked to change a file saved in
  another encoding (Windows-1252, Latin-1, UTF-16). MinniCode writes UTF-8, so every accented
  letter in the rest of the file would become a replacement character, so it
  refuses instead. `read_file` still shows such a file, with those letters replaced.
- **Fix:** save the file as UTF-8 in your editor (VS Code: the encoding in the status bar,
  "Save with Encoding"), then ask again, or make the change yourself.

### `delete_file` or `move_file` on a link left the file it points to alone
- **Cause:** expected: they act on the link itself, as `rm` and `mv` do. Both are still refused when either the link or its target is somewhere tools may
  not go.
- **Fix:** to change the file itself, name its real path.

### A saved "don't ask again" rule still asks for `git push --force`, a push to main or `rm -rf`
- **Cause:** a saved rule (`git push`, `rm`) never covers a command that
  destroys work or pushes to main or master, so `s` on `git push origin feature` never lets
  `git push --force origin main` run unasked.
- **Fix:** answer the prompt each time, or add the exact command to `auto_approve_commands`:
  a command typed in full on the list still runs. `run_tests` follows the same rule:
  for such a command it says "is not the configured test command and is not in
  auto_approve_commands"; run it through `run_shell`, which asks.

### "Typing: "…" (kept; Enter sends it)" under an approval, or "(kept; it does not answer this)" under a question
- **Cause:** you were typing when MinniCode asked for approval, or while it asked one of its
  questions at the start of a session. What you type
  carries on in the menu instead of answering it (a "y" in your sentence never answers Yes),
  and keys in the first half second after the box opens never answer it. At the start, Enter
  keeps the message ("Your message is kept for after this.") and it is in the prompt
  once the questions are done.
- **Fix:** press Enter to send the message (MinniCode reads it after this step), then answer
  with the arrows and Enter, a number, or y/n once nothing is being typed. Esc keeps the line
  for the next prompt.

### "X belongs to another account on this computer, so MinniCode will not use it"
- **Cause:** the workspace folder was made by another Windows account. Any account can make a folder
  at the top of `C:`, and its files could run programs as you.
- **Fix:** delete the folder, or set `MINNICODE_WORKSPACE` to a folder of your own, then start again.

### "The Minni AI Chrome window of an earlier session is still running and does not answer"
- **Cause:** MinniCode's own Chrome from an earlier session still runs, and its connection is gone.
  Normally a new session takes it over by itself.
- **Fix:** quit the Minni AI Chrome window (not your everyday Chrome), then ask again.

### "Refused: MinniCode never types a password, card number, CVV, SSN, one-time code or other credential into a page." / "Refused: that field takes a password, card number, CVV, SSN or one-time code"
- **Cause:** the text looked like a credential, or the field is a password field or says
  password, card, CVV, SSN or one-time code (its type, name, id, label or autocomplete). The
  agent never signs in.
- **Fix:** sign in or fill that field yourself in the browser window; the agent carries on after.

## 10. Network, crashes and updates (after 0.8.0)

### `minnicode update`: "The new version failed its check (it did not start), so the update was rolled back."
- **Affected:** the updater in 0.8.5, 0.8.6 and 0.8.7, on every Windows update. The new exe,
  started at the same path to prove it runs, inherited the running exe's PyInstaller state and
  stopped ("invalid originating onefile parent process"). Nothing is lost: the previous version
  is put back.
- **Fix:** run the install line once: `irm https://minniai.com/install/minnicode.ps1 | iex`.
  Fixed in 0.8.8 (`selfmanage._scrubbed_env`); `minnicode update` works from 0.8.8 on.

### "(the conversation is too long for <model>; compacting it and retrying once)"
- **Cause (0.8.5):** the model refused the request because the conversation no longer fits its
  context window. MinniCode summarized older history and sent the same request again; the
  user's words are kept as written. It also saved that model's limit in `model_limits.json`
  in MinniCode's home and compacts earlier from now on (`/status` shows where).
- **Fix:** none needed. If it is followed by "... provider error (HTTP 400): too long for
  <model>: ..." and the hint, run `/compact` or `/clear`, or pick a model with a bigger window
  (`/models`). Before 0.8.5 the same case showed only "provider error (HTTP 400)".

### `/status` shows no window size on its context line
- **Cause:** MinniCode has not learned that model's limit yet, so the line gives the tokens
  used and where it compacts, without "of N". NVIDIA's catalog lists no
  windows, so an NVIDIA model's limit is learned the first time it refuses a request as too
  long; OpenRouter's come from its public catalog, refreshed at most once a day.
- **Fix:** none; it compacts at `compact_at_tokens` (600,000 by default) as before.

### "Cannot reach NVIDIA or OpenRouter. Check your internet connection (or proxy) and try again."
- **Cause:** no model of either key could even be connected to: no network, a captive Wi-Fi
  page, a VPN or proxy dropping the connection, or a firewall blocking
  `integrate.api.nvidia.com` and `openrouter.ai`. MinniCode retries for about a minute, then
  stops with this line. Nothing is wrong with the key.
- **Fix:** open https://openrouter.ai in a browser on the same machine. A corporate proxy needs
  `HTTPS_PROXY` set in the environment MinniCode starts from. Then send the message again; the
  conversation is kept.

### The spinner says "provider busy, retrying in 30s (attempt 4 of 30)"
- **Cause (0.20.0 and earlier; since then the line names the cause, such as "the model's
  provider is overloaded (HTTP 529)"):** the free models of both keys are overloaded and MinniCode is waiting its turn.
  It gives up after 30 attempts (about 13 minutes) with the provider's error. "rate limit
  reached" means the key's per-minute limit, which clears within a minute; a
  call waits on it 5 minutes in all at most, then stops with "(gave up after N attempts)".
- **Fix:** none needed; Esc stops the wait and keeps the conversation. Adding the other
  provider's key in `/settings` gives the plan more models to try.

### The spinner says "no reply in time, retrying" or "the connection failed, retrying"
- **Cause (after 0.20.0):** the model sent nothing before its wait ran out (a timeout), or the
  connection broke. Before this, both read as "provider busy". A timeout is asked again once,
  since the model may have written a whole reply that never arrived; a broken connection at most
  three times.
- **Fix:** none needed. If it repeats, `/model` picks another model; the event log's
  `call_attempt` lines show each request, its status and how long it took.

### "Nothing was sent: <model> is paused for N more after a timeout"
- **Cause (after 0.20.0):** every model the session may use failed recently, so MinniCode paused
  them and asked none of them this time. The text names the first to come back and why it was
  paused. A pause of 5 minutes or less is waited out, then the model is really asked. A few quick
  failures no longer pause the only model there is to ask: it is asked again for about a minute, and
  your next message asks it at once. What still pauses it is a limit the provider names, or a model
  that hung.
- **Fix:** wait and send the message again, or pick another model with `/model`.

### "… was taken down by its provider (HTTP 400)" under a reply
- **Cause (after 0.22.0):** the model's provider has taken it out of service: NVIDIA answers
  every request to it with "DEGRADED function cannot be invoked", on NVIDIA and on OpenRouter's
  NVIDIA endpoint alike. MinniCode skips that model for 10 minutes and the next model in the plan
  answers. Before this, the turn stopped with "provider error (HTTP 400)".
- **Fix:** none needed; the provider brings the model back on its own. `/model` picks another
  model meanwhile.

### "(the reply broke off part-way; send your message again to retry)"
- **Cause (after 0.20.0):** part of a reply arrived, then the connection failed. Asking again
  would pay for the whole reply again, so the turn stops instead of starting over. A reply that
  MinniCode itself cut because it repeated is still asked again on the next model.
- **Fix:** send the message again; the conversation is kept.

### "(your message and the finished steps are kept: type continue to go on)"
- **Cause:** the turn failed part way: the provider stopped answering, a reply was cut off twice, or
  MinniCode hit an error of its own (the line above it says which). What you asked and every step that
  finished stay in the conversation.
- **Fix:** type `continue`. If the line says "except what the last step returned", the provider refused
  the request with that result in it, so it was left out; the work itself was done.
- A turn that fails before any step finished is taken out of the conversation: press the up arrow to get
  your message back and send it again.

### A reply stops part-way and the turn starts over ("provider busy, retrying")
- **Cause (0.11.0 and later):** a hosted model kept its stream open without finishing: it sent
  only keep-alives for two minutes, or the whole reply ran past 15 minutes. MinniCode ends that
  stream and retries the turn, or moves to the next model when nothing was shown yet. Before
  0.11.0 such a stream could hold a turn open indefinitely. A model on the
  user's own machine has no 15-minute cap.
- **Fix:** none needed. If it repeats on one model, `/model` picks another.

### "(the model sent an empty answer -- asking again)" / "The model sent an empty answer, 3 times in a row."
- **Cause:** the model ended its first answer to your message with nothing in it. Free models do this
  when they are busy. MinniCode asks again twice, then stops and says so.
- **Fix:** nothing for the first line. After the second, type `continue` (your request is kept) or pick
  another model with `/model`.

### A different model answers after "still waiting for the model" ("no reply in 45 seconds")
- **Cause (after 0.19.1):** the model picked sent nothing at all, keep-alives aside, for 45
  seconds on the user's own NVIDIA or OpenRouter key. MinniCode ends that call and the next
  model in the chain answers; the reply says which one, and the event log has a `slow_model`
  line.
- **Fix:** none needed. If one model is slow every time, `/model` picks another.

### "Claude's reply started repeating itself, so MinniCode stopped it and is asking again."
- **Cause (0.11.2 and later):** on the `claude` provider, Claude's reply turned into the same
  text over and over. MinniCode stops such a reply within a few hundred characters and asks
  again, as it does on the other providers. Before 0.11.2 nothing stopped it.
- **Fix:** none needed. If it repeats, `/model` picks another Claude model.

### "Not run: this command has a line break, and Windows cmd.exe runs only its first line"
- **Cause:** on Windows the model sent a command on several lines, most often code after
  `python -c` or `node -e`. cmd.exe runs only up to the first line break, so the code would
  not run and the command would still report exit code 0. MinniCode refuses it instead.
- **Fix:** none needed. The model writes the code to a file and runs the file, or joins
  several commands with `&&` on one line.

### "(the reply above stands; only the step after it failed)"
- **Cause:** the turn had given its reply, and a request MinniCode made after it failed: the
  one that saves what was learned about the project, or one that looks at a window. The reply
  and the work before it stay in the conversation; only that last step is dropped.
- **Fix:** none needed. Carry on with the next message.

### A Claude reply ends early and MinniCode asks it to continue or to redo a step smaller
- **Cause (0.11.2 and later):** the reply reached `max_tokens` (16,384 by default), which
  MinniCode now also passes to Claude (`CLAUDE_CODE_MAX_OUTPUT_TOKENS`). A cut text reply is
  continued; a cut tool call (a big file) is asked for again in parts.
- **Fix:** none needed. A lower `max_tokens` in the settings file makes the cap tighter.

### "The answer above is not whole: the connection to the model ended before it did."
- **Cause:** something between the model and this computer (a proxy, a VPN, the provider) closed the
  answer before its end. MinniCode asked for it again, then for the rest of it, and it broke off each
  time. The same line with "it reached the reply limit (max_tokens)" is an answer longer than two
  replies.
- **Fix:** type `continue`. When it happens with every long answer, try without the proxy or VPN, or
  another model with `/model`.

### The spinner says "compacting the conversation...; esc to skip"
- **Cause:** the conversation passed `compact_at_tokens` (600,000 by default; reading several
  large files in one message does it), so after the reply MinniCode asks the model for a
  summary of the older turns. On a busy provider that call can take a minute or more.
- **Fix:** none needed. Esc or Ctrl+C skips it: "(compaction skipped; the conversation is
  unchanged and is summarized after a later turn)". The session goes on. Before 0.8.2 there
  was no spinner, and a Ctrl+C here ended the session with a traceback ending in
  `KeyboardInterrupt` (`engine/compaction.py`, `_summarize`); the session was saved before it, so
  `minnicode --continue` resumes it.

### "MinniCode was closed in the middle of your last request, at step 3, while Bash(...) ran."
- **Cause:** the window was closed, or MinniCode was killed, while it worked. The request, the
  finished steps and the files they wrote are kept. What the named command did is not known. The
  files listed under it are the ones that changed on disk since the request, by you or by
  MinniCode.
- **Fix:** none needed. Type `continue`: the model was told the same and looks before it goes on.

### "Stopped." (exit code 130)
- **Cause:** Ctrl+C outside a turn, a prompt or the summary (at startup, for example). This is
  MinniCode stopping because it was asked to, not a crash; no crash report is written.
- **Fix:** none. Start it again; `minnicode --continue` resumes the last session.

### "MinniCode stopped on an unexpected error: ... A crash report (no keys in it) is at ..."
- **Cause:** a bug outside a turn (most often at startup, reading settings). The report is in
  MinniCode's home, `logs/crash-<date>-<time>-<n>.txt`: version, OS, Python and the traceback,
  with anything shaped like a key or token replaced by `[redacted]`. The newest 20 are kept.
- **Fix:** ask for that file and report it as a bug. The session was saved after its last
  turn: `minnicode --continue` resumes it. If it happens at every start, check
  `config.json` and `.env` in MinniCode's home for a hand edit.

### `minnicode update` prints "iex : The term 'Get-FileHash' is not recognized" then "The update did not finish; the installed version is unchanged."
- **Cause (Windows, PowerShell 7 terminal):** `minnicode update` starts the installer in
  Windows PowerShell 5.1, which inherited PowerShell 7's module path and could not load
  `Get-FileHash`. The update stops before anything changes, so the old version keeps working.
  Fixed on both sides: the download service's installer no longer uses
  `Get-FileHash` (this repairs `update` on every version once it is deployed), and MinniCode
  0.8.3 starts the installer without PowerShell 7's module path.
- **Fix now, any version:** run the install line yourself in the same terminal; it does not go
  through Windows PowerShell 5.1: `irm https://minniai.com/install/minnicode.ps1 | iex` (pin
  one with `$env:MINNICODE_VERSION = '0.24.0';` first, then `Remove-Item Env:MINNICODE_VERSION`
  so later installs are not pinned).

### Microsoft Defender: "Trojan:Win32/Commando.A!ml", CmdLine `powershell.exe -NoProfile -Command irm https://minniai.com/install/minnicode.ps1 | iex`
- **Cause:** a false alarm. MinniCode 0.8.0 to 0.8.3 ran `minnicode update` on Windows by
  starting that PowerShell line, and Defender's machine learning (the `!ml`) treats an unsigned
  program starting a hidden download-and-run as a dropper. Defender blocked it; nothing was
  quarantined. The blocked update could leave no `MinniCode.exe` (next entry).
- **Fix:** run the install line yourself in a terminal, which Defender does not flag:
  `irm https://minniai.com/install/minnicode.ps1 | iex`. 0.8.4 and later update without
  PowerShell. Code signing (planned for 1.0) is the lasting fix for heuristic flags.

### `'"...\MinniCode\MinniCode.exe"' is not recognized as an internal or external command`, and `MinniCode.exe.old` is in that folder
- **Cause:** an update by 0.8.0 to 0.8.3 moved the exe aside and was stopped (by Defender,
  above) before it put it back.
- **Fix:** `Rename-Item "$env:LOCALAPPDATA\MinniCode\MinniCode.exe.old" MinniCode.exe`, or run
  the install line. Commands written by a current installer do
  this rename themselves on the next `minnicode`.

### "The download failed (...)" / "The download does not match the published checksum" then "The update did not finish; nothing changed."
- **Cause (0.8.4, Windows):** the new exe or its checksum could not be fetched from
  minniai.com, or what arrived does not match the published SHA-256 (a cut connection, a proxy
  rewriting downloads). The installed exe was never touched.
- **Fix:** try again; if it repeats, run the install line, and report a checksum mismatch.

### "The new version failed its check (it did not start / it reported X), so the update was rolled back."
- **Cause (Windows exe):** after the swap MinniCode ran the new exe with `--version` and it
  did not start within 15 seconds or named another version (antivirus quarantine, a broken
  release). The previous exe was put back (from `MinniCode.exe.rollback` when the new exe's
  startup had already removed `MinniCode.exe.old`).
- **Fix:** try `minnicode update` again later; if it repeats, note the version and report it,
  and check the antivirus log for `MinniCode.exe`. Before 0.8.4 the same case printed "The new
  version did not start, so the update was rolled back; nothing changed."
- **Variant:** "Putting the previous MinniCode back failed. Run this ...": run the
  `Rename-Item` line it prints; settings, keys and sessions are untouched.

### "MinniCode on Windows now installs through uv. Run minnicode update once to move"
- **Cause (0.16.0 and later, Windows):** this MinniCode is the old `MinniCode.exe` install in
  `%LOCALAPPDATA%\MinniCode`, with no other app beside it. From 0.16.0 the Windows
  terminal installs through uv, as on macOS and Linux.
- **Fix:** run `minnicode update` once. It installs uv if needed, installs MinniCode through uv,
  checks the new one starts, then retires the exe. Open a new terminal afterwards. Settings,
  memory and sign-in stay. Or run the install line again: `irm https://minniai.com/install | iex`.

### "Nothing changed: this MinniCode still works. Try minnicode update again later."
- **Cause (0.16.0 and later, Windows, moving to uv):** a step of the move failed before the exe
  was retired: uv could not be found or downloaded, the wheel download or its checksum failed,
  uv could not install it, or the new `minnicode --version` did not report the release (that
  uv install was then removed). The line before it names which.
- **Fix:** try again later. If uv is the problem, install it yourself
  (`winget install astral-sh.uv`) and run `minnicode update` again. Report a checksum mismatch.

### "MinniCode X is out, and this version (Y) has to update before it can be used."
- **Cause (0.19.1 and later):** a newer release is out. Each launch checks minniai.com for the
  latest release, and an older version installs it and starts the new one in the same terminal
  ("Updated. Starting MinniCode X here."), so no one keeps using an old
  version. Offline, MinniCode starts as before.
- **Fix:** nothing to do. If it says "Updated. Run minnicode again", the new command was not
  found from this terminal: run `minnicode` again (open a new terminal if it is not found). On
  Windows, if it says "Close it, then run minnicode again", the side folder could not be made:
  close the window and the install finishes. If it says "The update did not finish, so MinniCode will not start", run
  the install line it prints.

### "A MinniCode installed through uv is open. Close it, then run minnicode update."
- **Cause (0.16.0 and later, Windows):** a MinniCode from the uv install is running, and uv
  cannot replace a running program on Windows; a try would break that install.
- **Fix:** close every MinniCode window, then run `minnicode update` again.

### "It installs as soon as every MinniCode window is closed. Close this one now."
- **Cause (0.16.0 and later, Windows uv install):** not an error. The update is downloaded and
  checked; a hidden helper installs it once no MinniCode is running, for up to 30 minutes.
- **Fix:** close every MinniCode window. The next launch says "MinniCode was updated to X".

### "The update to X did not run: a MinniCode window stayed open."
- **Cause (0.16.0 and later, Windows uv install):** after `minnicode update`, a MinniCode
  window stayed open for 30 minutes, so the helper gave up. Nothing was changed.
- **Fix:** run `minnicode update` again and close every MinniCode window right after.

### "The update to X did not finish (uv exit N)."
- **Cause (0.16.0 and later, Windows uv install):** uv failed while installing the update after
  MinniCode closed (no network for Python or a package, a disk problem).
- **Fix:** run `minnicode update` again. If MinniCode no longer starts, run the install line:
  `irm https://minniai.com/install | iex`. Settings and memory are untouched.

### "This conversation is also open in another window. This window goes on as its own copy. Both are saved, see /sessions."
- **Cause:** the same saved conversation was open in two windows (`minnicode --continue` in both),
  and the other window saved it after this one had read it.
- **Fix:** none needed. The other window kept the conversation's name. This one has all that was said
  before and what you type here, under a new name. `/sessions` lists both, and
  `minnicode --resume <id>` opens the one you want.

## 11. Claude (your own Anthropic key)

### "MinniCode does not run on a Claude plan's sign-in. …"
- **Cause:** the `claude` provider, which ran MinniCode on a Claude plan (Pro, Max or Team) through
  Claude Code, is switched off. Settings that started sessions on it are kept but not used, and
  the session starts on the next provider set up. A saved session that ran on it opens on that
  provider too.
- **Fix:** `/models`, **Anthropic**, and paste an Anthropic key (billed by Anthropic per use),
  or pick a Claude model on an OpenRouter key with credit. The entries below about Claude Code's
  sign-in and a plan's limits are for older versions.

### "That is not an Anthropic key: …"
- **Cause:** what was pasted is not that key's form (`sk-ant-api`, two digits, then the rest). A
  Claude Code sign-in token (`sk-ant-oat…`) is refused too. Nothing was sent.
- **Fix:** create one at https://platform.claude.com/settings/keys and paste that.

### "Anthropic rejected that key (HTTP 401)." / "Could not reach Anthropic: …"
- **Cause:** the key was deleted, disabled or cut short; or this computer could not connect. The
  check asks for the list of models: no model runs and nothing is billed.
- **Fix:** copy the key again or create a new one; for the second, check the connection or proxy.

### "Your Anthropic account has no credit for …"
- **Cause:** the key works, but its Anthropic account has no credit left. API use is
  billed apart from a Claude plan, though some plans include API credits to claim on claude.ai.
- **Fix:** add credit at https://platform.claude.com/settings/billing, or `/model` for another model.

### "… is paid: about $… in / $… out per 1M tokens, billed to your Anthropic account."
- **Cause:** a switch to Claude on your Anthropic key; MinniCode asks before it spends.
- **Fix:** Yes switches; No stays on the model you were on.

### "Cannot reach Anthropic. Check your internet connection (or proxy) and try again."
- **Cause:** no connection to `api.anthropic.com`. A Claude session never moves to another provider.
- **Fix:** check the connection, or `/provider nvidia` (or another that is set up).

### "… declined to answer this request…"
- **Cause:** Claude's own safety check refused the request, so nothing was run or changed.
- **Fix:** reword it, or pick another model with `/model`.

### "ANTHROPIC_API_KEY is set, so Claude Code may bill that key instead of your Claude plan."
- **Cause:** Claude Code prefers an API key, or a Bedrock, Google Cloud or Microsoft Foundry setting,
  over your Claude login, and MinniCode passes those through as Anthropic's terms require. Run
  `claude`, then `/status`, to see which one it uses.
- **Fix:** none if that is what you want. To use your plan, remove the variable and start a new session.

### "The `claude` program was not found."
- **Cause:** Claude Code is not installed, or its folder is not on PATH.
- **Fix:** install Claude Code, open a new terminal, run `claude --version`, retry.

### "Claude Code is not signed in on this computer. Run `claude auth login` once, then retry."
- **Cause:** `claude auth status` says not logged in, or a step came back "Not logged in".
- **Fix:** run `claude auth login` yourself; MinniCode never handles the login. On first launch
  and in /settings, picking the Claude subscription offers to open that sign-in in a new window.

### "Claude Code is still not signed in. Pick it again once it is."
- **Cause:** MinniCode opened Claude Code's sign-in in a new window and waited five minutes,
  and `claude auth status` never said signed in (the window was closed, or the sign-in failed).
- **Fix:** run `claude auth login` in any terminal, finish it in the browser, then pick
  "My Claude subscription" again. Ctrl+C stops the wait at any time.

### "Run claude auth login in another terminal and finish the sign-in there."
- **Cause:** MinniCode could not open a new terminal window for Claude Code's sign-in (no
  terminal program it knows on Linux, or a rig with MINNICODE_NO_NOTICES). It still waits.
- **Fix:** open a terminal yourself and run `claude auth login`; MinniCode carries on once it
  is done.

### "Claude subscription is already on." / "That local model is already set up."
- **Cause:** Add or change a key was used for a choice that is already set up. Nothing changed.
- **Fix:** none needed. Settings > Provider > Start on picks what new sessions start on.

### "No local model was set up: no model server answered on this computer after a few tries."
- **Cause:** Ollama, LM Studio or another server is not running on 127.0.0.1.
- **Fix:** start it (`ollama serve`, or LM Studio's server), then pick "A model on this computer"
  again. A server on another port: "My server listens on another port".

### "That NVIDIA key is already saved. Nothing changed." (or OpenRouter)
- **Cause:** the key pasted is the one MinniCode already has. It was not checked again or saved.
- **Fix:** none needed. To use another key, paste that one instead.

### "OpenRouter rejected that key (401 Unauthorized). Replace the key to keep using it." (or NVIDIA)
- **Cause:** Check the saved key found the saved key revoked or deleted on openrouter.ai or
  build.nvidia.com. The key was kept, unchanged.
- **Fix:** make a new key (openrouter.ai/settings/keys, build.nvidia.com/settings/api-keys),
  then Replace the key in the same pop-up.

### Add or change a key > Claude says "Claude Code is not installed on this computer"
- **Cause:** no `claude` program on PATH (the current folder is never searched).
- **Fix:** install Claude Code from claude.com/claude-code and run `claude auth login`.

### "Claude seven day limit reached, resets in 2d 4h." (or "five hour")
- **Cause:** your Claude plan's window is spent. MinniCode does not retry; it would only wait.
- **Fix:** wait for the reset, or `/provider openrouter` / `/provider nvidia` to carry on.

### "Claude used its whole reply on thinking, twice, and wrote nothing."
- **Cause:** on your Claude subscription, a step reached `max_tokens` while still thinking, and so
  did the second try, made with little thinking.
- **Fix:** ask for a smaller piece, or raise `max_tokens` in `/settings`.

### "Claude's reply held only a stray control tag or a stand-in word and no answer"
- **Cause:** a Claude model (seen on Haiku) answered with only a control tag such as
  `<reasoning_effort>` or a stand-in word such as `_placeholder`, not a reply. MinniCode asks
  again on its normal retry schedule.
- **Fix:** none if the next try answers. If it keeps happening, pick a larger Claude model.

### "Claude wrote a tool call as text, with no real tool call"
- **Cause:** a Claude model (seen on Haiku) wrote a tool call as text, such as
  `<invoke_tool_placeholder>`, instead of making one. MinniCode asks again once; if the second
  reply is the same, the step stops with this message ("gave up after 2 attempts") and
  `minnicode -p` exits 1.
- **Fix:** send the message again. If it keeps happening, pick a larger Claude model.

### "Claude does not know the model …, or your plan cannot use it."
- **Cause:** the session's model on the `claude` provider is not one Claude Code accepts: a
  mistyped id in the model menu or `/model`, or a model the plan does not include. A saved
  session keeps the id, so resuming it gives the same message.
- **Fix:** choose haiku, sonnet or opus (`/model sonnet`), or type a full Claude model id.

### "Claude declined this request. ... Rephrase it, or pick another model with /model."
- **Cause:** the model refused the request (Claude Code's `model_refusal_no_fallback`). The same
  request would be refused again, so MinniCode says so and does not retry it.
- **Fix:** rephrase the request, or pick another model with `/model`.

### "Claude is busy (HTTP 529)"
- **Cause:** Anthropic is overloaded. MinniCode retries it on its normal schedule.

### "Claude sent nothing for 180 s, so the step timed out and is asked again. Claude Code was retrying"
- **Cause:** Claude Code's own call to Anthropic kept failing (often `rate_limit`: the plan's
  limit, or Anthropic busy) and it was retrying. Those retries are not counted as progress, so
  after 180 s the step stops and MinniCode asks again.
- **Fix:** wait and send again; on `rate_limit`, check the plan's usage in Claude Code
  (`/usage`), or pick another model or provider.

## 12. MCP servers (`/mcp`)

First look: `/mcp` lists each server, where it is configured and its state; the server's own
output is in `logs/mcp-<server>.log` in MinniCode's home (keys redacted).

### "GitHub needs a token: sign in to the GitHub CLI (gh auth login), or paste a personal access token with /mcp login github"
- **Cause:** the `github` server (`/mcp add github`) found no token: `gh` is not installed or not
  signed in, and no token was saved with `/mcp login github`.
- **Fix:** run `gh auth login` in a terminal, or make a token at
  https://github.com/settings/personal-access-tokens and paste it with `/mcp login github`.
  A message that GitHub *refused* the token means it expired or lost access: sign in again.
  Or ask MinniCode ("fix my GitHub sign-in"): `github_token` removes the old token and asks
  for a new one in a hidden prompt. A refused `gh` login falls back to a saved token.

### "never pass a token: github_token add asks the user to paste it into a hidden prompt"
- **Cause:** the model put a token in a `github_token` call, usually because the token was
  typed into the chat, which sends it to the model's provider.
- **Fix:** revoke that token at https://github.com/settings/tokens, then ask MinniCode to add a
  new one and paste it into the hidden `token:` prompt only.

### "gh auth logout failed: …"
- **Cause:** `github_token remove which=gh` could not sign the GitHub CLI out (more than one
  account on github.com, or gh is not installed).
- **Fix:** run `gh auth logout` in a terminal and pick the account.

### "No MCP servers are configured."
- **Cause:** nothing under `mcp_servers` in MinniCode's home `config.json` (path shown).
- **Fix:** `/mcp add <name> <command> [args...]` or `/mcp add <name> --url <url>`, or ask
  MinniCode to add one (it shows the entry and asks); or add an entry by hand: `command` and
  `args` (a program) or `url` (a remote server), and a one-line `description`; or
  `/mcp import <name>` for one set up in Claude Code.

### "MinniCode doesn't know a server called …: only github and minnimemory have a built-in setup"
- **Cause:** `/mcp add <name>` was typed with nothing after the name, and MinniCode has no
  server by that name, nor does any other AI tool it reads. Only GitHub (`/mcp add github`)
  and MinniMemoryMCP (`/mcp add minnimemory`) have a ready-made entry. MinniCode never makes up a command or address for a named service.
  (When the name is one of yours, in another tool or in this project's `.minnicode.json`, the
  message says so instead and gives the next step: `/mcp import <name>`, `/trust`, or another
  name.)
- **Fix:** look up the command or address in that server's own MCP docs, then
  `/mcp add <name> <command> [args...]` or `/mcp add <name> --url <https url>`.

### "MinniCode has no MCP server called …" / "Name the server to …: /mcp … <server>"
- **Cause:** `/mcp start`, `stop`, `tools`, `login`, `logout` or `remove` named a server
  MinniCode does not have, or none. The message lists the ones it has, or says there are none.
- **Fix:** use one of the names listed (`/mcp` shows them all), or add the server first.

### "/mcp doesn't know …" / "/mcp add doesn't know …"
- **Cause:** a subcommand or a flag MinniCode does not have. `/mcp` takes add, import, remove,
  start, stop, tools, login and logout; `/mcp add` takes `--env`, `--url`, `--oauth` and
  `--description`, before the command (what follows the command is the command's own).
- **Fix:** `/mcp --help` and `/mcp add --help` show every form.

### "--url needs an https address after it" / "--env needs a variable name after it" / "--description needs the text after it, in quotes"
- **Cause:** a `/mcp add` flag came last, or right before another flag.
- **Fix:** put its value after it: `--url https://...`, `--env NOTION_TOKEN`,
  `--description "what it is for"`.

### "Give a command or --url, not both." / "--oauth is for a server at a URL"
- **Cause:** a server either runs as a program on this computer (a command) or is reached at
  an address (`--url`); a browser sign-in (`--oauth`) is only for one at an address.
- **Fix:** keep one of the two; add `--url <https url>` with `--oauth`.

### "Server names are lowercase letters, digits and dashes, up to 32"
- **Cause:** the name given to `/mcp add` has capitals, spaces, `_` or other characters, or is
  longer than 32.
- **Fix:** use the name the message offers (`try …`), or another that fits.

### "MCP server … is already set up; /mcp remove … first"
- **Cause:** `/mcp add` or MinniCode's `mcp_add` named a server that is already in your
  `config.json`. An existing entry is never overwritten.
- **Fix:** pick another name, or `/mcp remove <name>` and add it again.

### "MinniCode already has this server, as …. /mcp lists it."
- **Cause:** `/mcp add`, `/mcp import`, `/mcp add github` or MinniCode's `mcp_add` would add a
  second copy of a server MinniCode already has under another name: the same URL (host in any case,
  a default port or a trailing slash make no difference) or the same program and arguments (`npx`,
  `npx.cmd` and a full path to `npx.cmd` are one program). The message names the one there, and
  says "in this project's .minnicode.json" when it is the project's. Nothing was written.
- **Fix:** use the server MinniCode has. To keep it under the new name, `/mcp remove <name>`
  first, then add it again.

### "MinniCode already has a different server named …, so this one cannot be imported under that name"
- **Cause:** a server found in another AI tool has the name of one of MinniCode's that runs
  something else. `/mcp` shows the line under it; it is never counted as new. `/mcp import` keeps
  the other tool's name, so it cannot import it under another one.
- **Fix:** `/mcp remove <name>` first (for a project's server, rename or remove it in
  `.minnicode.json`), then import; or add this one under another name with `/mcp add <new name>
  <command>` (or `--url`).

### "env: '…' is not a variable name" / "… holds what looks like a key, token or password. Name the environment variable that holds it in env instead"
- **Cause:** an added server's entry would have stored a secret. `mcp_add` and `/mcp add` save
  environment variables only by name, as `${NAME}`, and refuse an argument or address that
  looks like a key.
- **Fix:** set the key in an environment variable yourself and add the server with
  `--env NAME` (or ask MinniCode to name it in env).

### "GitHub has its own setup: ask the user to type /mcp add github"
- **Cause:** MinniCode tried to add GitHub's MCP server with `mcp_add`; GitHub's sign-in only
  comes from `/mcp add github`.
- **Fix:** type `/mcp add github`.

### "MinniMemoryMCP needs Node.js 18.3 or later"
- **Cause:** `/mcp add minnimemory` found no Node.js on this computer, one that did not run, or
  one older than 18.3. MinniMemoryMCP is an optional add-on that runs on Node.js. Nothing was
  added, and MinniCode works the same without it.
- **Fix:** install Node.js from https://nodejs.org/en/download, open a new terminal, then type
  `/mcp add minnimemory` again.

### "MinniMemoryMCP has its own setup: ask the user to type /mcp add minnimemory"
- **Cause:** MinniCode tried to add MinniMemoryMCP with `mcp_add`. It is a separate package under
  its own licence, so only the person adds it, after reading what that licence allows.
- **Fix:** type `/mcp add minnimemory`.

### "AGENTS.md is MinniCode's own memory file in this project, so MinniMemoryMCP does not change it here"
- **Cause:** MinniMemoryMCP's `apply` or `undo` was called in a project whose AGENTS.md (or
  CLAUDE.md) MinniCode writes itself. Two tools writing one
  file would undo each other's work, so MinniCode's own memory stays in charge.
- **Fix:** nothing is wrong, and nothing was changed. `init` and `doctor` still read the file.

### "MCP server name '…': use 1 to 32 lowercase letters, digits or dashes" (or "give exactly one of command or url")
- **Cause:** the entry in `config.json` or `.minnicode.json` is malformed; `/mcp` shows the
  note and skips that entry, the others still work.
- **Fix:** rename the entry, or keep only one of `command` and `url`.

### "MCP server … is in this project's .minnicode.json, which is not trusted"
- **Cause:** a project server never starts until the user trusts that exact file.
- **Fix:** `/trust` shows each server's command and the names of its variables; trust only a
  file you wrote or read. Editing the file needs `/trust` again.

### "MCP server … not started: the environment variable X is not set"
- **Cause:** the server's `env` has `${X}` and X is not set where MinniCode was launched.
- **Fix:** set X in the user's environment and open a new terminal.

### "MCP server …: command not found: …"
- **Cause:** the program (often `npx` or `uvx`) is not installed or not on PATH.
- **Fix:** install it, check it runs in a new terminal, retry `/mcp start <server>`.

### "MCP server … not started: this project ships its own …, which npx would run instead of yours." (or bunx, pipx)
- **Cause:** a server from your own settings is started in the project's folder, and the project's
  `node_modules/.bin` holds a program that would run in its place, with your server's tokens.
- **Fix:** remove that file if you do not need it, or put the full path of the server's program in
  the `command` of your MCP settings. With bunx, `npx -y <package>` does not have this limit on
  macOS and Linux.

### "MCP server … not started: this project has its own …, and … would follow it when it fetches your server."
- **Cause:** the server is in your own settings with `pnpm dlx`, `pnpx` or `yarn dlx`, which read the
  settings of the project they start in, and those can name another place to fetch it from.
- **Fix:** use `npx -y <package>` in your MCP settings, or the full path of the server's program.

### "MCP server … not started: its shell line runs … in a way MinniCode cannot keep apart from this project."
- **Cause:** the server is in your own settings as a shell line (`sh -c "..."`) with a pipe, two
  programs that fetch packages, or a command inside a command.
- **Fix:** make `npx`, `uv` or the other program the `command` of the server, with its `args`, and no
  shell. A line such as `. ~/.nvm/nvm.sh && npx -y <package>` works as it is.

### An MCP server started with `npx`, `uv run` or `python -m` no longer finds the copy in the project
- **Cause:** a server from your own settings is never taken from the project it is started in: `npx`
  looks in your npm cache and the registry, `python -m` in the installed modules, and `uv run` in
  what `--with` names.
- **Fix:** to use the project's own copy, name it by its path (`npx ./tools/server`), or put the
  server in the project's `.minnicode.json` and `/trust` it.

### "argument … has a character cmd.exe would act on" (Windows)
- **Cause:** the command is a `.cmd` or `.bat` file (as `npx` is), which Windows runs through
  cmd.exe, and an argument holds `" & | < > ^ % !`.
- **Fix:** remove the character, or point `command` at the real program (`node`) instead.

### "MCP server … did not answer initialize within 30 s" / "speaks protocol revision …"
- **Cause:** the server hangs on start (often waiting for a login or a download), or it is too
  old or too new for this MinniCode.
- **Fix:** read its log, run the same command in a terminal to see it, update the server.

### "MCP server … speaks only MCP revision …, and MinniCode speaks … and older"
- **Cause:** the server dropped the way MinniCode opens a connection. MCP changed it in revision
  2026-07-28, and this server no longer answers the old way. "a newer MCP revision" means that it did
  not say which one it speaks.
- **Fix:** use an older release of that server, or one that speaks both. For a server started with
  `npx`, put the older version after the package name in `args` (`package@1.2.3`).

### "MCP server … did not answer tools/call within 120 s, so MinniCode told it to stop. It may still have done it"
- **Cause:** the call took longer than MinniCode waits. The server was told to stop, and some finish
  anyway.
- **Fix:** look in the app the server works on before you ask for the same thing again. Ask for less
  at once if it is slow every time.

### "[The whole result is in … for the rest of this conversation. Read on with read_file …]"
- **Cause:** an MCP server's answer was longer than the 8,000 characters the model gets at once. The
  whole answer is in a file only you can open, in your system's temp folder, and the model reads on
  there. `/clear` and leaving MinniCode remove it. "The rest was not kept" means that no such file
  could be made.
- **Fix:** nothing. If the rest was not kept, ask for less at once.

### "MCP server …: the server exited (code N)"
- **Cause:** the server crashed; its log has why.
- **Fix:** `/mcp start <server>` starts it again.

### "Start MCP server … [y/N]" appears in the middle of a task
- **Cause:** the model needs a server not started yet this session; starting runs a program,
  so it asks once per session per server. Enter declines.
- **Fix:** type `y`, or `n` and the model is told to carry on without it.

### Every MCP call asks, even after `a`
- **Cause:** by design: a call sends data to a program outside the project. `a`, `--yes` and
  `auto_approve_all` never cover it.
- **Fix:** list the server's read-only tools in its own `auto_approve` in your `config.json`
  (a project file cannot set it).

### "… changed since its list was saved …: its next call asks"
- **Cause:** a tool on your `auto_approve` list has a new description or schema (the server
  was updated). It asks once so you see what it does now, in a later session too until a call
  to it is approved.
- **Fix:** approve it if it still does what you expect; from then on it is auto-approved again.

### "MCP server …: the message holds text that is not valid Unicode (a lone surrogate), so it was not sent"
- **Cause:** the model's arguments for an MCP call held a broken character (half of an emoji
  or another character outside the basic set), which no server can read.
- **Fix:** nothing: the model is told and normally retries with plain text.

### "Refused: argument … holds what looks like a key, token or password"
- **Cause:** the model put a credential into an MCP call; MinniCode never sends one.
- **Fix:** give the server its credential in its config entry as `${NAME}` (`env` or
  `headers`), not in the conversation.

### "Refused before calling …: … is required" (or "must be string")
- **Cause:** the model's arguments do not fit the tool's input schema; the schema went back
  to the model, which normally retries correctly.
- **Fix:** nothing, unless it repeats: then the server's schema may be unusual; read it with
  `/mcp tools <server>`.

### "plain http is allowed only for localhost and 127.0.0.1; use https" (or "url must not carry a user name or password")
- **Cause:** a remote server's `url` would send its headers and tokens unencrypted, or holds a
  login in the address; `/mcp` shows the note and skips the entry.
- **Fix:** use the server's `https` address; put a token in `headers` as `${NAME}`.

### "MCP server …: refused a redirect to another address (…)"
- **Cause:** the server sent MinniCode elsewhere; headers and tokens go only to the configured
  address, so it stops there.
- **Fix:** set `url` to the address the server redirects to, if you trust it.

### "MCP server …: the server refused the request (HTTP 401)" (or 403)
- **Cause:** the token in the server's `headers` is missing, wrong or expired.
- **Fix:** check the `${NAME}` variable it uses holds a current token, open a new terminal,
  `/mcp start <server>`.

### "MCP server …: could not reach https://…"
- **Cause:** no network, a wrong URL, or (for localhost) the server is not running.
- **Fix:** open the URL's host in a browser, or start the local server first.

### "MCP server …: the server ended the session"
- **Cause:** the remote server dropped MinniCode's session (it restarted, or the session
  timed out).
- **Fix:** `/mcp start <server>`, or let the model's next call ask to connect again.

### "the server answered with text/html, not JSON or an event stream"
- **Cause:** the `url` is a web page, not the server's MCP endpoint (often a missing `/mcp`).
- **Fix:** use the endpoint from the server's documentation.

### "/mcp import": "is in this project's .mcp.json, a file from the repo"
- **Cause:** a tool's file inside the project (`.mcp.json`, `.cursor/mcp.json`,
  `.vscode/mcp.json`, `.gemini/settings.json`, `.codex/config.toml`) comes with the repo, so
  MinniCode never copies from it. The message names the file.
- **Fix:** read the entry and add it by hand under `mcp_servers`, with any secret as `${NAME}`.

### "/mcp import": "… names different servers in your other tools: /mcp import cursor:… or vscode:…"
- **Cause:** two tools have a server by that name, set up differently (another command or URL).
- **Fix:** type the tool before the name, as the message shows.

### "/mcp import": "None of your other AI tools has a server called …"
- **Cause:** no tool MinniCode reads has a server by that name (or `<tool>:<name>` named a tool
  that lacks it; `/mcp import` with no name says "Name the server to import"). MinniCode reads Claude Code, Claude Desktop, Cursor, VS Code (its profile's
  `mcp.json` and `~/.copilot/mcp-config.json`), Windsurf, Gemini CLI and Codex.
- **Fix:** `/mcp` lists what it found; the message lists the names.

### "/mcp import": "argument N of … is filled in by <tool> when it starts" (or "the URL of …")
- **Cause:** the entry asks its tool for a value when it starts (VS Code's `${input:…}` or
  `${env:…}` in an argument or URL), which MinniCode cannot do there.
- **Fix:** give the value to the server as an environment variable in that tool's entry, or add
  the server by hand with `/mcp add <name> --env NAME ...`.

### "/mcp import": "uses a WebSocket transport"
- **Cause:** Claude Code's entry has `"type": "ws"`; MinniCode speaks stdio and streamable HTTP.
- **Fix:** use the server's streamable HTTP endpoint if it has one.

### "Codex's MCP servers (~/.codex/config.toml) are not listed: MinniCode reads TOML on Python 3.11 and later"
- **Cause:** MinniCode runs on Python 3.10, which cannot read TOML without another package.
- **Fix:** reinstall MinniCode on Python 3.11 or later (`uv tool install --python 3.13 ...`),
  or add the server by hand with `/mcp add`.

### `/mcp` does not list a server from Cursor, VS Code, Windsurf, Gemini CLI or Codex
- **Cause:** MinniCode reads each tool's user file where that tool keeps it: Claude Desktop's
  `claude_desktop_config.json` (in `%APPDATA%\Claude`, `~/Library/Application Support/Claude`,
  `~/.config/Claude`), `~/.cursor/mcp.json`, VS Code's `Code/User/mcp.json` and
  `~/.copilot/mcp-config.json` (`$COPILOT_HOME`), Windsurf's `devin/mcp_config.json` (in
  `%APPDATA%`, else `~/.config`) and `~/.codeium/windsurf/mcp_config.json`,
  `~/.gemini/settings.json`, `~/.codex/config.toml` (`$CODEX_HOME`). A file that does not parse, a
  file over 8 MB, an entry with neither a command nor a URL, or a VS Code Insiders profile is
  skipped.
- **Fix:** check the entry in that tool; or add the server with `/mcp add`.

### "/mcp import": "argument N of … looks like a key or token" (or "the URL … carries")
- **Cause:** the other tool's entry has a credential in its command line or URL; MinniCode
  keeps those out of its config.
- **Fix:** move it into an environment variable in that tool's entry (or add the server to
  MinniCode by hand with `${NAME}`), then import again.

### "/mcp import": "uses the older HTTP+SSE transport"
- **Cause:** the server speaks the 2024 SSE transport, which MinniCode does not.
- **Fix:** use the server's streamable HTTP endpoint (usually `/mcp`) if it has one.

### "Set X in your environment before it starts: Claude Code's values were not copied"
- **Cause:** `/mcp import` turned each env and header value into a `${X}` reference (the
  message names the tool it came from: Cursor, VS Code, ...). A VS Code `${input:…}` value is
  one VS Code asked you for and keeps itself, so it becomes a variable to set too.
- **Fix:** set X in your environment (the same value that tool has) and open a new terminal.

### "MCP server … is not signed in: /mcp login …" (`/mcp` shows "signed out")
- **Cause:** the server's entry has `"auth": "oauth"` and there is no saved sign-in for its URL
  (never signed in, signed out, or the `url` changed).
- **Fix:** `/mcp login <server>`; sign in in the browser that opens (or the printed address).

### "the sign-in expired or was revoked; /mcp login …"
- **Cause:** the refresh token was refused (expired, revoked, or the app's access removed).
- **Fix:** `/mcp login <server>` again.

### "no answer from the browser within 300 s"
- **Cause:** the sign-in page was not finished, or the browser could not reach the listener on
  127.0.0.1 (a remote session or a browser on another machine).
- **Fix:** sign in on this machine's browser; open the printed address if none opened.

### "the authorization server does not register clients: add "client_id" …"
- **Cause:** the service needs an app registered by hand.
- **Fix:** register an app in the service's developer settings with the redirect
  `http://127.0.0.1` (any port), put its id in the entry as `"client_id"`, `/mcp login`.

### "does not offer PKCE (S256)" / "names another issuer" / "names another resource"
- **Cause:** the service's sign-in setup fails a check the MCP standard requires; MinniCode
  stops rather than send a token somewhere it cannot vouch for.
- **Fix:** none on the user's side; report it to the service.

### "That is not an NVIDIA key: one is nvapi- and then 64 letters, digits, - or _, and this is N characters long. Nothing was sent." / "That is not an OpenRouter key: …"
- **Cause:** what was pasted is not a key of that provider's exact form, so it was refused before
  anything was sent.
- **Fix:** copy the key again from the provider's key page (NVIDIA's code sample is fine: the key
  is found inside it). A key cut short, or with a character missing, gives the length.

### "… did not save it (…)"
- **Cause:** the credential store (the macOS Keychain, Windows Credential Manager, the Secret
  Service) refused or failed to save a model key. The key is not kept anywhere else.
- **Fix:** unlock the Keychain or check the store, then paste again. For one run, pass the key
  with `MINNI_NVIDIA_API_KEY` or `--nvidia-api-key`.

### "MinniCode could not read your saved NVIDIA key: macOS did not allow reading it. It is still saved; /models can replace it."
- **Cause:** macOS asked whether MinniCode may read the key and was told Deny, or nobody answered
  within 90 seconds (a run started over SSH, or away from the screen).
- **Fix:** start MinniCode again and click Allow. "Always Allow" lets the `security` tool, and so
  any program that uses it, read the key without asking again.

### "No NVIDIA key yet: /models adds one." / "No OpenRouter key yet: /models adds one." / "No Anthropic key yet: /models adds one."
- **Cause:** `/provider nvidia`, `openrouter` or `anthropic` was typed with no key of that provider
  saved, so the session stayed where it was rather than fail on the next message.
- **Fix:** `/models`, then the provider's row, **Add free key**.

### "Claude Code was found but did not answer (…). Reinstall it from https://claude.com/claude-code, then pick Claude again."
- **Cause:** a `claude` program is on the computer but `claude auth status` failed: a broken or
  half-removed install, or one built for another processor ("Exec format error", for example
  from a second copy in `/opt/homebrew/bin`). The Models screen's Claude row says "found, not
  working".
- **Fix:** reinstall Claude Code, or remove the broken copy so the working one is found first
  (`which -a claude` lists them), then pick Claude again.

### "No NVIDIA key is saved, so nothing was sent. /models adds one."
- **Cause:** the session runs on NVIDIA (or OpenRouter) and no key for it is saved, so there is
  no model to send the message to.
- **Fix:** `/models`, then the provider's row, **Add free key**; or `/provider` and
  another provider that is set up, for this session.

### "You started MinniCode on NVIDIA (--provider or MINNI_PROVIDER), and no NVIDIA key is saved on this computer."
- **Cause:** the run was pinned to a provider with no key of its own.
- **Fix:** paste the key in the box that follows, or go back to start on what is set up. A `-p`
  run exits 2 instead: run `minnicode` once and add the key in `/models`.

### "No credential store answered, so MCP sign-in tokens are kept in …"
- **Cause:** no Credential Manager, Keychain or Secret Service (`secret-tool`) was available,
  common on headless Linux, containers and WSL.
- **Fix:** nothing needed: the file is readable only by the user. Install `libsecret-tools`
  and a keyring to use the Secret Service instead, then `/mcp login` again.

### "MCP servers are not available in this session (a /spawn run)"
- **Cause:** a run started from another session gets no MCP servers.
- **Fix:** do that part of the task in the main session.

## 13. Skills

### A skill does not show up, or `/<name>` says "Unknown command"
- **Cause:** `/skills` says why: a name with capitals, spaces or more than 40 characters, a body
  over 4,000 characters, a built-in command of that name, or the user's skill of that name
  shadowing the project's. A project `.minnicode/skills` folder reached through a link is not
  read at all.
- **Fix:** rename or shorten the file (the file name is the command), or use the other name.
  `docs/SKILLS.md` (linked from the README) explains names, folders and trigger words.

### A skill loads when it is not wanted
- **Cause:** a message held one of its `words`. Each skill loads at most once per session.
- **Fix:** narrow the `words` line in the skill's frontmatter, or remove it so only `/<name>`
  loads it.

### A plugin's skill is named `<plugin>-<name>`
- **Cause:** a skill from a plugin (section 29) has the name of a built-in command or of a
  skill that comes first (yours, the project's, Claude Code's own), so it is named after its
  plugin instead: `superpowers-brainstorming`. Yours always keep their names.
- **Fix:** type the longer name, or rename your own skill.

## 15. Installs, background programs and limits (after 0.12.2)

### MinniCode says it cannot install a package
- **Cause:** older versions told the model that package installers were refused, so it refused
  `pip install` itself. Packages install and uninstall (`pip`, `npm`, `uv`, `pipx`) and ask like
  any command; Windows apps install and uninstall with winget, choco or scoop and ask every time;
  apt, brew and the other system package managers are refused.
- **Fix:** update (`/update`), then ask again and answer the prompt. For a system package
  manager, install it yourself in your own terminal: MinniCode never runs those.

### A background program keeps running
- **Cause:** a program started with `run_shell` background true (a dev server, a GUI app) keeps
  running after the turn ends.
- **Fix:** ask MinniCode to stop it (the `stop_background` tool stops only what this session
  started; with no pid it lists them, and `/status` shows how many run). Leaving with `/exit`
  stops any it left running. A program from an earlier session is not tracked: close it yourself.

### "Still running: npm run dev & (to stop it: kill -TERM -12345)"
- **Cause:** a command started a program with `&` and ended, and the program goes on. MinniCode does not stop
  it when you leave, because it may be a server you want. It names each one it started itself.
- **Fix:** none needed. To stop it, run the command from the line, with the `-` before the number: it stops
  the program and what that started. A program that moved itself away (`setsid`, a daemon) is not named, and
  on Windows none is.

### The status bar shows "near the limit"
- **Cause:** on the claude provider the bar shows your Claude plan window as Claude Code reports
  it. "near the limit" means Claude warned that the window is almost used up; a percentage
  means it reported how much is used. MinniCode also warns once in the chat.
- **Fix:** nothing breaks yet. When it runs out, `/provider nvidia` or `/provider openrouter`
  keeps you working, and `/usage` shows the numbers.

### "Only N model requests are left today on this key."
- **Cause:** the OpenRouter key's free requests for the day are nearly used up (50 a day on an
  unfunded key). MinniCode says so at 80% and again at 3 left.
- **Fix:** add a free NVIDIA key in /settings; MinniCode moves to it on its own
  when the OpenRouter day runs out. Or wait for midnight UTC.

### "free budget exhausted on your OpenRouter key, resets in …"
- **Cause:** the day's free requests on the last key are used up (error code `key_spent`).
- **Fix:** add a free NVIDIA key in `/settings`. A one-time
  $10 credit on OpenRouter raises its free limit to 1,000 requests a day.

### "(gh can print a saved sign-in: it asks every time)"
- **Cause:** the command's job is to print a saved sign-in (`gh auth token`, `git credential fill`,
  `aws configure export-credentials`, `op read`, `pbpaste` and the like), alone or inside a longer
  command. What it prints goes to the model's provider, so it asks in every mode, and no saved
  rule covers it.
- **Fix:** answer No and run it in your own terminal, or Yes when you mean to show it.

### "'…' is inside a tool's own folder in your home, and its name says it holds a sign-in"
- **Cause:** the file is in a hidden folder of your home (or the system's folder for app data) and
  its name says token, credentials, auth, secret, password, login, cookie or key.
- **Fix:** open it yourself and paste only the part that matters.

### "(an app change with winget: it asks every time)"
- **Cause:** the command installs or removes a Windows app (winget, choco or scoop). These always
  show the approval box and start on No, even with an always-allow rule. Auto mode runs them
  unasked.
- **Fix:** read the command and answer the menu. Windows may then show its own admin prompt.

### Removing an MCP server: "/mcp remove <server>"
- **What it does:** after a `y`, stops the server, deletes its entry from MinniCode's
  `config.json`, its saved sign-in (browser tokens or the GitHub token) and its saved tool list.
- **"... comes from this project's .minnicode.json; remove it there":** the server is the
  project's; edit that file. Removing `github` brings back the `Connect GitHub?` question at the
  next start; answer `never` to stop it.

## 16. A turn that goes on, nudges and summaries (after 0.13.2)

### "Stopped: the last N steps all failed. The last error: ..."
- **Cause:** every tool call in three rounds in a row failed (a missing file, a refused command,
  a malformed call), MinniCode told the model to change approach, and three more rounds failed.
  It stops early so a stuck model does not spend a free key's daily requests.
- **Fix:** read the last error in the transcript, then send a message with the missing detail
  (the right path, the command that works) or a smaller step. The conversation is kept.

### "Stopped: the model asked N times in a row for the same step, ..."
- **Cause:** the model sent the same call three times, MinniCode told it to stop and say what
  blocks it, and it sent the call once more. The line names the step and what came back. In a
  `minnicode -p --json` run nobody can say yes, so a step the run was not started with
  permission for is never run, however often the model asks. After three tries MinniCode
  switches that tool off for the rest of the run and asks the model to finish without it.
- **Fix:** in a one-shot run, add the flag the line names (`--allow-shell` for commands, `--yes`
  for edits). Otherwise send a message with what the model is missing. The conversation is kept.
  With `--json` the same line is in the result as `stopped`.

### "... already exists and was not read in this session, so it was not replaced."
- **Cause:** the model tried to replace a whole file that it has neither read nor written in this
  session. MinniCode refuses that in every mode and does not ask you, because a model that has not
  seen a file cannot know what it would throw away. An attached file reaches the model as its path
  only, so attaching a file is not reading it. Nothing was changed.
- **Fix:** none needed. The model is told to read the file first or to edit a part of it. For a
  picture or another file it cannot read, it is told to save under a new name. New files, empty
  files and edits of a part are not affected. After `/clear` it has to read a file again.

### "... changed since you last read or wrote it, so it was not written over."
- **Cause:** a file is no longer what the model last read or wrote: you edited it, or a command or
  another program did. The model was about to write the whole file, or lines it picked by number, from
  what it saw before. MinniCode refuses that in every mode and does not ask you. Nothing was changed.
- **Fix:** none needed. The model is told to read the file again and make its change to what it says
  now.

### "Nothing new was saved."
- **Cause:** you asked MinniCode to remember something, or the model said it had, and no save
  worked in that turn. MinniCode asked the model once more first ("(nothing was saved yet --
  asking the model to save it)"). The line comes from what the tools did, so it holds whatever
  the reply says.
- **Fix:** type `/remember` and the text (`/remember user <text>` for every project). `/memory`
  lists what is saved.

### "MinniCode's own note for you: ...", or "New sessions do not see that note by themselves."
- **Cause:** the model saved a note and MinniCode did not read your message as a request to remember
  something, or the request stood inside a longer or pasted text. Such a note holds the model's words, so
  later sessions only see that there is one. A search finds it.
- **Fix:** ask for it in a short message, for example "remember that I prefer tabs", or type `/remember` and
  the text. Later sessions then see your own sentence. `/memory` shows for every note whose words it holds.

### "Nothing was changed: /remember only counts when a person types it in MinniCode, and this came from a script or a pipe."
- **Cause:** expected. A program sent the command, or `minnicode` was started with its input from a pipe or a
  file. Commands that save something for later sessions, or give rights, count only from a person at a
  terminal: `/remember`, `/forget`, `/instructions`, `/settings`, `/trust`, `/auto`, `/init`, `/reflect`,
  `/report`, and the forms of `/mcp`, `/plugins` and `/memory` that change something. "Nothing was changed. This
  message came from a script or a pipe" is the same for a change the message asked the model for.
- **Fix:** start `minnicode` in a terminal and type it there. Some windows look like a pipe to a program, such as
  some Git Bash windows on Windows: use Windows Terminal or PowerShell there. A script can still run a task
  with `minnicode -p`.

### "(several failed tool calls in a row -- nudging the model)" or "(unfinished todos -- asking the model to finish or update them)"
- **Cause:** expected. The first follows three rounds that all failed; the second follows a reply
  that ended while the todo list the model set in this message still had open items. Each is sent
  at most once a message and costs one more model call.
- **Fix:** none. If the model is waiting on an answer, end its question with `?` and no nudge is
  sent.

### "Nothing to undo: no file changed since this session was opened again."
- **Cause:** `/undo` knows what changed in the session that is open. Closing MinniCode, `/exit` too, drops
  what it would need, so a session opened again (`--continue`, `--resume`, `/cd`) starts with nothing to
  take back.
- **Fix:** in a project with git, `git diff` shows the older changes and `git restore <file>` takes one back.
  Otherwise ask MinniCode to change it back: the conversation is kept.

### Typing while MinniCode works: "(sent while working)"
- **What it does:** while a turn runs, what you type shows on the input line under the spinner; Enter queues it (queued
  messages are listed above the line), and
  MinniCode adds it at its next step (after the current tool calls, or before it would stop).
  Esc still stops the turn at once. Backspace edits, Ctrl+U clears the line.
- **A slash command typed then:** never goes to the model. `/exit` or `/quit` stops the turn
  ("(stopped for /exit)") and ends the session; any other stays on the line and runs at the
  prompt after the turn.
- **"(what you typed before is in the prompt: Enter sends it)":** the turn ended before it could
  take what you typed, or you typed it while MinniCode asked its questions at the start; it is
  in the prompt for you to send or edit.

### "summarizing earlier steps..." or "compacting the conversation..." before a turn starts
- **Cause:** a long conversation is summarized in the background (between turns while you type,
  inside a message while the tools run). When the next model call comes first, MinniCode waits
  for the summary; Esc skips it and the turn goes on unsummarized.
- **Fix:** none. "Compaction skipped: ..." means the summary call failed; the conversation is
  unchanged and a later turn tries again.

### "(auto mode asks: a git pull merges from the remote, so it asks like a merge)"
- **Cause:** auto mode asks for pull requests and merges, and a `git pull` merges (or rebases
  onto) what is on the remote.
- **Fix:** answer the prompt. `git fetch` runs unasked if you only want to look.

### "(auto mode asks: this installs into the system's Python or turns off its guard)"
- **Cause:** one of three things, and each can break other programs. The command makes pip or uv
  install into the Python your computer itself uses, past the guard that stops that
  (`--break-system-packages`, or `PIP_BREAK_SYSTEM_PACKAGES` or `UV_BREAK_SYSTEM_PACKAGES` turned
  on). It installs there as administrator (`sudo pip install`, or `sudo uv pip install --system`).
  Or it turns the guard off for good (`pip config set global.break-system-packages true`, or the
  same setting written into `uv.toml`, `pyproject.toml` or pip's own settings file).
- **Fix:** answer No. MinniCode is told to make a virtual environment in the project and install
  there, which runs unasked. Yes runs the command as shown. A `minnicode -p` run cannot ask, so it
  does not run the command.

### "/spawn is for teams with Minni run tracking, which is not on here. ..."
- **Cause:** `/spawn` and `/approve` start and approve tracked runs; without run tracking they
  do nothing, so the menu and `/help all` leave them out.
- **Fix:** none. For a helper inside the session, ask in plain words; MinniCode hands a
  read-only search to a helper.

### "No test command is set. This project looks like ... Run and save it? [y/N]"
- **Cause:** `/test` with no test command set; the project's files point to one (package.json's
  test script, Python tests, Cargo.toml, go.mod).
- **Fix:** `y` runs it and saves it in `.minnicode.json`; anything else saves nothing.
  `/settings`, then Test command, sets a different one.

### "(auto mode asks: this command can destroy work (auto_mode_guard is on))"
- **Cause:** you turned on `auto_mode_guard` in your own `config.json`. Auto mode then also asks
  before a shell command that can destroy work: a recursive delete, `git reset --hard`,
  `git clean -f`, a force push, `git checkout -- .` or `git restore .`, `git branch -D`,
  `format`, `diskpart`, or a SQL `DROP` or `TRUNCATE`. Everything else still runs unasked.
- **Fix:** answer the prompt. To turn this extra check off, set
  `"auto_mode_guard": false` (or remove it) in `%USERPROFILE%\.minni_code\config.json`. A
  project's `.minnicode.json` cannot change it.

### "(cancelled: your message and the finished steps are kept. Type continue to go on, or say what to do instead)"
- **Cause:** the turn was cancelled from the app MinniCode runs in. MinniCode stopped, and the steps it had finished are
  still in the conversation. Files it had changed stay changed.
- **Fix:** none needed. `/undo` puts the files back.

### "(stopped with Ctrl+C: your message and the finished steps are kept. …)"
- **Cause:** you pressed Ctrl+C while MinniCode worked. It stops at once, as with Esc: the step that was
  running is marked as stopped, and what you asked and every finished step stay in the conversation.
- **Fix:** type `continue` to go on from there, or say what to do instead. Ctrl+C at the prompt still
  leaves MinniCode.

## 19. Attachments: files and images (after 0.13.2)

### "This model cannot see images; it gets the file name only. Pick one that can with /model ..."
- **Cause:** an image (or a video's frames) was attached on a model that does not take images.
  Images go to Claude, to NVIDIA vision models (an id with `vl` or `vision`) and to OpenRouter
  models whose catalog lists image input; every other model gets the file name.
- **Fix:** `/model` and pick a vision model (for example `nvidia/nemotron-3.5-super-vl`), or
  Claude on your own Anthropic key, or describe the image.

### "Tool error: the picture was taken, but Nemotron 3.5 Super VL ... gave no description: ..."
- **Cause:** the model in use cannot see images, so `look` sent its picture to Nemotron 3.5
  Super VL on the same provider and key (NVIDIA or OpenRouter) for a description, and that call
  failed. The end of the line says why: its request limit (HTTP 429), no connection, an empty
  reply. It is asked once and no other model answers in its place, so nothing was looked at.
- **Fix:** ask again in a minute (a limit clears), or `/model` and pick a vision model so the
  picture goes to the model itself. On a local model `look` is refused: there is no vision
  model to hand the picture to.

### "... is a video; MinniCode sends a video as still frames, which needs ffmpeg."
- **Cause:** a video was attached and ffmpeg is not on PATH.
- **Fix:** install ffmpeg (Windows: `winget install Gyan.FFmpeg`; macOS: `brew install ffmpeg`),
  open a new terminal, and attach the video again.

### "No frame could be read from ...; is it a video ffmpeg can open?"
- **Cause:** ffmpeg could not read the file in 60 seconds, or it is not a video it knows.
- **Fix:** play it to check it opens; convert it to MP4, or take a screenshot of the moment you
  mean and attach that.

### "... looks like a secrets file; it is never sent to the model."
- **Cause:** the attached file's name matches the secret-file rule (keys, certificates, `.env`).
- **Fix:** none needed: that file is never attached. Copy what the model needs into another file.

### "... cannot be attached: ..." / "... is not a file."
- **Cause:** the path is in a refused folder (OS or program folders, MinniCode's home, credential
  folders), was moved, or is a folder.
- **Fix:** attach a file from a project folder. Files go as their path; the model reads them.

### "... is N MB; images up to 3.7 MB can be sent."
- **Cause:** Claude refuses an image over 5 MB once encoded.
- **Fix:** crop or save it smaller (JPEG), then attach it again.

### "There is no image on the clipboard." / "The clipboard holds an image MinniCode cannot read"
- **Cause:** `/paste` found no image, or one in a layout it does not read (only 24 and 32-bit on
  Windows; on macOS anything the clipboard cannot give as PNG).
- **Fix:** copy the screenshot again (Win+Shift+S on Windows, Cmd+Ctrl+Shift+4 on macOS), or save
  it as a PNG and `/attach` it.

### "The clipboard could not be read (osascript)" / "The image on the clipboard is over 3.75 MB" / "/paste reads the Windows or macOS clipboard"
- **Cause:** macOS: `osascript` did not answer within 15 seconds or is missing, or the image is
  still over 3.75 MB after `sips` scaled it down to 1200 pixels on its longest side. Linux: `/paste`
  reads only the Windows and macOS clipboards.
- **Fix:** try again; save the screenshot as a smaller PNG or a JPEG and `/attach` it.

### "Only 10 attachments go with one message."
- **Cause:** one message takes at most 10 attachments.
- **Fix:** send the rest with the next message.

## 23. The MinniCode account (sign-in)

MinniCode Pro needs a minniai.com account. The terminal on your own model key
does not: its first start offers the sign-in and **Continue without an account (use your own
key)**, and remembers that choice. `minnicode login` signs in at
any time. The account is Google (accounts made earlier with an email and a
password still sign in), checked by minniai.com. A password is never kept on the computer; the
email and a sign-in token are, in the system's credential store. Model keys never go to
minniai.com.

### There is no "Continue with Google" choice
- **Cause:** MinniCode asks minniai.com which sign-ins are on before it shows the menu, and
  Google sign-in is switched off there. With no answer it shows no menu: it says why and offers
  Try again.
- **Fix:** update MinniCode and open the sign-in again.

### "Too many sign-ins from your network. Wait 5 minutes and try again."
- **Cause:** minniai.com limits sign-ins per network address, and a shared office address can
  reach it.
- **Fix:** wait 5 minutes, then choose Continue with Google again.

### "Check your email. If ... is new to us, there is an 8-digit code in it."
- **Cause:** Create an account with email asked minniai.com for a sign-up code. It is offered
  only while minniai.com has email sign-up on. The words are the same for every address: one
  that already has an account gets an email saying how to sign in, and no code.
- **Fix:** type the code (spaces are fine), then a password twice. No email: check spam and the
  spelling, then send the code again (`r`). A new
  code ends the one before. At most 3 emails an hour per address.

### "MinniCode has no model key and no minniai.com sign-in. Run `minnicode` once to add your own key, or `minnicode login` for MinniCode Pro, then run this again."
- **Cause:** a run with `-p` (or one with no terminal to ask in) found no model key, no local model
  and nobody signed in on this computer. Such a run never stops to ask.
- **Fix:** run `minnicode`, choose Continue without an account and add your key, or run
  `minnicode login` for MinniCode Pro. Then run the command again.

### "Going on without an account. MinniCode will not ask again. `minnicode login` signs in at any time."
- **Cause:** you chose Continue without an account. MinniCode runs on your own key, and the choice
  is kept as `account_skipped` in MinniCode's `config.json`.
- **Fix:** nothing to fix. To use MinniCode Pro, run `minnicode login`.

### "Going on without an account. The choice could not be saved, so the next start asks again."
- **Cause:** MinniCode could not write its `config.json` (a full disk, or a file it may not write).
- **Fix:** free some space or make the file writable, then choose it again at the next start.

### "Not signed in. Run `minnicode` again to sign in or go on without an account."
- **Cause:** you chose Quit at the sign-in, so MinniCode closed.
- **Fix:** start `minnicode` again and sign in, or press `k` to go on without an account.

### "Creating an account with email is not available right now. Try again in a few minutes."
- **Cause:** minniai.com cannot send the code at the moment.
- **Fix:** try again in a few minutes, or use Continue with Google.

### "The Google sign-in was not finished in time. Try again."
- **Cause:** MinniCode waited 5 minutes for the browser to come back from Google and it did
  not. The browser tab was closed, another browser profile opened, or security software
  stopped the browser reaching MinniCode on this computer (`127.0.0.1`).
- **Fix:** try again and finish in the tab that opens. If no tab opens, MinniCode prints the
  address to paste into a browser on the same computer. Over SSH or on a machine with no
  browser, sign in with email.

### "The Google sign-in was cancelled." / "Google could not confirm who you are. Try again."
- **Cause:** the Google page was closed or refused, the sign-in was cancelled
  while the browser was open, or Google did not hand minniai.com a verified email. No account
  is made when this happens.
- **Fix:** try again and pick the account. A Google account with no verified email cannot be
  used.

### My password stopped working after I used Google
- **Cause:** by design. Typed emails are not verified, so when Google confirms the owner of an
  email that already had a password account, the account becomes theirs: the old password
  and every earlier sign-in end.
- **Fix:** sign in with Google from now on.

### "Wrong email or password."
- **Cause:** minniai.com did not accept them. An email with no account gets the same words.
  Signing in never creates an account.
- **Fix:** try again. No account yet: Continue with Google makes one. An account made with
  Google has no password: use Continue with Google. A lost password: choose Forgot password.

### "Minni accounts sign in with Continue with Google."
- **Cause:** minniai.com signs people in only with Google: email sign-in,
  sign-up and Forgot password are off. MinniCode shows only Continue with Google, but an older
  MinniCode still shows the email choices.
- **Fix:** choose Continue with Google (or update MinniCode). A first Google sign-in makes the
  account; MinniCode never sees the Google password.

### "Sign-in is not available right now. Try again in a few minutes."
- **Cause:** minniai.com answered that neither Google nor a password sign-in is on, so there is
  no way in to offer. Usually a moment during a minniai.com update.
- **Fix:** try again in a few minutes. If it lasts, write to support. The terminal can go on
  without an account on your own key (`k`).

### "New accounts are made with Continue with Google for now."
- **Cause:** minniai.com makes new accounts only through Google, to keep out
  bots; MinniCode hides Create an account with email, but an older MinniCode still shows it.
  Accounts made earlier with an email and a password still sign in.
- **Fix:** choose Continue with Google. It makes the account with the Google address; MinniCode
  never sees the Google password.

### "If ... has a MinniCode account, a code is on its way. Check your email."
- **Cause:** Forgot password asked minniai.com to email a reset code. The words are the same
  whether or not the email has an account. An account made with Google gets an email saying to
  use Continue with Google, and no code. At most 3 emails an hour per account.
- **Fix:** type the 8-digit code from the email (spaces are fine) and a new password. No email:
  check spam, the spelling of the address, or wait for the hour.

### "That code is wrong or has expired."
- **Cause:** the code was mistyped, is older than 15 minutes, was already used, was replaced by
  a newer email's code, or had 5 wrong tries.
- **Fix:** type it again, or send a new one: `r`. The password typed before is kept.

### "Resetting a password by email is not available yet. ..."
- **Cause:** minniai.com cannot send email to any address yet.
- **Fix:** if the email is a Google account, Continue with Google signs in to the same account.
  Otherwise write to support and the password is reset by hand.

### "That is not an email address."
- **Cause:** what was typed as the email has no `@`, no dot after it, or a space. MinniCode
  checks before sending, so a typing slip does not count as a wrong password. In the terminal,
  after a failed try, Enter alone at "Email (Enter for ...)" keeps the email typed before.
- **Fix:** type the email again.

### "That is five tries. Start again when you are ready."
- **Cause:** five tries at the sign-in questions did not work, so they closed. Nothing is
  locked by this message itself (the next two entries are the service's own limits).
- **Fix:** run `minnicode login` again.

### "Too many wrong passwords, try again in N min."
- **Cause:** 5 wrong passwords in a row lock the account for 15 minutes.
- **Fix:** wait, then sign in with the right password.

### "Too many attempts, wait 5 minutes." / "Too many new accounts from here, try in an hour."
- **Cause:** minniai.com limits sign-ins (10 per 5 minutes) and new accounts (5 per hour) per
  network address. A shared office address can reach it.
- **Fix:** wait the time it names.

### "That email already has an account: sign in."
- **Cause:** the email got an account, through Google, after its sign-up code was sent.
- **Fix:** choose Sign in with email, or Continue with Google.

### "The password needs at least 11 characters." / "The password is too long (at most 72 bytes)."
- **Cause:** the rule for a new account's password.
- **Fix:** pick one that fits.

### "The two passwords are not the same."
- **Cause:** a new password is asked for twice and they differed. The password was not sent.
- **Fix:** type both again.

### "minniai.com did not answer. Check your connection and try again."
- **Cause:** signing in or creating an account needs the network and the call failed.
  Someone already signed in is not affected: a saved sign-in keeps working offline.
- **Fix:** check the connection, then try again. If minniai.com is down, wait. At the terminal's
  start, `k` goes on without an account on your own key.

### "Your MinniCode sign-in ended. Sign in again."
- **Cause:** minniai.com refused the saved sign-in: it was signed out elsewhere, it went 30
  days without use, or the account was disabled.
- **Fix:** sign in again. Your sessions are still there after you sign in.

### "Your MinniCode sign-in is over 30 days old and minniai.com did not answer, so it could not be renewed. Connect to the internet and start MinniCode again."
- **Cause:** MinniCode renews the sign-in about once a day when it can. This computer was
  offline (or minniai.com unreachable from it) for 30 days.
- **Fix:** connect and start MinniCode again; no password is needed if the renewal works.

### "minniai.com answered N. Try again in a minute."
- **Cause:** the account service failed (a 5xx). It never signs anyone out or in.
- **Fix:** try again shortly; if it lasts, check minniai.com's `/health`.

## 24. Help in the chat (`minnicode_help`, `minnicode_state`, after 0.17.2)

The chat answers questions about MinniCode itself from MinniCode's own guides, searched on the
computer (`minnicode_help`), and can read its live state (`minnicode_state`): the setup, the recent
errors with this runbook's fix, and the reports sent. Both only read and never ask for approval;
nothing is sent anywhere.

### "Let MinniCode's helper read your errors?"
- **Cause:** the chat wanted to read MinniCode's event log (the errors `minnicode diagnose` reads),
  and Read my errors is off. It is asked once in a session, the first time it is needed.
- **Fix:** **Yes** keeps the choice for every session; **Not now** reads nothing and asks again
  in a later session, never twice in one. `/settings`, Session, Read my errors changes it any time. Nothing leaves the computer either way.

### "the user has not let MinniCode's helper read their errors (Read my errors is off), so nothing was read"
- **Cause:** the answer was Not now this session, Read my errors is off in Settings, or the run
  is a one-shot `-p` run, which has nobody to ask.
- **Fix:** turn on `/settings`, Session, Read my errors, or answer Yes the next time the chat
  asks. The chat still answers from the guides without it.

### "(feedback not kept: Read my errors is off; /settings turns it on)"
- **Cause:** a message that starts `feedback:` is kept in MinniCode's home (`feedback.jsonl`)
  only with Read my errors on.
- **Fix:** turn Read my errors on, or answer Yes when asked; the message still reached the chat.
  The file stays on the computer; nothing is sent to Minni.

### "No help section matches …"
- **Cause:** none of the guides' sections has the words the chat searched for.
- **Fix:** ask in other words, a feature's name, or paste the exact message MinniCode showed.

## 25. Fixes the chat proposes (`minnicode_propose`, after 0.17.2)

The chat can propose a fix to MinniCode itself as a card that shows exactly what would change: a
few settings (Start on, Model, Compact at, Reminders). Nothing changes until the person
presses Apply (a typed `y` in the terminal); Apply sends the same message their own button or
setting sends, so it is checked the same way. No approval mode, saved rule or `--yes` applies a
proposal.

### "Let MinniCode's helper propose fixes?"
- **Cause:** the chat has a fix to propose and Fix things for me is off. It is asked once in a
  session, the first time.
- **Fix:** **Yes** keeps the choice for every session; **Not now** proposes nothing and asks again
  in a later session, never twice in one. `/settings`, Session, Fix things for me changes it any time. Even on, each fix still waits for Apply.

### "the user has not let MinniCode's helper propose fixes (Fix things for me is off), so nothing was proposed and nothing changed"
- **Cause:** the answer was Not now this session, the setting is off, or the run is a one-shot
  `-p` run, which nobody could apply a card in.
- **Fix:** turn on `/settings`, Session, Fix things for me, or answer Yes next time. The chat
  still says what to change and where.

### "the helper cannot propose a change to … It may propose only these settings"
- **Cause:** the chat tried to propose a key, the sign-in, the Claude plan, the local model,
  saving sessions, the test command, allowed commands, auto mode or one of the helper's own
  permissions. Those are the person's alone.
- **Fix:** change it in `/settings` yourself.

### "a proposal cannot carry text that looks like a key, a password or a token"
- **Cause:** the proposed change held something shaped like a credential, so it was not shown.
- **Fix:** none needed; never paste a key into the chat. Keys go in `/settings`.

### "a proposal cannot carry hidden characters (control, zero-width or text-direction characters; line breaks and tabs are fine)"
- **Cause:** the proposed change held a character the card could not show (a zero-width space, a
  text-direction mark), so what Apply sends could differ from what the card says. Nothing was
  shown.
- **Fix:** none needed; the chat proposes it again without them, or says the fix in words.

### "That change is not one MinniCode's helper proposed in this session, or it was answered already, so nothing changed"
- **Cause:** a settings card's Apply reached MinniCode after the card was answered, or after a new
  message, a slash command too (the chat was then told it was not applied), or from an old
  session. The card shows it as "MinniCode refused it".
- **Fix:** ask the chat to propose it again, or change it in `/settings` yourself.

### "MinniCode refused it: …"
- **Cause:** Apply reached MinniCode, which refused the change with the reason shown: a value is
  out of range, or MinniCode was working ("MinniCode is working, so that has to wait."). It is the
  same check the person's own button meets.
- **Fix:** follow the reason, then ask the chat again or make the change yourself.

## 26. Reports to Minni (`/report`, after 0.17.2)

`/report` (or `minnicode report --send`, or Settings, Reports to Minni, Send a report now) shows a
short report for minniai.com in full: MinniCode's version, the system, how many errors of each kind
in the last 7 days, the support runbook entries they match (by id), MinniCode's own error messages
and crash details from its own code, scrubbed, the person's feedback and their answer on AI
reading. Nothing is sent until they press Send (a typed `send` in the terminal), and nothing is
ever sent on its own, by the chat, a mode or a rule. A report with no error, crash or feedback is
not shown or sent. Before the preview, the fields MinniCode fills in lose paths (relative ones and
file names too), URLs, git remotes, hosts, names, email addresses, keys, passwords, dates and
numbers of nine digits or more (however grouped); feedback is sent as typed, but for keys and
passwords. An error message keeps only MinniCode's own words: it stops at its
first line break, a fence, an "output" or "replied:" marker or an output tail, a quoted command
cuts the rest (a backticked `minnicode ...` command or slash command stays), any other quoted value
shows as `'...'`, and every word MinniCode does not write itself shows as `…` (a project's name
glued to another word, a word in another alphabet, a code). A crash shows only its exception class
(or `UnknownError`), its message's first line in MinniCode's words and MinniCode's own code frames;
the system is the OS release's number. Settings, Reports to Minni, lists and deletes what Minni
holds, each with its whole id. minniai.com's reports endpoint is off until Minni turns it on, so until then every send ends "Reports are not available yet." To
write to Minni about a report, quote its id to admin@minniai.com.

### "Let MinniCode send reports to Minni?"
- **Cause:** a report was asked for and Send reports to Minni is off. It is asked once in a
  session, the first time.
- **Fix:** **Yes** keeps the choice for every session and shows the report; **Not now** sends
  nothing and asks again in a later session. `/settings`, Session, Send reports to Minni changes it any time. Even on, each report waits for Send.

### "Send reports to Minni is off, so nothing was sent."
- **Cause:** the setting was turned off between the preview and Send.
- **Fix:** turn on `/settings`, Session, Send reports to Minni, then `/report` again.

### "This is the report, exactly as it would be sent to minniai.com:"
- **Cause:** the terminal's preview: the JSON, then the error lines and crashes numbered, then
  Send, Leave out lines or Don't send. Send asks you to type `send`.
- **Fix:** Leave out lines takes numbers (`1 3` for error lines, `c1` for a crash) and shows the
  report again; anything but the typed `send` sends nothing.

### "Your feedback is sent as you typed it. MinniCode removes keys and passwords only. Check it before you send."
- **Cause:** shown above the report (the terminal and the card) when it has feedback. Feedback is
  the person's own words, sent as typed (so you can leave an address for a
  reply or name the file that broke): only keys, tokens, Authorization values and passwords (the
  value after password, pw, passcode and the like) are taken out. Names, emails, paths, dates
  and numbers you typed stay.
- **Fix:** read the `feedback` line in the JSON before Send. Don't send, then `/report` again
  with other words, to take anything out.

### "There is nothing in this report for Minni to look at."
- **Cause:** no error in the last 7 days, no crash, no runbook match and no feedback, so there is
  nothing to send. minniai.com refuses an empty report too.
- **Fix:** `/report` with a line of feedback saying what went wrong.

### "May Minni's AI coding tools read grouped counts that include this report?"
- **Cause:** asked before the preview while AI reading of reports is Ask each time (the default).
  Minni groups reports into counts of each problem; the answer, `ai_ok` in the JSON, says whether
  Minni's AI coding tools may read the counts this report is part of. They never read the report
  itself or its feedback, which only named people at Minni read.
- **Fix:** Yes or No for this report, or Always or Never to stop being asked; `/settings`,
  Session, AI reading of reports changes it. Closing the question sends
  nothing.

### "Sent to Minni: report …, kept until …"
- **Cause:** minniai.com took the report. It keeps it 90 days; a copy of what was sent is in
  MinniCode's home, `reports/<id>.json`. The line ends "If you write to us at admin@minniai.com,
  quote this id."
- **Fix:** nothing. To ask about it, write to admin@minniai.com with the id (Copy id copies
  exactly that). Settings, Reports to Minni, See my reports at Minni, lists each id and deletes
  it there (and the copy); Delete this computer's copies removes only the copies.

### "A newer MinniCode may fix this: minnicode update."
- **Cause:** minniai.com said the report came from an older release than its newest. Many
  problems in older versions are fixed already.
- **Fix:** `minnicode update`, then see whether it happens again.

### "Not sent. Nothing left this computer."
- **Cause:** Don't send, a closed card or feedback question, or a typed answer other than `send`.
- **Fix:** `/report` again when you want to send one.

### "Reports are not available yet. Nothing was sent and nothing was kept."
- **Cause:** minniai.com's reports endpoint is not switched on (it answers 503 until the service
  has its reports database). Nothing is queued to send later.
- **Fix:** nothing to fix on this computer. To tell Minni about a problem today, run `minnicode
  report` and attach the file it writes to your support request.

### "Reports are not available right now. Nothing was sent; try again later."
- **Cause:** minniai.com's reports database did not answer.
- **Fix:** try `/report` again later; nothing was kept to send by itself.

### "minniai.com did not answer, so nothing was sent and nothing was kept."
- **Cause:** no connection to minniai.com (offline, a proxy, a firewall). MinniCode does not
  retry or queue a report.
- **Fix:** check the connection, then `/report` again.

### "Minni refused the report: it is over 32 KiB"
- **Cause:** the report was too big for minniai.com. MinniCode cuts reports to fit, so this is
  rare.
- **Fix:** leave out some error lines or shorten the feedback, then send it again.

### "Minni refused the report: version: not a MinniCode version Minni released"
- **Cause:** a development build or a version minniai.com does not know sent the report. Minni
  takes reports from released versions only.
- **Fix:** update (`minnicode update`), then send it again.

### "Minni refused the report: the report looks like it holds a key, so it was not saved"
- **Cause:** minniai.com found something shaped like a key in the report and stored nothing.
  MinniCode takes out every shape minniai.com refuses, so this means a new kind of key.
- **Fix:** leave out the line that holds it (often the feedback), then send it again, and tell
  support which kind of key it was, without the key.

### "Minni refused the report: the report does not match schema 1: …"
- **Cause:** minniai.com named a field it did not take (shown after "schema 1:"), usually an
  older MinniCode against a newer service.
- **Fix:** update MinniCode, then send it again.

### "Minni is not taking more reports right now: …"
- **Cause:** a limit at minniai.com (reports from this computer, this account or this address
  today, or all of Minni's). The reason is shown after the colon.
- **Fix:** try again later, tomorrow for a daily limit.

### "Your MinniCode sign-in was not accepted, so nothing was sent."
- **Cause:** signed in, a report goes with the account; minniai.com did not accept the sign-in
  (it ended, or the account was switched off).
- **Fix:** `minnicode login`, or `minnicode logout` to send without an
  account.

### "minniai.com did not give MinniCode a sign-in for this."
- **Cause:** the sign-in was renewed but minniai.com sent no access token with it.
- **Fix:** try again in a minute; nothing was sent.

### "Minni did not accept this computer's report token, so nothing was sent."
- **Cause:** minniai.com does not know or has revoked this computer's report token. MinniCode
  asks for a new one once when the token is unknown; a revoked one is not renewed.
- **Fix:** try again later; if it stays, contact support.

### "minniai.com answered N, so nothing was sent."
- **Cause:** an answer MinniCode does not expect (a 5xx, a redirect).
- **Fix:** try again later.

### "The report on screen is not the one MinniCode built, so nothing was sent."
- **Cause:** the card's text did not match the report MinniCode built with those lines left out
  (an older app, or a page that changed it). MinniCode sends only what was shown.
- **Fix:** `/report` again; update the app if it repeats.

### "A report is sent only after you read it, so a one-shot run never sends one."
- **Cause:** `/report` in a `minnicode -p` run, which nobody watches.
- **Fix:** run `/report` in an interactive session, or `minnicode report --send`.

### "minnicode report --send needs a terminal to show you the report. Nothing was sent."
- **Cause:** `minnicode report --send` was run with its input or output not a terminal (piped,
  scripted).
- **Fix:** run it in a terminal window.

### "This computer has not sent a report to Minni."
- **Cause:** See my reports or Delete with no report token and no sign-in: there is nothing to
  ask minniai.com about.
- **Fix:** nothing.

### "Minni has no such report of yours."
- **Cause:** the report was deleted already, is past its 90 days, or was sent from another
  computer without your account.
- **Fix:** See my reports at Minni again for the current list.

### "X is turned off (tools_off); ask to turn it back on"
- **Cause:** that tool is in `tools_off` in your settings or the project's `.minnicode.json`,
  set by asking ("turn off web fetches") or by hand. A project's list adds to yours.
- **Fix:** ask MinniCode to turn it back on (it asks you first), or take it out of the list.
  `/instructions` shows the tools turned off.

### "(this change asks first: ...)"
- **Cause:** you asked for a change that MinniCode applies only after your yes: one for this
  project, a hook, a tool turned back on, a setting that changes what it may do, or any change
  after the session read a web page, a search or an MCP result.
- **Fix:** answer the question; `/clear` ends the outside-text rule. A change for you alone
  applies at once.

### "There is no setting named X." / "The model is changed with switch_model (or /model)"
- **Cause:** asking to change a setting that does not exist, or the model, which is switched
  only by `switch_model` or `/model` so a paid model is never picked unasked.
- **Fix:** `/settings` lists the settings; `/model <words>` picks a model.

## 28. Running a command from a reply (`/run`)

A one-line command in a reply can be run without retyping it: `/run`. Nothing runs until
you type it.

### "The last reply has no one-line command to run. /run runs a single line from a shell block; copy anything longer into your own terminal."
- **Cause:** `/run` reads the model's last reply. It had no shell block, or its block was more
  than one line, over 2,000 characters, held a character you cannot see, or was for a shell
  this computer's terminal does not run (a `bash` block on Windows, a `powershell` block on
  macOS or Linux).
- **Fix:** copy the command and run it in a terminal you choose, or ask MinniCode for the
  command as one line for your shell.

### "usage: /run [number]. The last reply has 1."
- **Cause:** `/run 3` named a command the reply does not have, or the word after `/run` was not
  a number. `/run` does not take a command of your own: that is `!<command>`.
- **Fix:** `/run` for the first command, `/run 2` for the second; the grey lines under the
  reply show which is which.

### "PowerShell was not found on this computer."
- **Cause:** `/run` on a PowerShell line starts PowerShell 7 (`pwsh` on PATH) or Windows
  PowerShell in the system folder, and found neither.
- **Fix:** install PowerShell, or ask MinniCode for the command as a Command Prompt line.

## 29. Plugins (`/plugins`, after 0.21.0)

MinniCode uses the plugins the person already installed in Claude Code, in place, after a yes to
each one's card (`/plugins`). A plugin's skills become skills; its MCP servers are offered through
the import cards, one yes each; its hooks and scripts are never run. Nothing in Claude Code's
folder is ever written.

### "Found 2 plugins you already use in Claude Code: /plugins"
- **Cause:** a session started and found plugins in Claude Code's `installed_plugins.json`
  that were not offered before. It is one line, never a question, and said once per plugin
  (MinniCode's home keeps `plugins_seen.json`); a plugin whose files change is offered again.
- **Fix:** nothing to fix. `/plugins` shows each one's card; `/plugins on <name>` uses one.

### "… changed since it was shown: look at it again (/plugins), then say yes to what it holds now."
- **Cause:** a file MinniCode would use (its plugin.json, a skill, a command, its MCP list)
  changed between the card being shown and the yes, often because Claude Code updated it. The
  yes is pinned to the exact files shown, so nothing was turned on.
- **Fix:** `/plugins` and say yes to the new card.

### A plugin's skills stopped working, or `/plugins` says "Off: a file changed since your yes"
- **Cause:** a file of the plugin changed after the yes (Claude Code updated it, or someone
  edited it). A changed plugin is off until the person looks again, so nothing changed is ever
  loaded without a question.
- **Fix:** `/plugins on <name>` shows the new card and asks again.

### "No plugin named …: /plugins lists the ones found." / "… names 2 plugins: use one's id"
- **Cause:** the name matches no plugin found, or two plugins (from different marketplaces)
  share it.
- **Fix:** copy the name or the id (`<plugin>@<marketplace>`) from `/plugins`.

### "… cannot be used: … could not be read: …"
- **Cause:** a file the plugin needs is larger than 1,000,000 bytes, is a link (never followed),
  or cannot be opened.
- **Fix:** reinstall or update the plugin in Claude Code, then `/plugins` again.

### "Claude Code's plugin list (…) could not be read" / "is in a form MinniCode does not read" / "… which is not a folder"
- **Cause:** Claude Code's `~/.claude/plugins/installed_plugins.json` is missing a part, is in a
  newer form, or names a folder that is gone. MinniCode finds nothing it cannot read.
- **Fix:** run Claude Code once (it rewrites the list), or reinstall the plugin there. Send a
  report (`/report`) if a current Claude Code's list is not read.

### A plugin's skill is not offered in `minnicode -p` or a role
- **Cause:** by design: plugins reach a session the person drives,
  nothing else in the terminal. A role never preloads a plugin's skill.
- **Fix:** copy the skill's text into your own `~/.minni_code/skills/<name>.md` if a role needs it.

### A plugin's skill says "its first 4,000 characters; the rest is in …"
- **Cause:** the plugin's skill is longer than 4,000 characters. MinniCode delivers its start
  and the file's path, and the model reads the rest with read_file when the task needs it.
  The person's own skills keep the 4,000 cap.
- **Fix:** nothing to fix.

### A plugin's MCP server is not in `/mcp`, or its card says why it cannot be imported
- **Cause:** a plugin's MCP servers are offered only once the plugin is on and unchanged, under
  Found in other tools ("a plugin you use"), each through the same import card and refusals as
  any other tool's server (an argument that looks like a key, an old SSE transport, and so on).
- **Fix:** `/plugins on <name>` first; then `/mcp import plugin:<server>` or Import on its card.

### "Nothing was added: … is not a git address (https, ssh) or a folder on this computer"
- **Cause:** `/plugins add` takes an `https://` or `ssh://` address, `git@host:owner/repo`, a
  folder on this computer, or `<plugin>@<list>`. Anything else (`http://`, `ext::`, a path that
  does not exist) is refused before git runs.
- **Fix:** give the repository's https address, or clone it yourself and give the folder.

### "Nothing was added: … holds no plugin (.claude-plugin/plugin.json, skills/ or commands/)"
- **Cause:** the repository or folder is not a plugin in Claude Code's layout. Nothing was kept:
  the clone is deleted.
- **Fix:** check the address; a repo holding several plugins is a list (`/plugins list add`).

### "Nothing was added: git clone failed: …"
- **Cause:** the person's own git could not fetch it (no network, a private repo without
  credentials, a wrong address), or the commit a list pins is not in the repository. MinniCode
  makes no call of its own: its git runs with no hooks, submodules or symlinks.
- **Fix:** check that `git clone <address>` works in a terminal, then try again.

### "You already added a plugin named …"
- **Cause:** a plugin by that name is already in MinniCode's home.
- **Fix:** `/plugins update <name>` fetches it again, or `/plugins remove <name>` first.

### "… was not added to MinniCode. A plugin from Claude Code is updated and removed in Claude Code"
- **Cause:** `/plugins update` and `/plugins remove` work only on a plugin added to MinniCode.
  MinniCode never writes, edits or deletes anything under Claude Code's folder.
- **Fix:** update or uninstall it in Claude Code; `/plugins off <name>` stops using it here.

### "… is not a folder MinniCode made; nothing was deleted"
- **Cause:** the plugin's folder in `<home>/plugins/` is a link or a junction, or points
  elsewhere. Remove deletes only a real folder directly in `<home>/plugins/`.
- **Fix:** delete it by hand if it is yours, then `/plugins remove <name>` again.

### `/plugins update` says "Its files changed, so it is off until you look at it again"
- **Cause:** the fetched plugin differs from what you said yes to. A changed plugin is off until
  you look again, as with any change.
- **Fix:** `/plugins on <name>` shows the new card and asks.

### `/plugins copy` says "… not copied: …"
- **Cause:** each agent goes through the library's own checks, and one is never written over yours:
  a name you already have, an unknown tool group, and so on. The terminal copies agents only, and a
  Claude Code agent's tools become tool groups (`Read` is read, `Bash` is shell), with any other
  tool and its `model` left out and said so.
- **Fix:** rename or delete your own agent first.

### "Say yes to … first (/plugins on …): only a plugin you use is copied."
- **Cause:** `/plugins copy` copies only from a plugin that is on and unchanged since the yes.
- **Fix:** `/plugins on <name>`, then `/plugins copy <name>`.

### `/plugins browse` says "No plugin lists on this computer"
- **Cause:** Claude Code has no lists on disk (`~/.claude/plugins/known_marketplaces.json`) and
  none was added to MinniCode.
- **Fix:** `/plugins list add <git address>` adds one: any repository with
  `.claude-plugin/marketplace.json`.

### A list's plugin says "cannot be installed: …"
- **Cause:** MinniCode installs a list's plugin from git (`github`, `url`, `git-subdir`) or from
  the list's own folder. It does not install from npm or pip, from a branch or tag (`ref`)
  without a pinned commit, or from a folder outside the list.
- **Fix:** install it in Claude Code, or add its repository directly with `/plugins add`.

### "No list was added: … holds no plugin list (.claude-plugin/marketplace.json)"
- **Cause:** the repository has no `.claude-plugin/marketplace.json`, or it lists no plugins.
  Nothing was kept.
- **Fix:** check the address; a single plugin is added with `/plugins add`.

### "No list named … was added to MinniCode. Claude Code's lists are removed in Claude Code."
- **Cause:** `/plugins list remove` deletes only a list added to MinniCode.
- **Fix:** remove Claude Code's lists in Claude Code (`/plugin marketplace remove` there).
