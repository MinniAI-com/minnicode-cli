"""Every text that tells a person which model a free key starts on names the model it really starts
on (llm/plan.py's chains), and no chain starts on one that stopped answering. NVIDIA took Nemotron 3
Ultra down while the help, the key screens and the guide each named it in their own words."""

import re
from pathlib import Path

from minni_code import __main__ as main
from minni_code.cli import commands, onboarding, settings, ui
from minni_code.llm import model_names, plan
from tests.cases import each_case

ROOT = Path(__file__).resolve().parents[2]
NVIDIA, OPENROUTER = plan.NVIDIA_CHAIN, plan.OPENROUTER_CHAIN


def _guide() -> str:
    return (ROOT / "docs" / "GUIDE.md").read_text(encoding="utf-8")


# Each text, the words around the model's name, and the chain it speaks of.
TEXTS = [
    (lambda: main.build_parser().format_help(), r"no daily limit, (.+?) by default", NVIDIA),
    (lambda: commands.HELP, r"nvidia \((.+?), free key\)", NVIDIA),
    (lambda: onboarding.__doc__, r"no daily limit, (.+?) by default", NVIDIA),
    (lambda: onboarding.NVIDIA_OFFER, r"MinniCode runs on (.+?), and", NVIDIA),
    (lambda: settings.KEY_INTROS["nvidia"], r"then runs on (.+?)\. Make", NVIDIA),
    (lambda: settings.HINTS["nvidia"], r"Runs (.+?)\.$", NVIDIA),
    (_guide, r"With only this key MinniCode runs on (.+?), with", NVIDIA),
    (_guide, r"`nvidia` \(default `(.+?)`", NVIDIA),
    (_guide, r"MinniCode then runs on (.+?) \(free\), with", OPENROUTER),
    (_guide, r"`openrouter` \(default `(.+?)`", OPENROUTER),
]


def _case(text, words, chain):
    named = re.findall(words, " ".join(text().split()))
    assert len(named) == 1, f"{words!r} found {len(named)} times"
    assert named[0] in (chain[0], model_names.label(chain[0]))


def test_every_text_names_the_model_a_key_starts_on():
    each_case(_case, "text, words, chain", TEXTS)


def test_the_guide_names_the_models_behind_the_first():
    text = " ".join(_guide().split())
    for start, chain in (("With only this key", NVIDIA), ("MinniCode then runs on", OPENROUTER)):
        said = text[text.index(start) :].split(" behind it", 1)[0]
        behind = said.split(", with ", 1)[1].split(" and ")
        provider = "nvidia" if chain is NVIDIA else "openrouter"
        names = [ui.model_status(provider, m).split(" \u00b7 ")[0] for m in chain[1:]]
        assert behind == names
