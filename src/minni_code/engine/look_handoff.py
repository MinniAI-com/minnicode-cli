"""look for a model that cannot see pictures: the picture goes to a free vision model on the
session's own provider and key, and its description comes back as the tool's result.

Without it, a model with no vision (Nemotron 3 Ultra) drew a warning on the screen and a
"see-through" box whose alpha the surface ignored, and could check neither, because look
refused it. Everything built around looking only helped a model with vision.

Only the free vision model named here is asked, alone: no other model answers in its place, and
a failure or a spent limit is the tool's result in plain words. The picture leaves the computer
for the same provider the session already talks to, and the person is told on screen."""

from typing import Optional

from minni_code.core import toolresult
from minni_code.tools import look
from minni_code.tools.fs import ToolError

# provider -> (the free vision model's id there, its name on screen). Never a paid copy.
SEERS = {
    "nvidia": ("nvidia/nemotron-3.5-super-vl-120b-a12b", "Nemotron 3.5 Super VL"),
    "openrouter": ("nvidia/nemotron-3.5-super-vl:free", "Nemotron 3.5 Super VL"),
}
MAX_QUESTION_CHARS = 500
MAX_DESCRIPTION_TOKENS = 700
ASK = (
    "You are the eyes of a coding agent that cannot see pictures. It took this picture to check "
    "its work. Describe what the picture shows so it can judge that: what is on screen and "
    "where (top left, centre, bottom), every text exactly as written, the colours, and anything "
    "that overlaps, is cut off, is misplaced, is hard to read or looks broken. A text that is "
    "garbled, is not a real word, or has strokes of other letters through it is probably two "
    "texts drawn on top of each other: say that, and do not guess one reading for it. Say only "
    "what you see; where you cannot tell, say so. Under 250 words, plain text."
)
# In a live check, a frame with two HUD lines drawn on top of each other: asked
# nothing, the vision model read them as one text ("Page 1/3 6") and wrote "no visible
# overlaps"; told what the code draws there, it wrote "one garbled line where two texts overlap".
NO_QUESTION = (
    "You sent no question, and a general description misses text drawn over other text or in "
    "the wrong place. Compare each text it read with what your code draws; for anything that "
    "differs or matters, look again with question saying what the picture should show (the "
    "exact texts and where)."
)
CHECKED = "It answers your question first; a text it reads differently from your code is a sign."
ASKS_THIS = "The agent asks this about the picture; answer it first, from the picture only: "
# Notes for the person, printed by agent._execute_tool: each picture that left the computer.
_NOTES: list = []


def seer_for(cfg) -> Optional[tuple]:
    """(provider, model, name) of the vision model that describes pictures for this session, or
    None: only a session on NVIDIA or OpenRouter with that provider's key has one."""
    provider = getattr(cfg, "provider", None)
    if provider not in SEERS or not getattr(cfg, f"{provider}_api_key", ""):
        return None
    model, name = SEERS[provider]
    return provider, model, name


def take_notes() -> list:
    out = list(_NOTES)
    _NOTES.clear()
    return out


def _why(error: Exception) -> str:
    text = " ".join(str(error).split()) or type(error).__name__
    limited = "429" in text or "rate limit" in text.lower()
    if limited or getattr(error, "retry_after", None) is not None:
        return f"its request limit was reached (HTTP 429), and it was not asked again: {text}"
    return text


def _failed(name: str, why: str) -> str:
    return toolresult.Failure(
        f"Tool error: the picture was taken, but {name}, the vision model that describes "
        f"pictures for a model that cannot see them, gave no description: {why}. Nothing was "
        "looked at, so do not say how it looks: call look again later, or report that you "
        "could not check it."
    )


def described(cfg, client, args: dict) -> tuple[str, bool]:
    """Run look, send its picture to the session's vision model and return (result, failed):
    the description on success, the plain reason on a failure. Raises ToolError as look does."""
    provider, model, name = seer_for(cfg)
    args = dict(args)
    question = " ".join(str(args.pop("question", None) or "").split())[:MAX_QUESTION_CHARS]
    look.take_pending()  # nothing of an earlier look rides along
    result = look.look(cfg.root, **args)
    markers = look.take_pending()
    if not markers:
        return result, False  # no window yet, or one flat colour: nothing to describe
    ask = ASK + (f"\n{ASKS_THIS}{question}" if question else "")
    for marker in markers:
        _NOTES.append(f"{look.sent_note(marker).removesuffix(' to the model.')} to {name}.")
    try:
        body = client.turn(
            [{"role": "user", "content": ask + "\n" + "\n".join(markers)}],
            tools=None,
            provider=provider,
            model=model,
            max_tokens=MAX_DESCRIPTION_TOKENS,
            alone=True,
        )
    except ToolError:
        raise
    except Exception as e:  # the client's own error, a limit, no connection
        return _failed(name, _why(e)), True
    answered = body.get("model")
    if answered and answered != model:
        return _failed(name, f"another model answered in its place ({answered})"), True
    text = str((body.get("message") or {}).get("content") or "").strip()
    if not text:
        return _failed(name, "its reply was empty"), True
    what = result.split(";", 1)[0].rstrip(".")
    return (
        f"{what}. This model cannot see pictures, so {name} looked at it and wrote the "
        "description below. It is a description, not the picture, and it can be wrong about "
        f"small text and exact colours. {CHECKED if question else NO_QUESTION}"
        f"\n--- description by {name} ---\n{text}\n--- end of description ---"
    ), False
