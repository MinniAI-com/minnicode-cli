"""Detect repetition-collapse output from free models (ported from LLMService
app/brain/quality.py). A free model can return HTTP 200 with a reply stuck in a loop
("ellsells..." forever), burning the whole max_tokens before anything notices; the
fallback loop treats it like a connection error and tries the next model."""

# How far back a check looks, and how long an exactly repeating tail must be to count.
_WINDOW = 400
_MIN_SPAN = 240
# The longest repeating unit considered: a whole looping line or sentence.
_MAX_PERIOD = 120
# A unit of one character ("-----", "=====") is a divider or padding, not a loop, unless it
# fills the whole window.
_SINGLE_CHAR_SPAN = _WINDOW


def _periodic_span(window: str, period: int) -> int:
    """How many characters at the end of window repeat exactly with this period: the length
    of the tail that is the same unit over and over."""
    n = len(window)
    run = 0
    while run < n - period and window[n - 1 - run] == window[n - 1 - run - period]:
        run += 1
    return run + period


def looks_collapsed(text: str) -> bool:
    """True if the tail of text is one unit repeated exactly, over and over, for at least
    _MIN_SPAN characters. That is what a collapse looks like ("ellsellsells...", the same
    sentence line after line), and what normal output, code included, almost never does.

    Asking instead whether one short n-gram, counted with overlaps, covers half of the last
    400 characters fails on ordinary code. Indentation, divider comments (# -----), lists of
    strings and Unicode escapes all do that: a 45-line calculator tripped it 640 characters
    into its write_file call, and MinniCode threw every reply that wrote a file away as
    "provider busy" and asked again, up to 30 times."""
    if not text:
        return False
    window = text[-_WINDOW:]
    for period in range(1, min(_MAX_PERIOD, len(window) // 2) + 1):
        span = _periodic_span(window, period)
        if span < _MIN_SPAN:
            continue
        unit = window[-period:]
        if len(set(unit)) == 1 and span < _SINGLE_CHAR_SPAN:
            continue
        if unit.strip():  # a run of spaces or blank lines is padding, not a loop
            return True
    return False


LOOPED = "it repeated the same text over and over"

# What a call's arguments may repeat before it is a loop. They hold a file's content, and a tile
# map of zeros, equal rows of a table or an SVG grid is a good file. A model that really loops in
# there ends here, or at the reply's own limit.
LOOP_IN_A_CALL = 20_000


class CallWatch:
    """Watches the arguments of one call as they arrive: True once their end has been one unit over
    and over for LOOP_IN_A_CALL characters."""

    def __init__(self, every: int):
        self.every = every
        self.since = 0
        self.looping = 0

    def loops(self, arguments: str, new: int) -> bool:
        self.since += new
        if self.since < self.every:
            return False
        seen = min(self.since, _WINDOW)  # a large piece is judged by its end alone
        self.looping = self.looping + seen if looks_collapsed(arguments) else 0
        self.since = 0
        return self.looping >= LOOP_IN_A_CALL


class ContentQualityError(Exception):
    """A reply that looks like a repetition collapse. Status-less, so the fallback
    loop treats it as transient and moves to the next model."""
