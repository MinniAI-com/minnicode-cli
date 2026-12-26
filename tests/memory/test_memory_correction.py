"""Corrections in memory upkeep (memory/correction.py): a correction that shares words with a saved
memory names it, once a session, never with its text, and never asks the model to rewrite one the
person saved."""

import io
import shutil

from rich.console import Console

from minni_code.core import config as config_module
from minni_code.custom import learning
from minni_code.engine import agent
from minni_code.memory import correction, loader, memorydir
from minni_code.safety import child_rules as fleet_rules
from tests.cases import each_case
from tests.memory.old_notes import saved_before_0_26

SECRET = "Install with npm ci and never with npm install"
PM = ("package-manager", "Which package manager this project uses", SECRET)


def _save(root, name, description, content, by="model", scope="project"):
    origin = memorydir.Origin(by=by) if by else None
    memorydir.write_memory(root, name, description, "project", content, scope=scope, origin=origin)
    if by == "model":  # one saved since is not named at all (test_memory_own_words.py)
        saved_before_0_26(root, name, scope)
    if by is None:  # saved before provenance: no `by` at all
        path = memorydir._memory_path(root, name, scope)
        text = path.read_text(encoding="utf-8")
        path.write_bytes(
            "".join(x for x in text.splitlines(True) if not x.startswith("by:")).encode()
        )


def _note(root, text, loaded=None):
    return correction.for_message(
        str(root), text, learning.words, set() if loaded is None else loaded
    )


def _for_turn(root, text, loaded=None):
    """for_message as _user_content calls it: only on a correction."""
    if not learning.is_correction(text):
        return "", []
    return _note(root, text, loaded)


def _case(tmp_path, saved, text, names, tell, save):
    for name, description, content, by in saved:
        _save(str(tmp_path), name, description, content, by=by)
    out, said = _for_turn(tmp_path, text)
    assert said == names
    for name in tell:
        assert f"saved memory {name} (this project), which the person saved" in out
    for name in save:
        assert f"saved memory {name} (this project). If it does, save it again" in out
    assert SECRET not in out and "Which package manager" not in out  # names only


def test_what_a_correction_names(tmp_path):
    fix = "no, the package manager is pnpm now"
    each_case(
        _case,
        "saved,text,names,tell,save",
        [
            ([(*PM, "model")], fix, ["package-manager"], [], ["package-manager"]),
            ([(*PM, "you")], fix, ["package-manager"], ["package-manager"], []),
            ([(*PM, None)], fix, ["package-manager"], ["package-manager"], []),
            ([(*PM, "model")], "no, rename the button label", [], [], []),
            ([(*PM, "model")], "the package manager is pnpm now", [], [], []),  # not a correction
            (
                [("files", "Where the source files live", "src", "model")],
                "no, wrong file",
                [],
                [],
                [],
            ),
            (
                [
                    (f"package-manager-{i}", "Which package manager to use", "x", "model")
                    for i in range(5)
                ],
                fix,
                [f"package-manager-{i}" for i in range(3)],
                [],
                [f"package-manager-{i}" for i in range(3)],
            ),
        ],
        tmp_path=tmp_path,
    )


# Which messages get a note, and which memories it names (fewer notes on messages that correct
# nothing, fewer wrong memories named). Wording written for this table.
NOTES = [
    ("billing-port", "Which port the billing service listens on", "8080", "service, port"),
    ("formatter", "How the Harbor code is formatted", "black, line length 100", ""),
    ("deploy-steps", "How to deploy the Harbor billing service", "make ship", "deploy, release"),
    ("review-rules", "Who reviews a change to the billing service", "two people", ""),
]
PORT, FORMAT, DEPLOY = ["billing-port"], ["formatter"], ["deploy-steps"]


def _named(tmp_path, text, names):
    root = tmp_path / "harbor"  # the project's folder: its name is no shared word
    root.mkdir()
    for name, description, content, triggers in NOTES:
        memorydir.write_memory(
            str(root),
            name,
            description,
            "project",
            content,
            [t.strip() for t in triggers.split(",") if t.strip()] or None,
            origin=memorydir.Origin(by="model"),
        )
        saved_before_0_26(root, name)
    assert _for_turn(root, text)[1] == names, text


