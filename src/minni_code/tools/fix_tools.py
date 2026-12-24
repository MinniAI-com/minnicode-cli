"""minnicode_propose: MinniCode's helper proposes a fix, and only the user's click applies it.

The tool changes nothing. It checks a proposal by the rules the change meets when it is applied
and shows it with the exact change. In an app that is a `helper_proposal` card whose Apply
sends the message the user's own button sends: settings_set for a row of `setting_rows`. In the
terminal the card is printed and a typed y calls `apply_setting`, the function settings_set
reaches. No approval mode, saved rule or flag answers it, and a run nobody watches proposes
nothing. It needs the user's "Fix things for me" permission (helper_fixes in their own config),
asked once a session as "Read my errors" is. A front end may propose kinds of its own
(extensions.helper_kinds): it checks those itself (extensions.propose) and hands back a
`Proposal`, which this module shows, applies and reports like any other.

In an app every message the user sends (a slash command too) ends the proposals still waiting
(`expire`), as the app marks their cards, and the outcome reaches the model with the next
message that goes to it (`take_report`): each proposal's id, kind and outcome, never the
proposed value. /clear drops the proposals and that report with the conversation (`drop`).
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Optional

from minni_code import extensions
from minni_code.core import config as config_module

SETTING = "helper_fixes"
# The rows the helper may propose, and nothing else: each is the user's preference about how
# MinniCode works, not a key, a sign-in, a safety switch or a permission. Settings rows left out
# on purpose: nvidia_key, openrouter_key, claude, local (keys, sign-in, installing a server),
# save_sessions (what is kept on disk), test_command and allowed (commands that then run
# without asking), auto_mode (approvals), helper_reads_errors, helper_fixes and
# helper_sends_reports (the helper's own permissions), reports (sending to and deleting at
# minniai.com). tests/tools/test_fix_tools.py holds this list against settings.HANDLERS.
SETTING_ROWS = ("start", "model", "compact", "reminder")
ROW_LABELS = {
    "start": "Start on",
    "model": "Model",
    "compact": "Compact at",
    "reminder": "Reminders",
}
MAX_WHY = 600
MAX_CHANGE = 9_000  # characters of the change as JSON: a goal and one brief fit
MAX_PENDING = 5
MAX_MODEL = 200
MAX_COMPACT = 2_000_000
MAX_REMINDER = 1_000

ASK = "Let MinniCode's helper propose fixes?"
ASK_WHY = (
    "It shows each fix as a card with exactly what would change, and nothing changes until you "
    "apply it: {what}. /settings, Fix things for me, changes it."
)
SAVED = "(saved: MinniCode's helper may propose fixes; /settings, Fix things for me, changes it)"
NOT_NOW = "(not now: asked again in a later session; /settings, Fix things for me, turns it on)"
NOT_ALLOWED = (
    "Tool error: the user has not let MinniCode's helper propose fixes (Fix things for me is "
    "off), so nothing was proposed and nothing changed. Say what to change and where instead; "
    "they can turn it on in /settings, Fix things for me."
)
SECRET = (
    "Tool error: a proposal cannot carry text that looks like a key, a password or a token. "
    "Nothing was proposed."
)
HIDDEN = (
    "Tool error: a proposal cannot carry hidden characters (control, zero-width or "
    "text-direction characters; line breaks and tabs are fine), since the card could not show "
    "them. Nothing was proposed."
)
MAX_REASON = 300
MIN_TAKEN_OUT = 4
NOT_PROPOSED = (
    "That change is not one MinniCode's helper proposed in this session, or it was answered "
    "already, so nothing changed."
)
NEEDS_WHY = "Tool error: say why, in a sentence or two, in why. Nothing was proposed."
OUTSIDE = (
    "The helper suggested this after the chat read text from outside (a web page, a tool's "
    "answer or MinniCode's records). Check it closely before you apply it."
)
ROW_REFUSED = (
    "Tool error: the helper cannot propose a change to {row}. It may propose only these "
    "settings: {rows}. Keys, sign-in, the Claude plan, the local model, saving sessions, "
    "the test command, allowed commands, auto mode and the helper's own permissions are the "
    "user's alone: tell them where to change it (/settings)."
)
# Control characters but the line break, zero-width characters, and the line, paragraph and
# text-direction characters.
_HIDDEN = re.compile(
    "[\\x00-\\x09\\x0b-\\x1f\\x7f-\\x9f"
    + "".join(
        f"{chr(a)}-{chr(b)}" for a, b in ((0x200B, 0x200F), (0x2028, 0x202E), (0x2066, 0x2069))
    )
    + "]"
)


@dataclass
class Proposal:
    """One proposed change: here a setting's. An extension's kinds override what differs."""

    id: str
    change: dict  # protocol "HelperChange": the message's type as `kind`, then its fields
    summary: str
    details: list
    why: str = ""
    warning: Optional[str] = None
    row: str = ""
    outcome: str = ""  # "", "applying", "applied", "refused", "not_applied"
    said: str = ""

    # The change's fields that hold MinniCode's own names (a row, ids checked against a plan), not
    # the model's words.
    own_fields = ("kind", "row")

    def called(self) -> str:
        """What the report calls it; the model's words never go in it."""
        return f"a setting, {ROW_LABELS[self.row]}" if self.row else "a setting"

    def message(self) -> dict:
        """The engine message Apply sends, as the user's own button sends it. A setting names
        the card."""
        body = {k: v for k, v in self.change.items() if k != "kind"}
        return {"type": self.change["kind"], **body, "id": self.id}

    def late_outcome(self) -> tuple:
        """(outcome, what to say) when its Apply went past this session, so only the result
        tells; ("", "") when it did not."""
        return "", ""

    def record(self, outcome: str, said: str = "") -> None:
        """The proposal and its end in the local event log, by name and outcome only."""
        from minni_code.core import eventlog

        kind = self.change["kind"]
        eventlog.record(
            "helper_fix",
            f"{kind} {self.row or ''} {outcome}".replace("  ", " "),
            message_type=kind,
            row=self.row or None,
            outcome=outcome,
        )

    def event(self) -> dict:
        return {
            "id": self.id,
            "summary": self.summary,
            "details": list(self.details),
            "change": self.change,
            "why": self.why,
            "warning": self.warning,
        }


