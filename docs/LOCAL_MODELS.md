# Running MinniCode on a model on your own computer

MinniCode can run on a model server on your own machine instead of NVIDIA or OpenRouter. No
key, no daily limit, it works offline, and your code never leaves the computer. This guide sets
one up with Ollama or LM Studio. Any other server with an OpenAI-compatible API (llama.cpp's
`llama-server`, vLLM) works the same way.

## The short way: let MinniCode set it up

Choose "Use a model on this computer" at first launch, or Local model in `/settings`.
With no model server on the computer, MinniCode offers each step and does it on your choice:

1. **Install Ollama.** On Windows MinniCode shows the command it will run,
   `winget install Ollama.Ollama`, and runs it after you choose "Yes, install it". Windows
   downloads Ollama from its publisher. On macOS and Linux, or on Windows without winget,
   MinniCode opens ollama.com/download; install it and choose "Look again".
2. **Start it.** An installed Ollama that is not running is started for you, out of sight, on
   `127.0.0.1` only.
3. **Download a model that fits.** MinniCode reads your video memory and offers
   qwen2.5-coder:14b (9 GB) with 12 GB or more, qwen2.5-coder:7b (4.7 GB) otherwise. The size
   is in the choice. Ollama does the download and MinniCode shows how far it is. A download
   that stops carries on where it was when you choose it again.
4. **Context.** MinniCode uses a copy of the model named `minnicode-<model>` with a 32k
   context (16k for the 14b model on a card under 16 GB: at 32k it needs about 15 GB, part
   of it ran on the processor, and a step took 8 to 25 seconds against 4 to 12 at 16k on a
   12 GB card). The copy shares the model's files, so it takes no extra disk space worth counting,
   and you never have to find the context setting. This happens for any Ollama model you pick
   in this menu, not only the one MinniCode downloaded.

MinniCode itself still talks only to `127.0.0.1` here: winget and Ollama do the downloading.
The rest of this page is the same setup by hand, and what to do with another server.

## What you need

- **A graphics card with enough memory, or patience.** A coding model that drives MinniCode
  well is 14B parameters or more. Rough guide, with 32k tokens of context:

  | model (Ollama name) | download | video memory, about |
  |---|---|---|
  | `qwen2.5-coder:14b` | 9 GB | 12 to 16 GB |
  | `devstral-small-2` (24B) | 15 GB | 20 to 24 GB |
  | `qwen3-coder:30b` | 19 GB | 24 GB or more |

  Without that much video memory a model still runs, partly on the processor, but each reply
  can take minutes. Models under about 14B choose tools and fill in their arguments badly.
  These are examples; any model listed under **Tools** on
  https://ollama.com/search?c=tools can work. Some (qwen2.5-coder) write a tool call as plain
  JSON text instead of a real call; MinniCode reads that as the call it is, and
  you still approve it as usual.
- **MinniCode 0.10.0 or later** (`minnicode update`).

## 1. Install a model server

**Ollama** (the simplest):

- Windows and macOS: download the app from https://ollama.com/download and run it.
- Linux: `curl -fsSL https://ollama.com/install.sh | sh`

Then download a model, for example:

```
ollama pull qwen3-coder:30b
```

**Do not pick a model tagged `cloud`** (its name ends in `-cloud` or `:cloud`). Ollama runs
those on its own servers, so your code would leave the computer even though MinniCode only
talks to Ollama on your machine.

**LM Studio**: download it from https://lmstudio.ai, find a coding model in its Discover tab
and download it. Then start its server: the Developer tab, Start Server, or `lms server start`.
It listens on port 1234.

## 2. Give the model enough context (do not skip)

MinniCode's instructions and tools alone are about 6,000 tokens, before your conversation.
Ollama gives a model only 4,096 tokens on a machine with under 24 GB of video memory, and drops
whatever does not fit **without an error**: the model then loses MinniCode's instructions.
Set 32,768 or more:

- **Windows:** quit Ollama from the taskbar. Open Settings, search for "environment
  variables", choose "Edit environment variables for your account", add
  `OLLAMA_CONTEXT_LENGTH` with the value `32768`, then start Ollama from the Start menu.
- **macOS:** `launchctl setenv OLLAMA_CONTEXT_LENGTH 32768`, then quit and reopen Ollama.
- **Linux:** `sudo systemctl edit ollama.service`, add these two lines, save, then
  `sudo systemctl daemon-reload` and `sudo systemctl restart ollama`:

  ```
  [Service]
  Environment="OLLAMA_CONTEXT_LENGTH=32768"
  ```

- **LM Studio:** set Context Length to 32768 when you load the model (the load settings), or
  `lms load <model> --context-length=32768`.

More context needs more video memory. If the model no longer fits on the card (in Ollama,
`ollama ps` shows a CPU/GPU split), use a smaller model rather than less context.

MinniCode checks this for you with Ollama: after the first reply it asks Ollama what context
the model really has, and below 16k it stops and says how to fix it.

## 3. Connect MinniCode

Start the server, then open a terminal in your project and run `minnicode`.

- **First launch:** choose **Use a model on this computer (Ollama, LM Studio)**.
- **Already set up with a key:** type `/settings`, then **Local model**.

MinniCode looks for a server on 11434 (Ollama), 1234 (LM Studio), 8080 (llama.cpp) and 8000
(vLLM), and lists the models it has. Pick one. If your server uses another port, choose
**My server listens on another port** and type it.

MinniCode switches to it at once. If you also have an NVIDIA, OpenRouter or
Anthropic key set up, it asks whether every session should start on the local model from now
on; `/settings`, **Start on**, changes that later. The status bar and `/status` show `local`.

- `/provider local` switches to it; `/provider openrouter` or `/provider nvidia` switches away
  for this session.
- `/models` lists what your local server has; `/model <name>` uses another of them.
- For scripts: `MINNI_LOCAL_PORT=11434 MINNI_LOCAL_MODEL=qwen3-coder:30b minnicode -p "..."`.

## Privacy

- MinniCode talks to your server only at `127.0.0.1`, this computer, never by name and never
  to another machine. No key is sent.
- **A local session never falls back to the cloud.** If the local model fails, MinniCode stops
  and says why. To let it move on to your NVIDIA or OpenRouter key instead, turn on
  `/settings`, Local model, **Use my cloud keys when it fails**. Then code can leave the
  computer when the local model fails.
- A session on NVIDIA or OpenRouter does use your local model as its last resort, so it keeps
  working when the network is down.
- These settings live only in your own MinniCode settings. A project's `.minnicode.json`
  cannot set them, so a repository you clone cannot redirect MinniCode.
- The Ollama `cloud` models above are the one way code can leave through a local server.

## When something goes wrong

| MinniCode says | Do this |
|---|---|
| Cannot reach your local model server at 127.0.0.1:PORT | Start the server (open the Ollama app, or `ollama serve`; in LM Studio, Start Server), then resend. |
| Your local model server at 127.0.0.1:PORT does not have MODEL | `ollama pull MODEL`, or pick a model it has in `/settings`, Local model. |
| Your local model server runs this model with N tokens of context | Section 2, then restart the server. |
| Your local model server read only N tokens of this request | Same: its context is too small. |
| Replies are very slow | The model does not fit in video memory: `ollama ps` shows a CPU share. Use a smaller model. |
| The model calls tools wrongly or goes in circles | Use a larger coding model, or `/provider openrouter` for that task. |

For anything else, `minnicode report` writes a file with your settings (including the local
port and model, never your code) to attach to a support request.
