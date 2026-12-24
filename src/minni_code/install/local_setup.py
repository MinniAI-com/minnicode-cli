"""The local model, from nothing: for someone with no model server on the computer yet.

`onboarding.setup_local` finds a running server and lists its models; with nothing installed
it only says "start yours". This is the rest: get Ollama, start it, download a model that fits
the computer, give it a context MinniCode can work in.

What reaches the network, and who does it:
- Installing Ollama is Windows' own winget (`winget install Ollama.Ollama`), run only after a
  yes; elsewhere MinniCode opens ollama.com/download and the user installs it.
- The model is downloaded by Ollama. MinniCode asks it to at 127.0.0.1:11434 and reads the
  progress there. MinniCode itself still talks to nothing but 127.0.0.1 for a local model.

`Machine` is everything that touches the computer, so the flow in `onboarding.py` is tested
with a stand-in and no test installs, starts or downloads anything."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import time
from typing import Callable, Optional

import httpx

OLLAMA_PORT = 11434
OLLAMA_URL = f"http://127.0.0.1:{OLLAMA_PORT}"
DOWNLOAD_PAGE = "https://ollama.com/download"
WINGET_ID = "Ollama.Ollama"
WINGET_COMMAND = (
    "winget",
    "install",
    "--id",
    WINGET_ID,
    "--exact",
    "--silent",
    "--disable-interactivity",
    "--accept-source-agreements",
    "--accept-package-agreements",
)
WINGET_TIMEOUT_S = 30 * 60

# The model offered, by what the computer can hold: (Ollama name, download in GB).
BIG_MODEL = ("qwen2.5-coder:14b", 9.0)
SMALL_MODEL = ("qwen2.5-coder:7b", 4.7)
# The 14B model needs about 10 GiB of video memory with a 32k context; a 12 GiB card has it.
BIG_VRAM_MIB = 11_000
# A Mac shares one memory between the system and the model.
BIG_MAC_RAM_MIB = 24_000

# MinniCode's instructions alone are about 6k tokens, and Ollama gives a model 4k on most
# machines unless told otherwise, dropping what does not fit without an error. A copy of the
# model with its own context setting is right however the server was started.
CONTEXT_TOKENS = 32_768
# The 14B model with 32k needs about 15 GiB, more than a 12 GiB card holds: part of it then
# runs on the processor. Measured on an RTX 4070 Ti: 66% on the card and 8 to 25 s a step at
# 32k, 84% and 4 to 12 s at 16k, the same answers. 16k is also the least MinniCode works in
# (plan.LOCAL_MIN_CONTEXT).
TIGHT_CONTEXT_TOKENS = 16_384
ROOMY_VRAM_MIB = 15_000
COPY_PREFIX = "minnicode-"

START_WAIT_S = 20.0
PULL_READ_TIMEOUT_S = 120.0


def copy_name(model: str) -> str:
    """The name of MinniCode's copy of `model`, the one with the 32k context."""
    return model if model.startswith(COPY_PREFIX) else COPY_PREFIX + model


def context_for(model: str, vram_mib: Optional[int]) -> int:
    """The context MinniCode's copy of `model` gets on a card with this much memory."""
    tight = model == BIG_MODEL[0] and vram_mib is not None and vram_mib < ROOMY_VRAM_MIB
    return TIGHT_CONTEXT_TOKENS if tight else CONTEXT_TOKENS


def recommend(vram_mib: Optional[int], ram_mib: Optional[int], system: str) -> tuple:
    """(model, download GB, one line on why) for this computer."""
    if vram_mib is not None:
        gib = round(vram_mib / 1024)
        if vram_mib >= BIG_VRAM_MIB:
            return (*BIG_MODEL, f"your graphics card has {gib} GB of memory")
        return (*SMALL_MODEL, f"your graphics card has {gib} GB of memory")
    if system == "Darwin" and ram_mib is not None and ram_mib >= BIG_MAC_RAM_MIB:
        return (*BIG_MODEL, f"this Mac has {round(ram_mib / 1024)} GB of memory")
    if system == "Darwin":
        return (*SMALL_MODEL, "the smaller model fits this Mac's memory")
    return (*SMALL_MODEL, "no NVIDIA graphics card was found, so it will run, but slowly")


def _hidden() -> dict:
    """Popen arguments so nothing flashes on the screen."""
    if os.name != "nt":
        return {"start_new_session": True}
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    return {"creationflags": flags}


def this_machine() -> "Machine":
    """The computer MinniCode runs on. The tests replace this, so none of them looks for,
    starts or installs anything real (tests/conftest.py)."""
    return Machine()