_LOCK = threading.Lock()
_PENDING: dict = {}  # id -> Proposal, in an app until the user's next message
_COUNT = [0]


def reset() -> None:
    """Forget every proposal (tests; a new engine process starts empty anyway)."""
    with _LOCK:
        _PENDING.clear()
        _COUNT[0] = 0


# --- the permission ---------------------------------------------------------------------


def fixes_allowed() -> bool:
    """Read from the user's own config each time, as Read my errors is."""
    return config_module._read_json(config_module.USER_CONFIG_PATH).get(SETTING) is True


def set_fixes_allowed(value: bool) -> None:
    config_module._merge_user_config(config_module.USER_CONFIG_PATH, {SETTING: bool(value)})


def _ask(console) -> str:
    from minni_code.tools import help_tools

    more = extensions.current().helper_fixes()
    what = "a few settings" + (f", {more}" if more else "")
    return help_tools.ask_choice(console, ASK, ASK_WHY.format(what=what))


def may_propose(console, cfg, auto) -> bool:
    """Whether "Fix things for me" is on, asking once in this session when it is not. A run
    nobody watches (`-p`) could never apply a proposal: it proposes nothing and never asks."""
    if getattr(auto, "non_interactive", False) or getattr(auto, "one_shot", False):
        return False
    if fixes_allowed():
        return True
    if getattr(cfg, "_fixes_asked", False):
        return False
    cfg._fixes_asked = True
    if _ask(console) == "yes":
        set_fixes_allowed(True)
        console.print(f"[dim]{SAVED}[/dim]")
        return True
    console.print(f"[dim]{NOT_NOW}[/dim]")
    return False


# --- text -------------------------------------------------------------------------------


def _unhidden(text) -> str:
    """No control (but the line break), zero-width or text-direction character; a tab a space."""
    return _HIDDEN.sub("", str(text or "").replace("\r\n", "\n").replace("\t", " "))


def _plain(text, cap: int) -> str:
    """Model text shown on a card: no control, zero-width or text-direction character, at most
    two line breaks in a row, redacted, capped."""
    from minni_code.safety import redact as redaction

    text = re.sub(r"\n{3,}", "\n\n", _unhidden(text)).strip()
    text = redaction.redact(text)
    return text if len(text) <= cap else text[: cap - 3].rstrip() + "..."


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def _secret_in(change: dict) -> bool:
    from minni_code.safety import redact as redaction

    return any(redaction.redact(s) != s for s in _strings(change))


def _hidden_in(change: dict) -> bool:
    return any(_HIDDEN.search(s.replace("\t", "")) for s in _strings(change))


def _words_of(value, own: tuple):
    """The model's words in a change: every string but MinniCode's own names (own_fields)."""
    if isinstance(value, dict):
        for k, v in value.items():
            if k not in own:
                yield from _words_of(v, own)
    elif isinstance(value, list):
        for v in value:
            yield from _words_of(v, own)
    elif isinstance(value, str) and value.strip():
        yield value.strip()