def test_which_messages_get_a_note_and_which_memories_it_names(tmp_path):
    each_case(
        _named,
        "text,names",
        [
            # A direct correction of a saved fact is still caught.
            ("no, the billing port is 9090 now", PORT),
            ("wrong, the billing service port moved to 9443", PORT),
            ("nope, we changed the formatter to ruff format", []),  # one shared word: too thin
            ("no, the code formatter is ruff format, not black", FORMAT),
            ("that's wrong, the formatter is ruff", []),  # is_correction does not open on "that"
            ("don't deploy with make ship, the deploy steps are in the release script", DEPLOY),
            ("no wait, the billing port is 9090", PORT),  # "wait" alone is no instruction
            ("never deploy the billing service by hand, the deploy steps are make release", DEPLOY),
            # An instruction about the present moment corrects no saved fact.
            ("don't deploy the billing service yet, the migration has not run", []),
            ("stop, do not touch the billing port for now", []),
            ("no, wait until the billing port change is merged", []),
            ("don't run the deploy steps right now", []),
            ("no, hold off on the formatter, the code is not ready", []),
            ("not like that, deploy the billing service later", []),
            ("don't change the billing port this time", []),
            # Unrelated messages name nothing.
            ("no, rename the settings button", []),
            ("stop, that test is flaky", []),
            ("always add a docstring", []),
            ("the billing port is 9090 now", []),  # not a correction at all
            # The project's own name and words of a description alone are not enough.
            ("no, the Harbor formatter is fine", []),
            ("wrong, the code is formatted by the editor", []),
            # A second memory that shares only what the first shares is not named.
            ("no, the billing service port is 9090", PORT),  # not deploy-steps, review-rules
            ("no, deploy the Harbor billing service with the release script", DEPLOY),
            # Three shared words carry a match with none of them in the name.
            ("no, a change to the billing service needs one person", ["review-rules"]),
            # Two memories each with words of their own are both named, the stronger first.
            (
                "no, the billing service port is 9090 and the formatter for the code is ruff",
                ["billing-port", "formatter"],
            ),
        ],
        tmp_path=tmp_path,
    )


def test_a_message_about_the_present_moment(tmp_path):
    for text in (
        "don't push yet",
        "not now",
        "leave it for now",
        "wait for me",
        "wait until I say",
        "I'm still reading that file",
        "hold on",
        "do that later",
    ):
        assert correction.for_now(text), text
    for text in (
        "no, the package manager is pnpm now",
        "no wait, it is ruff",
        "no, we are still on yarn",
        "never push to main",
    ):
        assert not correction.for_now(text), text


def test_the_note_names_the_scope_to_save_with(tmp_path):
    root = str(tmp_path)
    _save(root, *PM)
    _save(root, "editor-style", "Tabs or spaces in your editor", "spaces", scope="user")
    out, _ = _note(tmp_path, "no, the package manager is pnpm now")
    assert 'under the same name with scope "project"' in out
    out, _ = _note(tmp_path, "no, use tabs in the editor style")
    assert 'under the same name with scope "user"' in out


def test_each_memory_is_named_once_a_session_and_again_after_compaction(tmp_path):
    root = str(tmp_path)
    _save(root, *PM)
    loaded = set()
    first, names = _note(tmp_path, "no, the package manager is pnpm now", loaded)
    assert names == ["package-manager"]
    assert _note(tmp_path, "no, the package manager is yarn", loaded) == ("", [])
    loader.sync_delivered(loaded, [{"role": "user", "content": "fix it" + first}])  # a resume
    assert _note(tmp_path, "no, the package manager is yarn", loaded) == ("", [])
    loader.sync_delivered(loaded, [{"role": "user", "content": "a summary"}])  # compacted away
    assert _note(tmp_path, "no, the package manager is yarn", loaded)[1] == ["package-manager"]


def test_a_memory_put_away_is_never_named_and_the_user_tier_is(tmp_path):
    root = str(tmp_path)
    _save(root, *PM)
    memorydir.archived_dir(root).mkdir(parents=True, exist_ok=True)
    shutil.move(
        memorydir._memory_path(root, "package-manager"),
        memorydir.archived_path(root, "package-manager"),
    )
    assert _note(tmp_path, "no, the package manager is pnpm now") == ("", [])
    _save(root, "editor-style", "Tabs or spaces in your editor", "spaces", scope="user")
    out, names = _note(tmp_path, "no, use tabs in the editor style")
    assert names == ["editor-style"] and "(about you)" in out


def _cfg():
    return config_module.load_config(__import__("argparse").Namespace(), notes_in_home=True)


def test_the_turn_gets_the_note_and_the_dim_line_and_a_child_does_not(monkeypatch):
    cfg = _cfg()
    _save(cfg.root, *PM)
    out = io.StringIO()
    content = agent._user_content(
        Console(file=out, width=200), cfg, "no, the package manager is pnpm now", set()
    )
    assert f"{loader.MEMORY_FENCE}correction/package-manager ===" in content
    assert "(a saved memory may be out of date: package-manager)" in out.getvalue()
    assert SECRET not in content
    assert (
        agent._user_content(Console(file=io.StringIO()), cfg, "please use pnpm", set()).count(
            "correction/"
        )
        == 0
    )  # not a correction
    for env in (fleet_rules.ENV, "MINNI_RUN_PARENT"):
        monkeypatch.setenv(env, "1")
        child = agent._user_content(
            Console(file=io.StringIO()), cfg, "no, the package manager is pnpm now", set()
        )
        assert "correction/" not in child
        monkeypatch.delenv(env)