class Machine:
    """This computer: where Ollama is, what it can hold, and the four things MinniCode does
    to it. Every method is best effort and says what happened; none raises."""

    system = platform.system()

    # -- looking ---------------------------------------------------------------------------

    def find_ollama(self) -> Optional[str]:
        found = shutil.which("ollama")
        if found:
            return found
        places = []
        if self.system == "Windows":
            base = os.environ.get("LOCALAPPDATA")
            if base:
                places.append(os.path.join(base, "Programs", "Ollama", "ollama.exe"))
        elif self.system == "Darwin":
            places.append("/Applications/Ollama.app/Contents/Resources/ollama")
            places.append("/opt/homebrew/bin/ollama")
        places.append("/usr/local/bin/ollama")
        return next((p for p in places if os.path.isfile(p)), None)

    def has_winget(self) -> bool:
        return self.system == "Windows" and shutil.which("winget") is not None

    def video_memory_mib(self) -> Optional[int]:
        """The largest NVIDIA card's memory, or None when there is no card to ask."""
        tool = shutil.which("nvidia-smi")
        if not tool:
            return None
        try:
            out = subprocess.run(
                [tool, "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                timeout=10,
                **_hidden(),
            ).stdout
            return max(int(line.strip()) for line in out.splitlines() if line.strip())
        except (OSError, ValueError, subprocess.SubprocessError):
            return None

    def memory_mib(self) -> Optional[int]:
        try:
            if self.system == "Windows":
                import ctypes

                class _Status(ctypes.Structure):
                    _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                        (name, ctypes.c_ulonglong)
                        for name in ("total", "free", "page", "pfree", "virt", "vfree", "ext")
                    ]

                status = _Status()
                status.length = ctypes.sizeof(_Status)
                if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                    return None
                return int(status.total // 2**20)
            return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") // 2**20)
        except (OSError, ValueError, AttributeError):
            return None

    def recommended(self) -> tuple:
        return recommend(self.video_memory_mib(), self.memory_mib(), self.system)

    def models(self) -> Optional[list]:
        """The models Ollama has, or None when it does not answer."""
        try:
            reply = httpx.get(f"{OLLAMA_URL}/api/tags", timeout=3.0)
            reply.raise_for_status()
            return [str(m.get("name") or "") for m in reply.json().get("models") or []]
        except (httpx.HTTPError, ValueError, AttributeError):
            return None

    # -- doing -----------------------------------------------------------------------------

    def install(self) -> tuple:
        """Run winget. (worked, what to tell the user)."""
        try:
            done = subprocess.run(
                list(WINGET_COMMAND),
                capture_output=True,
                text=True,
                errors="replace",
                timeout=WINGET_TIMEOUT_S,
                **_hidden(),
            )
        except subprocess.TimeoutExpired:
            return False, "winget did not finish in 30 minutes."
        except OSError as e:
            return False, f"winget could not start: {e}"
        if done.returncode == 0 or self.find_ollama():
            return True, "Ollama is installed."
        last = [line.strip() for line in (done.stdout or "").splitlines() if line.strip()]
        return False, f"winget ended with code {done.returncode}: {last[-1] if last else ''}"

    def start(self, path: str, sleep: Callable[[float], None] = time.sleep) -> bool:
        """Start `ollama serve` out of sight, on 127.0.0.1 only, and wait until it answers."""
        env = dict(os.environ)
        env["OLLAMA_HOST"] = f"127.0.0.1:{OLLAMA_PORT}"
        env.setdefault("OLLAMA_CONTEXT_LENGTH", str(CONTEXT_TOKENS))
        try:
            subprocess.Popen(
                [path, "serve"],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **_hidden(),
            )
        except OSError:
            return False
        waited = 0.0
        while waited < START_WAIT_S:
            if self.models() is not None:
                return True
            sleep(0.5)
            waited += 0.5
        return False

    def pull(self, model: str, say: Callable[[str], None]) -> tuple:
        """Have Ollama download `model`, saying how far it is every tenth. (worked, why not)."""
        said = -1
        try:
            timeout = httpx.Timeout(10.0, read=PULL_READ_TIMEOUT_S)
            with httpx.stream(
                "POST", f"{OLLAMA_URL}/api/pull", json={"model": model}, timeout=timeout
            ) as reply:
                if reply.status_code != 200:
                    return False, f"Ollama answered HTTP {reply.status_code}."
                for line in reply.iter_lines():
                    if not line.strip():
                        continue
                    step = json.loads(line)
                    if step.get("error"):
                        return False, str(step["error"])[:300]
                    total, have = step.get("total") or 0, step.get("completed") or 0
                    # The big file only: the small ones would each count to 100%.
                    if total > 100 * 2**20:
                        tenth = int(have * 10 // total)
                        if tenth > said:
                            said = tenth
                            say(f"{tenth * 10}% of {total / 1e9:.1f} GB")  # as the menu counts it
                    if step.get("status") == "success":
                        return True, ""
        except (httpx.HTTPError, ValueError) as e:
            return False, f"the download stopped: {type(e).__name__}"
        return False, "Ollama ended the download without saying it was done."

    def make_copy(self, model: str) -> Optional[str]:
        """MinniCode's copy of `model` with its own context (context_for: 32k, or 16k for the
        14B model on a card it does not fit). Its name, or None if Ollama said
        no (then the model itself is used and MinniCode's own context check still guards)."""
        name = copy_name(model)
        body = {
            "model": name,
            "from": model,
            "parameters": {"num_ctx": context_for(model, self.video_memory_mib())},
            "stream": False,
        }
        try:
            reply = httpx.post(f"{OLLAMA_URL}/api/create", json=body, timeout=120.0)
            return name if reply.status_code == 200 else None
        except httpx.HTTPError:
            return None