def _unknown(given, allowed, where: str) -> str:
    extra = sorted(str(k) for k in given if k not in allowed)
    if not extra:
        return ""
    return (
        f"Tool error: {where} has no {', '.join(extra)}; it may hold {', '.join(allowed)}. "
        "Nothing was proposed."
    )


# --- settings ---------------------------------------------------------------------------


def _plugged_rows() -> dict:
    """{key: the extension's own row}, for the ones the helper may propose a change to."""
    return {r.key: r for r in extensions.current().settings_rows() if r.check and r.current}


def setting_rows() -> tuple:
    """The rows the helper may propose a change to here."""
    return (*SETTING_ROWS, *_plugged_rows())


def _row_label(row: str) -> str:
    return ROW_LABELS.get(row) or _plugged_rows()[row].label


def _row_refused(row: str) -> str:
    return ROW_REFUSED.format(row=row, rows=", ".join(_row_label(r) for r in setting_rows()))


def _current(cfg, row: str) -> str:
    if row == "start":
        return config_module.route_of(cfg)[0]
    if row == "model":
        return str(cfg.model or "")
    if row == "compact":
        return str(int(cfg.compact_at_tokens))
    if row == "reminder":
        return str(int(cfg.reminder_every))
    return _plugged_rows()[row].current(cfg)


def _shown(row: str, value: str) -> str:
    if row == "model":
        return value or "the provider's default"
    if row == "compact":
        return f"{int(value):,} tokens"
    if row == "reminder":
        return f"every {value} tool turns" if value != "0" else "off"
    return "automatic" if value == "auto" else value


def setting_value(cfg, row: str, value) -> tuple:
    """(the value as the row's handler takes it, problem). The same check when it is proposed
    and when it is applied."""
    from minni_code.custom.agent_check import CONTROL

    text = "" if value is None else str(value).strip()
    if row in _plugged_rows():
        return _plugged_rows()[row].check(text)
    label = ROW_LABELS[row]
    if row in ("compact", "reminder"):
        digits = text.replace(",", "").replace("_", "")
        if not digits.isdigit():
            return "", f"{label} takes a whole number."
        number = int(digits)
        low, high = (config_module.MIN_COMPACT_TOKENS, MAX_COMPACT)
        if row == "reminder":
            low, high = 0, MAX_REMINDER
        if not low <= number <= high:
            return "", f"{label} takes a number from {low:,} to {high:,}."
        return str(number), ""
    if row == "start":
        ready = config_module.available_of(cfg)
        if text not in ready:
            said = ", ".join(ready) or "none"
            return "", f"That provider is not set up here (set up: {said})."
        return text, ""
    if len(text) > MAX_MODEL or CONTROL.search(text):
        return "", f"{label} is one line of at most {MAX_MODEL} characters."
    return text, ""


class _Scripted:
    """The row's own /settings handler, driven with the proposed value as a person would pick
    it: a choice only among the options it offers, never a secret."""

    def __init__(self, value: str):
        self.value = value
        self.refused = ""

    def choose(self, title, text, options, default=None, *args, **kwargs):
        from minni_code.cli import model_search

        if title == model_search.PAID_TITLE:
            # Only the person's own yes switches to a paid model.
            self.refused = "A paid model needs your own yes: pick it in /settings > Model."
            return "no"
        values = [v for v, _ in options]
        for v in values:
            # The Model list's values are "provider id"; a proposal names the id.
            if str(v) == self.value or str(v).partition(" ")[2] == self.value:
                return v
        if "custom" in values:
            return "custom"
        self.refused = f"That value is not one of the choices {title} offers here."
        return None

    def ask_text(self, title, text, default="", secret=False):
        if secret:
            self.refused = "The helper never types into a secret field."
            return None
        return self.value


def apply_setting(state, row: str, value) -> tuple:
    """(applied, what to say). The function settings_set reaches, and the terminal's y: the
    row's /settings handler, so it is checked, applied to this session and saved exactly as
    the user's own change. Only `setting_rows`."""
    from minni_code.cli import settings

    if row not in setting_rows():
        return False, _row_refused(row).removeprefix("Tool error: ")
    value, problem = setting_value(state.cfg, row, value)
    if problem:
        return False, problem
    driver = _Scripted(value)
    try:
        settings._handler(row)(state, driver.choose, driver.ask_text)
    except Exception as e:  # noqa: BLE001 - a failed apply is the card's answer, not a crash
        return False, f"MinniCode could not change {_row_label(row)}: {type(e).__name__}."
    now = state.cfg.start_provider if row == "start" else _current(state.cfg, row)
    if now == value:
        return True, f"{_row_label(row)} is now {_shown(row, value)}."
    return False, driver.refused or f"{_row_label(row)} did not change."


