# MinniCode: OnDemandMemory routing

Routing manifest. This README is never loaded into a prompt; `../loader.py` decides what loads,
using the same table (a test holds the two in step). Each file is delivered once per session,
appended to the tool result or user message that triggered it and fenced as
`=== MINNICODE MEMORY: <file> ===`. When two files trigger at once they arrive in this table's
order. A delivered file survives tool-result eviction and is delivered again if a compaction
drops it.

| file | tools | words | also |
|---|---|---|---|
| `editing.md` | edit_file, multi_edit, write_file, replace_lines | | |
| `git.md` | git_status, git_diff, git_commit, git_checkout_branch, git_push, pr_create | commit, branch, push, pull request | |
| `boundaries.md` | run_shell | .env, secret, secrets, settings | a refused tool call |
| `memory_writing.md` | save_memory, recall_memory | remember, memory, forget | |
| `research.md` | web_search, fetch_url | | |
| `running.md` | run_shell | open it, open when, launch, run it, start it, show me, app, server, game, looks, screen, window, hud, draws, drawn, black, blank, colour, color | background run_shell only |
| `minnicode.md` | minnicode_help, minnicode_state, minnicode_propose, customize, save_instruction | minnicode, minni, fleet, fleets, playbook, playbooks, safe room, auto mode, openrouter, api key, mcp, customize, customise, customization, customisation, standing instruction, standing instructions, your identity, your tone, your settings, your instructions, discipline profile, tools_off, about yourself, what can you do, change how you, from now on | |

Words match the user's message as whole words, ignoring case.

On the `claude` provider `editing.md` and `boundaries.md` are not delivered: they ride in the
system prompt from the start (`loader.PRELOADED_ON_CLAUDE`), where Claude caches them with the
rest of the opening instead of writing them into every session's conversation. `minnicode.md`
is not among them: few sessions ask about MinniCode itself, so it is delivered when one does.
