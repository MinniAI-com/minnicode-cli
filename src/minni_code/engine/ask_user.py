"""ask_user: one multiple-choice question to the person instead of a guess.

The model asks only when the answer changes the work and cannot be read from the code or the
person's message. The question is the person's own menu, never an approval: no approval mode,
auto mode or saved rule answers it, and a proposal's scripted driver declines it.

- Terminal: the approval menu's guarded list (typing never answers it); "Other" asks one line.
- An app (Desktop, VS Code): an input_request of kind "choice", then "text" for Other.
- Esc stops the turn, as Esc at an approval does.
- A `-p` run has nobody to ask: the tool answers at once and the model decides.
- A fleet child's question goes to the developer through the fleet's relay; no answer (declined,
  or an unattended pipeline) tells the child to decide, so its task does not stop.
- At most MAX_PER_TURN questions a turn; the next is told to decide.
"""

from typing import Optional

from minni_code.core import toolresult

MAX_QUESTION = 300
MAX_OPTION = 80
MIN_OPTIONS, MAX_OPTIONS = 2, 4
MAX_PER_TURN = 2
TITLE = "MinniCode asks"
OTHER = "__other__"
OTHER_LABEL = "Other: type your own answer"
RECOMMENDED = " (recommended)"

NOBODY = (
    "Nobody to ask in a -p run: pick the reasonable option yourself, go on, and say in your "
    "reply which you picked and why."
)
TOO_MANY = (
    "You already asked {n} questions this turn. Decide this one yourself, go on, and say in "
    "your reply which you picked and why."
)
NO_ANSWER = (
    "No answer came. Decide yourself, go on, and say in your reply which option you picked and "
    "why."
)


def check(args: dict) -> tuple[Optional[str], list, Optional[int], bool]:
    """(problem or None, options, recommended index or None, allow_other)."""
    from minni_code.cli import ui

    question = ui.sanitize(str(args.get("question") or "")).strip()
    if not question:
        return "Give the question.", [], None, True
    if len(question) > MAX_QUESTION:
        return f"The question is over {MAX_QUESTION} characters: shorten it.", [], None, True
    raw = args.get("options")
    if not isinstance(raw, list):
        return "options is a list of 2 to 4 short answers.", [], None, True
    options = [ui.sanitize(str(o or "")).strip() for o in raw]
    if not MIN_OPTIONS <= len(options) <= MAX_OPTIONS:
        return f"Give {MIN_OPTIONS} to {MAX_OPTIONS} options, not {len(options)}.", [], None, True
    if any(not o for o in options):
        return "An option is empty.", [], None, True
    if any(len(o) > MAX_OPTION for o in options):
        return f"An option is over {MAX_OPTION} characters: shorten it.", [], None, True
    if len({o.lower() for o in options}) != len(options):
        return "Two options are the same.", [], None, True
    rec = _recommended(args.get("recommended"), options)
    if rec == -1:
        return f"recommended is an option's number, 1 to {len(options)}.", [], None, True
    other = args.get("allow_other", True)
    return None, options, rec, other is not False


def _recommended(value, options: list) -> Optional[int]:
    """The recommended option's index; None when none is given, -1 when it names none. Its
    number, the number as text, or the option's own words (a live Haiku run sent the words)."""
    from minni_code.cli import ui

    if value is None or value == "":
        return None
    if isinstance(value, str):
        said = ui.sanitize(value).strip()
        if said.isdigit():
            value = int(said)
        else:
            same = [i for i, o in enumerate(options) if o.lower() == said.lower()]
            return same[0] if same else -1
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= len(options):
        return -1
    return value - 1


def rows(options: list, rec: Optional[int], allow_other: bool) -> list:
    """[(value, label)]: the options in order, the recommended one marked, Other last."""
    out = [(str(i), o + (RECOMMENDED if i == rec else "")) for i, o in enumerate(options)]
    if allow_other:
        out.append((OTHER, OTHER_LABEL))
    return out


def _ask_terminal(console, reader, question, shown, default):
    """The approval menu's own list under the question; None on Esc."""
    from rich.text import Text

    from minni_code import safety
    from minni_code.core import interrupt

    # The menu draws its header as terminal text, as an approval's box (safety._ansi).
    header = safety._ansi(console, Text.assemble((f"{TITLE}: ", "bold"), question))
    with interrupt.paused():
        try:
            return reader.choose(shown, default, None, header=header, guard=True)
        except (EOFError, KeyboardInterrupt):
            return None


def _ask_other_terminal(console) -> Optional[str]:
    from minni_code.cli import settings

    return settings.plain_text(console)("Other", "Your answer, one line (Esc goes back):", "")


def ask(console, question: str, shown: list, default: str) -> tuple[Optional[str], str]:
    """(value or None for no answer, the person's own words for Other). Picks the driver: the
    app's card, the terminal's guarded menu, or the plain numbered list in a pipe or a test."""
    from minni_code.cli import settings
    from minni_code.cli.input import active_reader

    reader = active_reader()
    if getattr(reader, "remote", False) is True:
        choose, ask_text = reader.drivers()
        picked = choose(TITLE, question, shown, default)
        if picked == OTHER:
            words = ask_text(TITLE, "Your answer, one line:", "")
            return (OTHER, words) if words and words.strip() else (None, "")
        return picked, ""
    if reader is not None and getattr(reader, "can_choose", lambda: False)():
        picked = _ask_terminal(console, reader, question, shown, default)
    else:
        picked = settings.plain_choose(console)(TITLE, question, shown, default)
    if picked == OTHER:
        words = _ask_other_terminal(console)
        return (OTHER, words) if words and words.strip() else (None, "")
    return picked, ""


def run(console, auto, args: dict, one_shot: bool, in_child: bool) -> str:
    """The tool. Raises safety.SessionQuit when the person presses Esc (outside a fleet child)."""
    from minni_code import safety
    from minni_code.cli import ui

    args = args if isinstance(args, dict) else {}
    problem, options, rec, allow_other = check(args)
    if problem:
        return toolresult.Failure(f"Error: {problem}")
    if one_shot:
        return NOBODY
    asked = getattr(auto, "questions_asked", 0)
    if asked >= MAX_PER_TURN:
        return TOO_MANY.format(n=asked)
    auto.questions_asked = asked + 1
    question = ui.sanitize(str(args.get("question"))).strip()
    shown = rows(options, rec, allow_other)
    default = str(rec if rec is not None else 0)
    value, words = ask(console, question, shown, default)
    if value is None:
        if in_child:
            return NO_ANSWER
        ui.print_tool_call(console, "ask_user", args)
        safety._stopped(console)
        raise safety.SessionQuit()
    if value == OTHER:
        said = ui.sanitize(words).strip()
        console.print(f"[dim]  You answered: {ui.clean(said)}[/dim]")
        return f'The person answered in their own words: "{said}"'
    chosen = options[int(value)]
    console.print(f"[dim]  You chose: {ui.clean(chosen)}[/dim]")
    return f'The person chose: "{chosen}"'