def _build_setting(cfg, change: dict):
    found = _unknown(change, ("row", "value"), "a setting's change")
    if found:
        return found
    row = str(change.get("row") or "").strip()
    if row not in setting_rows():
        return _row_refused(row or "that setting")
    value, problem = setting_value(cfg, row, change.get("value"))
    if problem:
        return f"Tool error: {problem} Nothing was proposed."
    now = _current(cfg, row)
    if value == now:
        return f"Tool error: {_row_label(row)} is already {_shown(row, value)}."
    label = _row_label(row)
    where = {"model": "for this session"}.get(row, "saved for every session")
    return Proposal(
        id="",
        change={"kind": "settings_set", "row": row, "value": value},
        summary=f"Set {label} to {_shown(row, value)}",
        details=[
            f"Setting: {label} (/settings), {where}",
            f"Now: {_shown(row, now)}",
            f"New: {_shown(row, value)}",
        ],
        row=row,
    )


# --- the tool ---------------------------------------------------------------------------


def unavailable(root: str, kind: str = "", change=None, why: str = "") -> str:
    """The executor entry: the real one needs the session (agent._execute_tool)."""
    return "minnicode_propose is not available here"


def _build(cfg, kind: str, change: dict):
    """The proposal, checked, or the text that refuses it."""
    if kind == "setting":
        return _build_setting(cfg, change)
    return extensions.current().propose(cfg, kind, change)


def _clean_card(proposal: Proposal) -> None:
    """The card's summary and lines as plain text, as its why: names from a plan or a fleet's
    record reach them too, and the change itself was refused with a hidden character."""
    proposal.summary = _unhidden(proposal.summary)
    proposal.details = [_unhidden(line) for line in proposal.details]


