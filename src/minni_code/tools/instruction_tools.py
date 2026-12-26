"""save_instruction: the model files a standing instruction the user asked for (customization
step 2, custom/instructions.py). It always asks, auto mode included (safety.auto_mode_asks), and
is never a fleet child's (safety/child_rules.REFUSED_TOOLS)."""

from minni_code.tools.fs import ToolError

_SESSION = {"cfg": None}


def bind(cfg) -> None:
    """The session's config: the project level needs its notes folder, which `root` alone does
    not name."""
    _SESSION["cfg"] = cfg


def _cfg(root: str):
    cfg = _SESSION["cfg"]
    if cfg is None or getattr(cfg, "root", None) != root:
        cfg = type("Cfg", (), {"root": root, "memory_root": ""})()
    return cfg


def _words(words) -> tuple:
    if isinstance(words, str):
        words = words.split(",")
    return tuple(str(w).strip() for w in (words or ()) if str(w).strip())


def _checks(never_run="", never_edit="", require="", require_tests=False) -> tuple:
    pairs = (
        ("forbid_command", never_run),
        ("forbid_edit", never_edit),
        ("require_command", require),
    )
    found = tuple((kind, str(value).strip()) for kind, value in pairs if str(value or "").strip())
    # Only Make this a rule's Suggest a rule passes it (in Desktop); /instructions add
    # has --require-tests.
    return found + ((("require_tests", "run_tests"),) if require_tests is True else ())


def save_instruction(
    root: str,
    text: str,
    scope: str = "user",
    load: str = "always",
    words=None,
    why: str = "",
    never_run: str = "",
    never_edit: str = "",
    require: str = "",
    require_tests: bool = False,
) -> str:
    from minni_code.custom import instructions

    checks = _checks(never_run, never_edit, require, require_tests)
    try:
        saved = instructions.save(
            _cfg(root), text, scope, load, _words(words), why=why, checks=checks
        )
    except ValueError as e:
        raise ToolError(f"Not saved: {e}.") from None
    from minni_code.custom import changes

    changes.created(saved.path, f"instruction {saved.name}")
    changes.settle()
    if checks:
        changes.mark_narrowing()
    where = "every project" if scope == "user" else "this project"
    when = "every turn" if load == "always" else f"when a message says {', '.join(saved.words)}"
    return (
        f"Saved standing instruction {saved.name} for {where}, followed {when}. "
        "/instructions lists it; /instructions remove " + saved.name + " removes it."
    )


def preview_save_instruction(
    root: str,
    text: str = "",
    scope: str = "user",
    load: str = "always",
    words=None,
    why: str = "",
    never_run: str = "",
    never_edit: str = "",
    require: str = "",
    require_tests: bool = False,
) -> str:
    from minni_code.custom import instructions

    where = "every project" if scope == "user" else "this project"
    lines = [f"standing instruction for {where} ({load}):", str(text or "").strip()]
    if why:
        lines.append(f"Why: {why}")
    if _words(words):
        lines.append(f"words: {', '.join(_words(words))}")
    for kind, pattern in _checks(never_run, never_edit, require, require_tests):
        lines.append(f"enforced: {kind.replace('_', ' ')} '{pattern}'")
    for other in instructions.conflicts(_cfg(root), str(text or "")):
        lines.append(f"note: this may contradict {other.name} ({other.level}): {other.text[:120]}")
    return "\n".join(lines)