def _change_of(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    return value if isinstance(value, dict) else None


def minnicode_propose(console, cfg, auto, args, client=None) -> str:
    """Check one proposal and show it; in the terminal, apply it on a typed y."""
    from minni_code.cli import ui
    from minni_code.cli.input import active_reader

    kind = str(args.get("kind") or "").strip().lower()
    kinds = ("setting", *extensions.current().helper_kinds())
    if kind not in kinds:
        return (
            f"Tool error: kind must be one of {', '.join(kinds)}; MinniCode's helper proposes "
            "nothing else. Say what to change and where instead."
        )
    change = _change_of(args.get("change"))
    if change is None:
        return "Tool error: change must be an object with the fields for this kind."
    if len(json.dumps(change, ensure_ascii=False)) > MAX_CHANGE:
        return f"Tool error: a proposal is at most {MAX_CHANGE:,} characters. Propose less."
    if _secret_in(change):
        return SECRET
    if _hidden_in(change):
        return HIDDEN
    why = _plain(args.get("why"), MAX_WHY)
    if not why:
        return NEEDS_WHY
    built = _build(cfg, kind, change)
    if isinstance(built, str):
        return built
    if not may_propose(console, cfg, auto):
        return NOT_ALLOWED
    _clean_card(built)
    built.why = why
    if getattr(auto, "read_outside", False):
        built.warning = f"{built.warning} {OUTSIDE}" if built.warning else OUTSIDE
    remote = getattr(active_reader(), "remote", False) is True
    with _LOCK:
        waiting = sum(1 for p in _PENDING.values() if not p.outcome)
        if remote and waiting >= MAX_PENDING:
            return (
                f"Tool error: {waiting} proposals are waiting for the user's answer. Wait for "
                "their next message before proposing more."
            )
        _COUNT[0] += 1
        built.id = f"p{_COUNT[0]}"
        if remote:
            _PENDING[built.id] = built
    built.record("proposed")
    ui.print_proposal(console, built.event())
    if remote:
        return (
            f"Proposed to the user as a card ({built.id}): {built.summary}. Nothing has changed: "
            "it changes only if they press Apply, and you will be told at their next message "
            "whether it was applied. Do not say it is done."
        )
    return _apply_in_terminal(console, cfg, auto, client, built)


def _apply_in_terminal(console, cfg, auto, client, proposal: Proposal) -> str:
    from minni_code.tools import help_tools

    picked = help_tools.ask_choice(
        console,
        "Apply this change?",
        "Nothing changes unless you apply it.",
        yes_label="Apply",
        no_label="Dismiss",
    )
    if picked != "yes":
        proposal.record("not_applied")
        console.print("[dim](not applied: nothing changed)[/dim]")
        return "The user did not apply it, so nothing changed. Do not propose it again."
    state = SimpleNamespace(
        cfg=cfg,
        console=console,
        client=client,
        auto=auto,
        save_sessions=getattr(cfg, "save_sessions", True),
    )
    ok, said = apply_setting(state, proposal.change["row"], proposal.change["value"])
    proposal.record("applied" if ok else "refused", said)
    if not ok:
        return f"The user pressed Apply, but MinniCode refused it: {said} Nothing changed."
    cfg._helper_env_stale = True  # the ENVIRONMENT turn is refreshed when this turn ends
    return f"The user applied it: {said}"


# --- an app's Apply, and the outcome for the model ---------------------------------------


def claim(msg: dict) -> Optional[Proposal]:
    """The waiting proposal this app message applies, exactly as proposed, now being applied;
    None when it is not one (the user's own button sends the same messages)."""
    with _LOCK:
        for proposal in _PENDING.values():
            if not proposal.outcome and proposal.message() == msg:
                proposal.outcome = "applying"
                return proposal
    return None


def settle(proposal: Proposal, ok: bool, said: str) -> dict:
    """Record how an Apply ended; the `helper_result` event's fields."""
    with _LOCK:
        proposal.outcome = "applied" if ok else "refused"
        proposal.said = str(said or "")
    proposal.record(proposal.outcome, said)
    return {"id": proposal.id, "outcome": proposal.outcome, "text": proposal.said}


def refuse_apply(msg: dict, said: str) -> dict:
    """The `helper_result` for a settings_set MinniCode did not apply, for the card it names:
    the waiting proposal it shows exactly is answered, refused with `said`; anything else
    (answered already, ended by a later message, another change) is NOT_PROPOSED."""
    proposal = claim(msg)
    if proposal is not None:
        return settle(proposal, False, said)
    return {"id": str(msg.get("id") or ""), "outcome": "refused", "text": NOT_PROPOSED}


def expire() -> None:
    """The user sent a message (any message: the app marks the open cards then): the proposals
    still waiting can no longer be applied, and are recorded as not applied."""
    with _LOCK:
        waiting = [p for p in _PENDING.values() if not p.outcome]
        for p in waiting:
            p.outcome = "not_applied"
    for p in waiting:
        outcome, said = p.late_outcome()
        if outcome:
            with _LOCK:
                p.outcome, p.said = outcome, said
        p.record(p.outcome, p.said)


def drop() -> None:
    """/clear: the proposals and their report go with the conversation."""
    with _LOCK:
        _PENDING.clear()


def _reason(proposal: Proposal) -> str:
    """MinniCode's reason for a refusal, one line and capped, with every value the proposal
    carried taken out: the report goes inside the user's message. A value of a few characters
    (a number) is left, as it cannot say anything and would garble the reason's own numbers."""
    from minni_code.safety import redact as redaction

    said = proposal.said
    for words in sorted(
        set(_words_of(proposal.change, proposal.own_fields)), key=len, reverse=True
    ):
        if len(words) >= MIN_TAKEN_OUT:
            said = said.replace(words, "(the proposed value)")
    return redaction.clean(said, MAX_REASON).rstrip(".") or "no reason given"


def take_report() -> tuple:
    """(text for the user's next message, the proposals it covers), and forget them. Empty
    when nothing was proposed since the last message. Each line is the proposal's id, its
    kind, the row for a setting and the outcome: never the proposed value or the model's
    words, which the model could have written as an instruction."""
    with _LOCK:
        taken = list(_PENDING.values())
        _PENDING.clear()
    if not taken:
        return "", []
    lines = ["MinniCode's note on your proposals, from the app (the user's answers):"]
    for p in taken:
        if p.outcome == "applied":
            line = "applied by the user"
        elif p.outcome == "refused":
            line = f"refused by MinniCode when the user pressed Apply: {_reason(p)}"
        elif p.outcome == "applying":
            line = "the user pressed Apply; MinniCode was still applying it"
        else:
            line = "not applied (the user dismissed it or did not press Apply)"
        lines.append(f"- {p.id} ({p.called()}): {line}.")
    return "\n".join(lines), taken


def put_back(taken: list) -> None:
    """A turn that never reached the model: its report waits for the next message."""
    with _LOCK:
        for p in taken:
            _PENDING.setdefault(p.id, p)
